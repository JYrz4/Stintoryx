"""RE-TRACK-REFERENCE-V2.1: CAD-ready geometry contracts (SYNTHETIC values, no importer)."""
from __future__ import annotations

import math
from dataclasses import replace

import pytest

from stintoryx.tracks import race_track_geometry as g


def control_pairs(scale=1.0, rotation=0.4, tx=120.0, ty=-35.0, noise=0.0):
    t = g.SimilarityTransform(scale, rotation, tx, ty, 0.0, ())
    src = [(0.0, 0.0), (500.0, 0.0), (500.0, 300.0), (0.0, 300.0), (250.0, 150.0)]
    out = []
    for k, (x, y) in enumerate(src):
        lx, ly = t.apply(x, y)
        out.append((f"cp{k}", (x, y), (lx + (noise if k % 2 else -noise), ly)))
    return out


def test_similarity_is_recovered_and_residuals_are_reported():
    t = g.estimate_similarity(control_pairs())
    assert t.scale == pytest.approx(1.0) and t.rotation_rad == pytest.approx(0.4)
    assert (t.tx, t.ty) == (pytest.approx(120.0), pytest.approx(-35.0)) and t.residual_rms_m < 1e-9
    noisy = g.estimate_similarity(control_pairs(noise=0.3))
    assert 0.1 < noisy.residual_rms_m < 0.4                        # never hidden
    assert g.estimate_similarity(control_pairs()[:1]) is None       # one point fixes nothing
    assert g.estimate_similarity([("a", (1.0, 1.0), (2.0, 2.0)), ("b", (1.0, 1.0), (3.0, 3.0))]) is None


def geometry(**changes):
    pairs = control_pairs()
    t = g.estimate_similarity(pairs)
    edge = ((0.0, 0.0), (100.0, 0.0), (200.0, 5.0))
    base = g.TrackGeometry(
        circuit="Synthetic Oval (SYNTHETIC)", layout="Full", source_frame="SYNTHETIC CAD frame",
        control_points=tuple(g.ControlPoint(i, (60.0, 0.0), s) for i, s, _ in pairs), transform=t,
        elements=(g.Element("asphalt_left", edge, "cad", "layer EDGE_L", side="left"),
                  g.Element("asphalt_right", tuple((x, y - 12.0) for x, y in edge), "cad", "layer EDGE_R", side="right"),
                  g.Element("kerb", edge[:2], "survey", "kerb 3", side="left"),
                  g.Element("runoff", ((0, 0), (10, 0), (10, 10), (0, 0)), "cad", "gravel T1", surface="gravel"),
                  g.Element("wall", edge, "survey", "wall W2", height_m=1.1)))
    return replace(base, **changes)


def test_a_complete_measured_geometry_is_valid():
    assert g.validate(geometry()) == []


def test_nothing_unmeasured_can_become_a_physical_element():
    geo = geometry()
    manual = replace(geo, elements=(g.Element("kerb", ((0, 0), (1, 1)), "manual", "user mark", side="left"),))
    assert "element_0:not_measured" in g.validate(manual)           # a manual mark is never a limit
    assert "transform_missing" in g.validate(replace(geo, transform=None))
    invented = replace(geo, elements=(g.Element("kerb", ((0, 0), (1, 1)), "cad", "k", side="left", height_m=0.1),))
    assert "element_0:height" in g.validate(invented)               # only walls carry measured height
    bad_z = replace(geo, elements=(g.Element("wall", ((0, 0), (1, 1)), "cad", "w", z=(1.0,)),))
    assert "element_0:z" in g.validate(bad_z)
    no_side = replace(geo, elements=(g.Element("asphalt_left", ((0, 0), (1, 1)), "cad", "e"),))
    assert "element_0:side" in g.validate(no_side)
    nan = replace(geo, elements=(g.Element("wall", ((0, 0), (math.nan, 1)), "cad", "w"),))
    assert "element_0:points" in g.validate(nan)
    assert "identity_or_frame_missing" in g.validate(replace(geo, source_frame=""))
    assert "units_not_metres" in g.validate(replace(geo, units="ft"))
    assert not hasattr(g.Element, "width_m")                       # widths follow from two edges
