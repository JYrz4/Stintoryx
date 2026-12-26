"""TRACK_GLB_V1 importer tests (Astra), copied from the original Astra track-import suite:
test_track_import.py, SHA-256 432c41eba342974ec3fd34ce7bdfbfaa7f37f17a59e0973b72b94835b6a7c32a.
Changes: import path, and temporary folders in the system temp instead of the repository."""
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
from stintoryx.tracks.race_track_glb import SourceFrame,load_track,parse_track,ImportFailure

ROOT=Path(__file__).resolve().parents[1]

def fixture():
    # Synthetic sloped road quad, glTF Y-up. Own geometry only.
    b=struct.pack('<12f',0,0,0,10,0,0,10,2,-4,0,2,-4)+struct.pack('<6H',0,1,2,0,2,3)
    d={'asset':{'version':'2.0'},'scenes':[{'nodes':[0]}],'scene':0,'nodes':[{'mesh':0}],
       'meshes':[{'primitives':[{'attributes':{'POSITION':0},'indices':1,'material':0}]}],
       'buffers':[{'byteLength':len(b)}],
       'bufferViews':[{'buffer':0,'byteLength':48},{'buffer':0,'byteOffset':48,'byteLength':12}],
       'accessors':[{'bufferView':0,'componentType':5126,'type':'VEC3','count':4},
                    {'bufferView':1,'componentType':5123,'type':'SCALAR','count':6}],
       'materials':[{'pbrMetallicRoughness':{'baseColorFactor':[.2,.3,.4,1]}}]}
    return d,b

def pack(d,b):
    j=json.dumps(d).encode();j+=b' '*((-len(j))%4);b+=b'\0'*((-len(b))%4)
    return struct.pack('<4sII',b'glTF',2,28+len(j)+len(b))+struct.pack('<II',len(j),0x4e4f534a)+j+struct.pack('<II',len(b),0x004e4942)+b

F=SourceFrame('synthetic-local','own-test-geometry')

class ImportTests(unittest.TestCase):
    def test_real_file_read_and_hash(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'road.glb';raw=pack(*fixture());p.write_bytes(raw)
            asset=load_track(p,frame=F)
            self.assertEqual(asset.sha256,hashlib.sha256(raw).hexdigest())
            self.assertEqual(p.read_bytes(),raw)
            self.assertEqual(asset.bounds,((0.,0.,0.),(10.,4.,2.)))
            self.assertEqual(asset.triangles,2);self.assertEqual(asset.buffer_bytes,240)
        self.assertFalse(Path(folder).exists())

    def test_orientation_scale_origin(self):
        a=parse_track(pack(*fixture()),frame=SourceFrame('survey','synthetic',meters_per_unit=2,origin_m=(10,0,1)))
        self.assertEqual(a.bounds,((-10.,0.,-1.),(10.,8.,3.)))
        data=a.batches[0][0];self.assertGreater(data[5],0)
        self.assertEqual(a.lmu_registration,'unregistered')
        z=parse_track(pack(*fixture()),frame=SourceFrame('frame','synthetic',up='Z'))
        self.assertEqual(z.bounds,((0.,0.,-4.),(10.,2.,0.)))

    def test_materials_and_multiple_meshes(self):
        d,b=fixture();d['materials'][0]['pbrMetallicRoughness']['roughnessFactor']=.5
        d['meshes']*=2;d['nodes'].append({'mesh':1});d['scenes'][0]['nodes']=[0,1]
        a=parse_track(pack(d,b),frame=F)
        self.assertEqual(len(a.batches),1);self.assertEqual(a.triangles,4);self.assertEqual(len(a.batches[0][0]),120)
        self.assertEqual(a.batches[0][1],(.2,.3,.4,1))
        self.assertIn('pbr_reduced_to_base_color',a.warnings)

    def test_reject_unsupported(self):
        mutations=[lambda d:d['nodes'][0].update(translation=[1,0,0]),
                   lambda d:d['buffers'][0].update(uri='private.bin'),
                   lambda d:d.update(extensionsUsed=['KHR_draco_mesh_compression']),
                   lambda d:d['materials'][0]['pbrMetallicRoughness'].update(baseColorTexture={'index':0}),
                   lambda d:d['accessors'][0].update(sparse={}),
                   lambda d:d['materials'][0].update(doubleSided=True)]
        for mutate in mutations:
            d,b=fixture();mutate(d)
            with self.subTest(mutation=mutate),self.assertRaises(ImportFailure):parse_track(pack(d,b),frame=F)

    def test_invalid_geometry_and_bounds(self):
        for value in (float('nan'),float('inf')):
            d,b=fixture();b=struct.pack('<f',value)+b[4:]
            with self.assertRaises(ImportFailure):parse_track(pack(d,b),frame=F)
        d,b=fixture();d['accessors'][0]['count']=1000
        with self.assertRaisesRegex(ImportFailure,'accessor_bounds'):parse_track(pack(d,b),frame=F)
        d,b=fixture();b=b[:48]+struct.pack('<6H',0,1,99,0,2,3)
        with self.assertRaises(ImportFailure):parse_track(pack(d,b),frame=F)
        d,b=fixture();b=b[:48]+struct.pack('<6H',0,0,0,0,2,3)
        with self.assertRaisesRegex(ImportFailure,'degenerate'):parse_track(pack(d,b),frame=F)

    def test_errors_on_disk_cleanup(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'broken.glb'
            for raw in (b'',b'PRIVATE_MARKER',pack(*fixture())[:-4]):
                p.write_bytes(raw)
                with self.assertRaises(ImportFailure) as exc:load_track(p,frame=F)
                self.assertNotIn('PRIVATE_MARKER',str(exc.exception))
                self.assertEqual(p.read_bytes(),raw)
            with self.assertRaisesRegex(ImportFailure,'read_failed'):load_track(Path(folder)/'absent',frame=F)
        self.assertFalse(Path(folder).exists())

    def test_frame_validation_and_determinism(self):
        raw=pack(*fixture())
        self.assertEqual(parse_track(raw,frame=F),parse_track(raw,frame=F))
        for frame in (SourceFrame('','test'),SourceFrame('x','test',up='Q'),SourceFrame('x','test',meters_per_unit=-1)):
            with self.assertRaises(ImportFailure):parse_track(raw,frame=frame)

    def test_budget(self):
        with self.assertRaisesRegex(ImportFailure,'file_budget'):parse_track(b'0'*(32*1024*1024+1),frame=F)
        d,b=fixture();d['accessors'][0]['count']=600001
        with self.assertRaises(ImportFailure):parse_track(pack(d,b),frame=F)

if __name__=='__main__':unittest.main()

