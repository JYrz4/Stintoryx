"""Original illustrative category meshes; standard Python only. X forward, Y left, Z up.

HOST copy of TRACK-VEHICLE-MESH-01 (Astra/Codex), TRACK_VEHICLE_MESH_01/vehicle_mesh.py,
SHA-256 fd41a4f65af4423742c36c4c3976d34c201ac90c22cd8ed2e9f6931e3abad63f (manifest verified before copying).
Only this docstring differs from the original. The meshes are ORIGINAL ILLUSTRATIVE silhouettes of a
category (Hypercar, LMP2, LMGT3): never a reproduction of any manufacturer's car or of LMU assets.
"""
from array import array
from dataclasses import dataclass
import math
from numbers import Real
import struct


def _f32(value):
    try:
        result = struct.unpack('<f', struct.pack('<f', value))[0]
    except (OverflowError, struct.error) as exc:
        raise ValueError('value is not representable as float32') from exc
    if not math.isfinite(result):
        raise ValueError('non-finite float32')
    return result


def _number(value):
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError('expected a finite real number')
    try:
        result = float(value)
    except (OverflowError, ValueError) as exc:
        raise ValueError('expected a finite real number') from exc
    if not math.isfinite(result):
        raise ValueError('expected a finite real number')
    return result


def _triple(values):
    if not isinstance(values, (tuple, list)) or len(values) != 3:
        raise ValueError('expected a three-element tuple or list')
    return tuple(_number(v) for v in values)


def _cross(a, b):
    return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])


def _sub(a, b):
    return tuple(x-y for x, y in zip(a, b))


@dataclass(frozen=True)
class VehicleMesh:
    category: str
    dimensions: tuple
    vertices: tuple  # tuples of ten float32-compatible values
    indices: tuple  # flat triangle index sequence
    _parts: tuple   # (first index, index count, interior point), for component validation

    def to_host_vertices(self) -> array:
        """Fresh, non-indexed XYZ/normal/RGBA buffer for HOST's triangle draw call."""
        result = array('f', (v for i in self.indices for v in self.vertices[i]))
        if result.itemsize != 4:
            raise RuntimeError('HOST requires four-byte floats')
        return result


def build_vehicle_mesh(category, *, dimensions, rgb, alpha=1.0) -> VehicleMesh:
    """Build a category silhouette. dimensions=(length, width, height), all in metres.

    Components are closed convex solids and may intersect; this is a visual mesh,
    not a single watertight collision or fabrication solid. No measured car data.
    """
    if not isinstance(category, str) or category not in ('hypercar', 'lmp2', 'lmgt3'):
        raise ValueError('unknown vehicle category')
    dims = _triple(dimensions)
    if any(v <= 0 for v in dims):
        raise ValueError('dimensions must be positive')
    dims = tuple(_f32(v) for v in dims)
    if any(v <= 0 for v in dims):
        raise ValueError('dimensions underflow float32')
    colour = _triple(rgb)
    opacity = _number(alpha)
    if any(not 0 <= v <= 1 for v in (*colour, opacity)):
        raise ValueError('RGBA must be in [0, 1]')
    vertices, indices, parts = [], [], []
    dark, glass = (0.055, 0.06, 0.07), (0.12, 0.18, 0.23)

    def solid(points, faces, color):
        points = [tuple(_f32(v*s) for v, s in zip(p, dims)) for p in points]
        center = tuple(sum(p[k]/len(points) for p in points) for k in range(3))
        first = len(indices)
        rgba = tuple(_f32(v) for v in (*color, opacity))
        for face in faces:
            face = list(face)
            a, b, c = (points[i] for i in face[:3])
            normal = _cross(_sub(b, a), _sub(c, a))
            length = math.hypot(*normal)
            if length == 0 or not math.isfinite(length):
                raise ValueError('dimensions collapse geometry at float32 precision')
            if sum(n*d for n, d in zip(normal, _sub(a, center))) < 0:
                face.reverse()
                normal = tuple(-v for v in normal)
            normal = tuple(_f32(v/length) for v in normal)
            start = len(vertices)
            vertices.extend((*points[i], *normal, *rgba) for i in face)
            for k in range(1, len(face)-1):
                tri = (start, start+k, start+k+1)
                a, b, c = (vertices[i][:3] for i in tri)
                if math.hypot(*_cross(_sub(b, a), _sub(c, a))) == 0:
                    raise ValueError('degenerate triangle')
                indices.extend(tri)
        parts.append((first, len(indices)-first, center))

    def body(lower, upper, color):
        # Each section: xmin, xmax, half-width, z. Convex tapered body.
        points = []
        for x0, x1, w, z in (lower, upper):
            points.extend(((x0,-w,z),(x1,-w,z),(x1,w,z),(x0,w,z)))
        solid(points, ((0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),
                       (2,3,7,6),(3,0,4,7)), color)

    def box(x0, x1, w, z0, z1, color):
        body((x0,x1,w,z0),(x0,x1,w,z1),color)

    # All categories reach +/- L/2 and +/- W/2, with wheel contact at z=0.
    box(-.47,.50,.45,.12,.18,dark)
    if category == 'lmgt3':
        body((-.47,.47,.46,.18),(-.42,.43,.43,.55),colour)
        body((-.27,.18,.37,.55),(-.20,.08,.30,1.0),glass)
        box(-.50,-.42,.44,.78,.83,colour)
    elif category == 'lmp2':
        body((-.46,.48,.46,.18),(-.42,.38,.42,.40),colour)
        body((-.20,.17,.26,.40),(-.14,.03,.17,.86),glass)
        body((-.44,-.10,.025,.40),(-.39,-.15,.018,1.0),colour)
        box(-.50,-.41,.47,.85,.90,dark)
        body((.12,.48,.17,.40),(.16,.42,.11,.50),colour)
    else:
        body((-.47,.49,.46,.18),(-.40,.40,.43,.48),colour)
        body((-.24,.18,.29,.48),(-.14,.04,.21,.90),glass)
        body((-.43,-.11,.03,.48),(-.36,-.14,.018,1.0),colour)
        box(-.50,-.43,.48,.82,.88,dark)
        body((.17,.47,.40,.48),(.21,.43,.34,.62),colour)
    # Closed octagonal tyres with lateral axle. Original low-poly geometry.
    for x in (-.30,.30):
        for y in (-.445,.445):
            points = [(x+.075*math.cos(k*math.pi/4), y+side*.055,
                       .20+.20*math.sin(k*math.pi/4))
                      for side in (-1,1) for k in range(8)]
            faces = [tuple(range(8)),tuple(range(8,16))]
            faces += [(k,(k+1)%8,(k+1)%8+8,k+8) for k in range(8)]
            solid(points,faces,dark)
    return VehicleMesh(category,dims,tuple(vertices),tuple(indices),tuple(parts))
