"""TRACK-VEHICLE-MESH-01 tests from the original Astra/Codex vehicle mesh suite
SHA-256 ed0fed8629d87b19513198469e05556f685f4a9d6d70e8a4591bf7bde023298f; only the import path changed.
HOST integration checks are at the end of this file."""
import math
import struct
import unittest
from array import array
from dataclasses import FrozenInstanceError
from stintoryx.tracks.race_vehicle_mesh import build_vehicle_mesh

CATEGORIES = ('hypercar', 'lmp2', 'lmgt3')


def make(category='hypercar', **kwargs):
    return build_vehicle_mesh(category, dimensions=kwargs.get('dimensions',(4.8,1.95,1.1)),
                              rgb=kwargs.get('rgb',(.8,.2,.1)), alpha=kwargs.get('alpha',1))


def cross(a,b):
    return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])


def sub(a,b):
    return tuple(x-y for x,y in zip(a,b))


class MeshTests(unittest.TestCase):
    def test_indices_and_records(self):
        for cat in CATEGORIES:
            with self.subTest(category=cat):
                m=make(cat)
                self.assertTrue(m.indices)
                self.assertEqual(len(m.indices)%3,0)
                for v in m.vertices:
                    self.assertEqual(len(v),10)
                    self.assertTrue(all(math.isfinite(x) for x in v))
                    self.assertTrue(all(0<=x<=1 for x in v[6:]))
                self.assertTrue(all(type(i) is int and 0<=i<len(m.vertices) for i in m.indices))

    def test_triangle_normals_and_outward_winding(self):
        for cat in CATEGORIES:
            for dims in ((4.8,1.95,1.1),(6,1.5,.7),(2,3,2)):
                with self.subTest(category=cat,dimensions=dims):
                    m=make(cat,dimensions=dims)
                    for first,count,center in m._parts:
                        for i in range(first,first+count,3):
                            a,b,c=(m.vertices[j] for j in m.indices[i:i+3])
                            n=cross(sub(b[:3],a[:3]),sub(c[:3],a[:3]))
                            self.assertGreater(math.hypot(*n),0)
                            self.assertGreater(sum(x*y for x,y in zip(n,sub(a[:3],center))),0)
                            self.assertAlmostEqual(math.hypot(*a[3:6]),1,places=6)
                            self.assertGreater(sum(x*y for x,y in zip(n,a[3:6]))/math.hypot(*n),.99999)

    def test_dimensions_and_ground_contact(self):
        for cat in CATEGORIES:
            for dims in ((4.8,1.95,1.1),(6,2.4,1.6),(1,.5,.3)):
                m=make(cat,dimensions=dims)
                for axis in range(3):
                    lo=min(v[axis] for v in m.vertices); hi=max(v[axis] for v in m.vertices)
                    self.assertAlmostEqual(hi-lo,dims[axis],places=5)
                    self.assertAlmostEqual(lo,0 if axis==2 else -dims[axis]/2,places=5)

    def test_front_axis(self):
        for cat in CATEGORIES:
            m=make(cat)
            # Front splitter is +X and low; rear wing is -X and raised.
            front=max(v[0] for v in m.vertices); rear=min(v[0] for v in m.vertices)
            self.assertLess(max(v[2] for v in m.vertices if v[0]==front),.25*m.dimensions[2])
            self.assertGreater(min(v[2] for v in m.vertices if v[0]==rear),.7*m.dimensions[2])

    def test_determinism_and_distinct_categories(self):
        results=[]
        for cat in CATEGORIES:
            a,b=make(cat),make(cat)
            self.assertEqual(a,b)
            self.assertEqual(a.to_host_vertices().tobytes(),b.to_host_vertices().tobytes())
            results.append(a.to_host_vertices().tobytes())
        self.assertEqual(len(set(results)),3)

    def test_host_expansion_exact(self):
        for cat in CATEGORIES:
            m=make(cat,alpha=.6)
            buf=m.to_host_vertices()
            self.assertIsInstance(buf,array)
            self.assertEqual(buf.typecode,'f'); self.assertEqual(buf.itemsize,4)
            expected=tuple(x for i in m.indices for x in m.vertices[i])
            self.assertEqual(tuple(buf),expected)
            self.assertEqual(len(buf)*4,len(m.indices)*40)
            buf[0]=999
            self.assertNotEqual(m.to_host_vertices()[0],999)

    def test_color_alpha_and_immutability(self):
        m=make(rgb=(.4,.5,.6),alpha=.25)
        self.assertTrue(all(v[9]==.25 for v in m.vertices))
        with self.assertRaises(FrozenInstanceError):m.category='other'
        self.assertTrue(any(abs(v[6]-.4)<1e-6 for v in m.vertices))

    def test_invalid_dimensions(self):
        for value in (None,(),(1,2),(1,2,3,4),'123',(0,1,1),(-1,1,1),
                      (True,1,1),(float('nan'),1,1),(float('inf'),1,1),
                      (10**500,1,1),(1e40,1,1),(1e-50,1,1),('1',2,3)):
            with self.subTest(value=repr(value)),self.assertRaises(ValueError):make(dimensions=value)

    def test_invalid_categories_and_colors(self):
        for cat in (None,[],1,'GT3','unknown'):
            with self.subTest(category=cat),self.assertRaises(ValueError):make(cat)
        for rgb in ((-1,0,0),(1.1,0,0),(True,0,0),(float('nan'),0,0),(0,0),None):
            with self.subTest(rgb=rgb),self.assertRaises(ValueError):make(rgb=rgb)
        for alpha in (-1,2,True,'1',float('inf'),float('nan')):
            with self.subTest(alpha=alpha),self.assertRaises(ValueError):make(alpha=alpha)


# ---------------------------------------------------------------------------
# HOST integration (RE-TRACK-3D-V2.2): category from the DECLARED class, illustrative sizes
# ---------------------------------------------------------------------------
def test_host_category_from_declared_class_only():
    from stintoryx.tracks.race_track_scene import vehicle_category
    # Values declared by real LMU recordings (car_class metadata).
    assert vehicle_category('Hyper') == 'hypercar'
    assert vehicle_category('LMP2') == 'lmp2' and vehicle_category('LMP2_ELMS') == 'lmp2'
    assert vehicle_category('GT3') == 'lmgt3' and vehicle_category('LMGT3') == 'lmgt3'
    for unknown in (None, '', 'GTE', 'LMGTE', 'Ferrari AF Corse 2026 #50:WEC', 7):
        assert vehicle_category(unknown) is None            # never guessed from a car name


def test_host_meshes_have_the_illustrative_size_and_orientation():
    from stintoryx.tracks import race_track_scene as sc
    seen = set()
    for category in sc.VEHICLE_CATEGORIES:
        buf = sc.vehicle_mesh(category, (0.9, 0.7, 0.1), alpha=0.5)
        verts = [buf[i:i + 10] for i in range(0, len(buf), 10)]
        length, width, height = sc.VEHICLE_DIMENSIONS[category]
        xs, ys, zs = [v[0] for v in verts], [v[1] for v in verts], [v[2] for v in verts]
        assert abs((max(xs) - min(xs)) - length) < 1e-4 and abs((max(ys) - min(ys)) - width) < 1e-4
        assert abs(max(zs) - height) < 1e-4 and abs(min(zs)) < 1e-6        # wheels on Z = 0
        front, rear = max(xs), min(xs)
        assert max(v[2] for v in verts if v[0] == front) < 0.25 * height  # splitter forward (+X)
        assert all(v[9] == 0.5 for v in verts)
        seen.add(buf.tobytes())
    assert len(seen) == 3                                                  # three distinct silhouettes
    generic = sc.vehicle_mesh('generic', (1, 0, 0))
    assert generic.tobytes() == sc.car_mesh((1, 0, 0)).tobytes()           # fallback = V1 car
    assert sc.vehicle_mesh(None, (1, 0, 0)).tobytes() == generic.tobytes()
    shadow = sc.vehicle_shadow('lmgt3')
    sv = [shadow[i:i + 10] for i in range(0, len(shadow), 10)]
    assert {round(v[2], 3) for v in sv} == {0.025} and max(v[9] for v in sv) <= 0.42


if __name__=='__main__':
    unittest.main()
