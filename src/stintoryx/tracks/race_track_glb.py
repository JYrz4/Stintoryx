"""TRACK_GLB_V1 importer (Astra, ASTRA-TRACK-IMPORT-LAB, LAB-03), verified copy.
Source: track_import.py (track import lab), SHA-256 50aed916f06957bd6bd330a31ee89c3ca6af07f4d1ce84b7c9be4b5146f3e556.
Only this docstring differs. Independent baked-track GLB reader: no HOST imports and no
coordinate registration (lmu_registration is always "unregistered")."""
import json
import math
import os
import struct
from array import array
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

MAX_FILE = 32 * 1024 * 1024
MAX_TRIANGLES = 200000
MAX_ELEMENTS = 600000

class ImportFailure(ValueError):
    pass

def check(ok, code='unsupported_structure'):
    if not ok: raise ImportFailure(code)

def fields(d, allowed):
    check(isinstance(d,dict) and not (d.keys()-set(allowed)))

def integer(n, cap, minimum=0):
    check(type(n) is int and minimum<=n<=cap,'invalid_index_or_count')
    return n

def finite(n):
    check(type(n) in (int,float),'invalid_number')
    n=float(n)
    check(math.isfinite(n) and abs(n)<1e12,'invalid_number')
    return n

def triple(v):
    check(isinstance(v,(list,tuple)) and len(v)==3,'invalid_vector')
    return tuple(finite(x) for x in v)

@dataclass(frozen=True)
class SourceFrame:
    frame_id: str
    provenance: str
    vertical_datum: str = 'unknown'
    meters_per_unit: float = 1.0
    up: str = 'Y'
    origin_m: tuple = (0.,0.,0.)  # in converted Z-up source metres, NOT an LMU origin

@dataclass
class TrackAsset:
    frame: SourceFrame
    sha256: str
    batches: tuple  # individual expanded buffers and material RGB
    bounds: tuple
    triangles: int
    warnings: tuple
    @property
    def lmu_registration(self): return 'unregistered'
    @property
    def buffer_bytes(self): return sum(len(b)*b.itemsize for b,_ in self.batches)


def load_track(path, *, frame):
    """Read only selected GLB; bounded file read; returns safe errors, never paths."""
    try:
        with Path(path).open('rb') as stream:
            size=os.fstat(stream.fileno()).st_size
            check(28<=size<=MAX_FILE,'file_budget')
            raw=stream.read(size+1)
            check(len(raw)==size,'file_changed')
    except OSError: raise ImportFailure('read_failed') from None
    return parse_track(raw,frame=frame)


def parse_track(raw, *, frame):
    try: return _parse(raw,frame)
    except ImportFailure: raise
    except (ValueError,TypeError,KeyError,IndexError,OverflowError,RecursionError,struct.error):
        raise ImportFailure('malformed_glb') from None


def _parse(raw,frame):
    check(isinstance(frame,SourceFrame),'invalid_frame')
    for s in (frame.frame_id,frame.provenance,frame.vertical_datum):
        check(isinstance(s,str) and bool(s.strip()),'missing_provenance')
    scale=finite(frame.meters_per_unit);check(scale>0 and frame.up in ('Y','Z'),'invalid_frame')
    origin=triple(frame.origin_m)
    check(isinstance(raw,bytes) and 28<=len(raw)<=MAX_FILE,'file_budget')
    check(struct.unpack_from('<4sII',raw)==(b'glTF',2,len(raw)),'invalid_header')
    cursor=12;chunks=[]
    while cursor<len(raw):
        n,kind=struct.unpack_from('<II',raw,cursor)
        check(n%4==0 and cursor+8+n<=len(raw),'invalid_chunk')
        chunks.append((kind,raw[cursor+8:cursor+8+n]));cursor+=8+n
        check(len(chunks)<=2,'unsupported_chunk')
    check([c[0] for c in chunks]==[0x4e4f534a,0x004e4942],'unsupported_chunk')
    check(len(chunks[0][1])<=2*1024*1024,'json_budget')
    def unique(pairs):
        d={}
        for k,v in pairs:
            check(k not in d,'duplicate_key');d[k]=v
        return d
    def bad(_): raise ImportFailure('invalid_number')
    d=json.loads(chunks[0][1],object_pairs_hook=unique,parse_constant=bad)
    fields(d,('asset','scene','scenes','nodes','meshes','buffers','bufferViews','accessors','materials'))
    fields(d['asset'],('version','generator','copyright'))
    check(d['asset']['version']=='2.0','version')
    check(len(d['buffers'])==1)
    fields(d['buffers'][0],('byteLength',))
    size=integer(d['buffers'][0]['byteLength'],len(chunks[1][1]))
    check(len(chunks[1][1])-size<=3,'buffer_size')
    binary=chunks[1][1][:size]
    check(len(d['scenes'])==1 and d.get('scene',0)==0)
    fields(d['scenes'][0],('name','nodes'))
    nodes=d['nodes'];meshes=d['meshes']
    check(0<len(nodes)<=1024 and len(nodes)==len(meshes),'scene_budget')
    roots=d['scenes'][0]['nodes']
    check(isinstance(roots,list) and len(roots)==len(nodes),'scene_roots')
    check(sorted(integer(i,len(nodes)-1) for i in roots)==list(range(len(nodes))),'scene_roots')
    order=[]
    for node in nodes:
        fields(node,('name','mesh','translation','rotation','scale'))
        check(triple(node.get('translation',(0,0,0)))==(0,0,0),'apply_node_transform')
        check(triple(node.get('scale',(1,1,1)))==(1,1,1),'apply_node_transform')
        r=node.get('rotation',(0,0,0,1))
        check(isinstance(r,(list,tuple)) and len(r)==4,'invalid_rotation')
        check(tuple(finite(v) for v in r) in ((0,0,0,1),(0,0,0,-1)),'apply_node_transform')
        order.append(integer(node['mesh'],len(meshes)-1))
    check(sorted(order)==list(range(len(meshes))),'instances_not_supported')
    check(len(d['accessors'])<=4096 and len(d['bufferViews'])<=4096,'accessor_budget')
    def read(index,indices=False):
        a=d['accessors'][integer(index,len(d['accessors'])-1)]
        fields(a,('bufferView','componentType','count','type','byteOffset','min','max','name'))
        count=integer(a['count'],MAX_ELEMENTS,1)
        if indices:
            check(a['type']=='SCALAR' and a['componentType'] in (5121,5123,5125))
            code={5121:'B',5123:'H',5125:'I'}[a['componentType']];width=1
        else:
            check(a['type']=='VEC3' and a['componentType']==5126);code='f';width=3
        v=d['bufferViews'][integer(a['bufferView'],len(d['bufferViews'])-1)]
        fields(v,('buffer','byteOffset','byteLength','byteStride','target','name'))
        check(v['buffer']==0)
        start=integer(v.get('byteOffset',0),size);length=integer(v['byteLength'],size)
        local=integer(a.get('byteOffset',0),length);cs=struct.calcsize(code);elem=cs*width
        stride=integer(v.get('byteStride',elem),252,elem)
        check(not indices or 'byteStride' not in v)
        check((start+local)%cs==0 and stride%cs==0,'alignment')
        check(start+length<=size and local+(count-1)*stride+elem<=length,'accessor_bounds')
        values=(struct.unpack_from('<'+code*width,binary,start+local+i*stride) for i in range(count))
        return [x[0] for x in values] if indices else [triple(x) for x in values]
    def rotate(p):return p if frame.up=='Z' else (p[0],-p[2],p[1])
    def point(p):return tuple(v*scale-o for v,o in zip(rotate(p),origin))
    batches={};total=0;lo=[math.inf]*3;hi=[-math.inf]*3;warning=set()
    materials=d.get('materials',[]);check(len(materials)<=1024,'material_budget')
    for mid in order:
        mesh=meshes[mid];fields(mesh,('name','primitives'))
        check(0<len(mesh['primitives'])<=256,'primitive_budget')
        for prim in mesh['primitives']:
            fields(prim,('attributes','indices','mode','material'))
            check(prim.get('mode',4)==4,'triangles_only')
            attrs=prim['attributes'];fields(attrs,('POSITION','NORMAL'))
            pos=read(attrs['POSITION']);norm=read(attrs['NORMAL']) if 'NORMAL' in attrs else None
            check(norm is None or len(norm)==len(pos),'normal_count')
            ids=read(prim['indices'],True) if 'indices' in prim else list(range(len(pos)))
            check(len(ids)%3==0,'incomplete_triangle');total+=len(ids)//3
            check(total<=MAX_TRIANGLES,'triangle_budget')
            color=(.5,.5,.5,1.)
            if 'material' in prim:
                mat=materials[integer(prim['material'],len(materials)-1)]
                fields(mat,('name','pbrMetallicRoughness','alphaMode','doubleSided','emissiveFactor'))
                check(triple(mat.get('emissiveFactor',(0,0,0)))==(0,0,0),'emission_not_supported')
                check(mat.get('alphaMode','OPAQUE')=='OPAQUE' and mat.get('doubleSided',False) is False,'material_unsupported')
                pbr=mat.get('pbrMetallicRoughness',{});fields(pbr,('baseColorFactor','metallicFactor','roughnessFactor'))
                c=pbr.get('baseColorFactor',color);check(isinstance(c,(list,tuple)) and len(c)==4)
                color=tuple(finite(x) for x in c);check(all(0<=x<=1 for x in color) and color[3]==1)
                for k in ('metallicFactor','roughnessFactor'):
                    if k in pbr:check(0<=finite(pbr[k])<=1);warning.add('pbr_reduced_to_base_color')
            buf=array('f')
            for j in range(0,len(ids),3):
                tri=[integer(i,len(pos)-1) for i in ids[j:j+3]];pts=[point(pos[i]) for i in tri]
                a,b=[tuple(q-p for p,q in zip(pts[0],pts[k])) for k in (1,2)]
                face=(a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])
                fl=math.hypot(*face);check(fl>1e-15,'degenerate_triangle')
                for i,p in zip(tri,pts):
                    n=rotate(norm[i]) if norm else face;nl=math.hypot(*n);check(nl>1e-15,'invalid_normal')
                    n=tuple(v/nl for v in n);check(sum(v*w for v,w in zip(n,face))>0,'inverted_normal')
                    check(all(math.isfinite(v) and abs(v)<=1e6 for v in p),'local_origin_required')
                    buf.extend(p+n+color)
                    for k in range(3):lo[k]=min(lo[k],p[k]);hi[k]=max(hi[k],p[k])
            batches.setdefault(color,array('f')).extend(buf)
    check(total>0,'empty_mesh')
    if total>50000:warning.add('large_mesh_prepare_tiles_or_lod')
    return TrackAsset(frame,sha256(raw).hexdigest(),tuple((buf,color) for color,buf in batches.items()),(tuple(lo),tuple(hi)),total,tuple(sorted(warning)))

