"""Geometry tests for the round container models. Needs cadquery and pytest (not in the server venv)."""

import importlib
import pathlib
import sys

import cadquery as cq
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "tools" / "models"))


def load(name):
    return importlib.import_module(name)


def solids(wp):
    out = wp.val().Solids()
    assert len(out) == 2 and all(s.isValid() for s in out)
    return out


def overlap(a, b):
    return a.intersect(b).Volume()


def cavity(diameter, height, z0):
    """The promised inside space, 0.2 mm shy on every side."""
    return cq.Solid.makeCylinder(diameter / 2 - 0.2, height - 0.4, cq.Vector(0, 0, z0 + 0.2))


# ---- round_container_press_lid

PRESS = dict(diameter=30.0, height=20.0, thickness=2.0, ledge=5.0, clearance=0.1, top_ratio=0.3)


def test_press_builds_two_solids_side_by_side():
    m = load("round_container_press_lid")
    b, l = solids(m.round_container_press_lid())
    bb, lb = b.BoundingBox(), l.BoundingBox()
    assert abs(bb.xlen - 34) < 0.01 and abs(bb.zlen - 29 * 0.7) < 0.01
    assert abs(lb.xlen - 34) < 0.01 and abs(lb.zlen - 29 * 0.3) < 0.01
    assert abs(bb.zmin) < 1e-6 and abs(lb.zmin) < 1e-6
    assert lb.xmin > bb.xmax


def test_press_lid_fits_and_keeps_inside_space():
    m = load("round_container_press_lid")
    b, l = m.body(**PRESS, ridge=0.3), m.lid(**PRESS, ridge=0.2)  # the defaults
    assert overlap(b, l) < 0.01
    c = cavity(30, 20, 2)
    assert overlap(b, c) < 0.01 and overlap(l, c) < 0.01


def test_press_bead_snaps():
    """Lifting the lid a little must collide: its lip has to spring over the bead."""
    m = load("round_container_press_lid")
    b, l = m.body(**PRESS, ridge=0.3), m.lid(**PRESS, ridge=0.2)
    assert overlap(b, l.translate(cq.Vector(0, 0, 1.25))) > 0.05


@pytest.mark.parametrize("kw", [dict(diameter=8, height=5), dict(clearance=0), dict(ridge_top=0, ridge_bot=0)])
def test_press_edge_cases_build(kw):
    solids(load("round_container_press_lid").round_container_press_lid(**kw))


# ---- round_container_screw_lid

SCREW = dict(diameter=30.0, height=20.0, thickness=2.0, pitch=3.0, turns=2.0, clearance=0.1)


def test_screw_builds_two_solids_side_by_side():
    m = load("round_container_screw_lid")
    b, l = solids(m.round_container_screw_lid())
    bb, lb = b.BoundingBox(), l.BoundingBox()
    assert abs(bb.zlen - 22) < 0.01 and abs(lb.zlen - 11) < 0.01  # lid: 2 + band 9
    # wall: half the thickness for the neck, the thread (0.9), the gap (0.1), half the thickness for the skirt
    assert abs(bb.xlen - 36) < 0.01 and abs(lb.xlen - 36) < 0.01
    assert abs(bb.zmin) < 1e-6 and abs(lb.zmin) < 1e-6 and lb.xmin > bb.xmax


def test_screw_lid_fits_and_keeps_inside_space():
    m = load("round_container_screw_lid")
    b, l = m.body(**SCREW), m.lid(**SCREW)
    assert overlap(b, l) < 0.01
    c = cavity(30, 20, 2)
    assert overlap(b, c) < 0.01 and overlap(l, c) < 0.01


def test_screw_threads_engage():
    """Lifting the lid straight up must collide: the threads overlap radially."""
    m = load("round_container_screw_lid")
    b, l = m.body(**SCREW), m.lid(**SCREW)
    assert overlap(b, l.translate(cq.Vector(0, 0, 1.5))) > 1


def test_screw_unscrews():
    """Turning 90 degrees while rising a quarter pitch stays clear."""
    m = load("round_container_screw_lid")
    b, l = m.body(**SCREW), m.lid(**SCREW)
    moved = l.rotate(cq.Vector(0, 0, 0), cq.Vector(0, 0, 1), 90).translate(cq.Vector(0, 0, 0.75))
    assert overlap(b, moved) < 0.01


@pytest.mark.parametrize("kw", [dict(diameter=8, height=5), dict(turns=0.2), dict(pitch=30), dict(clearance=0)])
def test_screw_edge_cases_build(kw):
    solids(load("round_container_screw_lid").round_container_screw_lid(**kw))


@pytest.mark.parametrize("diameter", [8, 15, 22, 30, 40, 57, 80, 106, 113, 120, 127, 155])
def test_screw_thread_is_fused_at_every_size(diameter):
    """The thread adds its volume to both parts: a failed fuse leaves a bare cup."""
    m = load("round_container_screw_lid")
    args = {**SCREW, "diameter": diameter}
    r, neck, height, thickness, pitch, turns, depth, clearance, band, outside = m.sizes(**args)
    b, l = m.body(**args), m.lid(**args)
    assert b.isValid() and l.isValid()
    pi = 3.141592653589793
    top = thickness + height
    cup = pi * (outside**2 * (top - band) + neck**2 * band - r**2 * height)
    bore = neck + depth + clearance
    cap = pi * (outside**2 * (band + thickness) - bore**2 * band)
    male = 1.35 * 2 * pi * (neck + 0.4) * 2  # section area x mean circumference x turns
    assert 0.9 * male < b.Volume() - cup < 1.1 * male
    assert 0.6 * male < l.Volume() - cap < 1.0 * male  # same turns, narrower crest


@pytest.mark.parametrize(
    "kw", [dict(), dict(diameter=8.0, height=5.0), dict(thickness=1.0), dict(pitch=5.0, height=40.0)]
)
def test_screw_lid_is_flush_with_the_jar(kw):
    """Closed, the lid's outside continues the jar's: the thread sits on a neck set in from the edge."""
    m = load("round_container_screw_lid")
    args = {**SCREW, **kw}
    r, neck, height, thickness, pitch, turns, depth, clearance, band, outside = m.sizes(**args)
    b, l = m.body(**args), m.lid(**args)
    bb, lb = b.BoundingBox(), l.BoundingBox()
    assert abs(bb.xlen - 2 * outside) < 0.01 and abs(lb.xlen - 2 * outside) < 0.01
    assert abs(lb.zmin - (bb.zmax - band)) < 0.01  # the skirt comes down to the jar's shoulder
    assert neck - r >= 0.799 and outside - (neck + depth + clearance) >= 0.799  # neck and skirt walls
    shell = cq.Solid.makeCylinder(outside + 5, 500, cq.Vector(0, 0, -5)).cut(
        cq.Solid.makeCylinder(outside + 0.001, 500, cq.Vector(0, 0, -5))
    )
    assert overlap(b, shell) < 1e-6 and overlap(l, shell) < 1e-6  # nothing stands proud, the thread least of all


@pytest.mark.parametrize("diameter", [15, 40, 60, 113])
def test_silica_screw_builds_at_every_size(diameter):
    m = load("round_silica_gel_container_screw_lid")
    plain = load("round_container_screw_lid")
    b, l = solids(m.round_silica_gel_container_screw_lid(diameter=diameter))
    pb, pl = solids(plain.round_container_screw_lid(diameter=diameter, height=30.0))
    assert 0.5 * pb.Volume() < b.Volume() < pb.Volume() and 0.5 * pl.Volume() < l.Volume() < pl.Volume()


# ---- round_silica_gel_container_press_lid


def test_silica_press_is_slotted_and_still_closes():
    plain, m = load("round_container_press_lid"), load("round_silica_gel_container_press_lid")
    kw = dict(diameter=40.0, height=30.0)
    b, l = solids(m.round_silica_gel_container_press_lid(**kw))
    pb, pl = solids(plain.round_container_press_lid(**kw))
    assert b.Volume() < 0.9 * pb.Volume() and l.Volume() < 0.97 * pl.Volume()
    assert abs(b.BoundingBox().zlen - pb.BoundingBox().zlen) < 0.01  # rim untouched
    # mating band solid: the top ledge (5 mm) of the body is identical to the plain one
    top = pb.BoundingBox().zmax
    band = cq.Solid.makeCylinder(40, 5, cq.Vector(0, 0, top - 5))
    assert abs(b.intersect(band).Volume() - pb.intersect(band).Volume()) < 0.01


def test_silica_press_slot_cap():
    m = load("round_silica_gel_container_press_lid")
    with pytest.raises(ValueError, match="600"):
        m.round_silica_gel_container_press_lid(diameter=150, slot=0.5, slot_gap=0.4)


@pytest.mark.parametrize("kw", [dict(diameter=8, height=5), dict(slot_length=500), dict(slot=30)])
def test_silica_press_edge_cases_build(kw):
    solids(load("round_silica_gel_container_press_lid").round_silica_gel_container_press_lid(**kw))


# ---- round_silica_gel_container_screw_lid


def test_silica_screw_is_slotted_and_thread_intact():
    plain, m = load("round_container_screw_lid"), load("round_silica_gel_container_screw_lid")
    kw = dict(diameter=40.0, height=30.0)
    b, l = solids(m.round_silica_gel_container_screw_lid(**kw))
    pb, pl = solids(plain.round_container_screw_lid(**kw))
    assert b.Volume() < 0.95 * pb.Volume() and l.Volume() < pl.Volume()
    band = cq.Solid.makeCylinder(40, 9, cq.Vector(0, 0, 32 - 9))  # the top 9 mm of the body
    assert abs(b.intersect(band).Volume() - pb.intersect(band).Volume()) < 0.01


def test_silica_screw_slot_cap():
    m = load("round_silica_gel_container_screw_lid")
    with pytest.raises(ValueError, match="600"):
        m.round_silica_gel_container_screw_lid(diameter=150, slot=0.5, slot_gap=0.4)


@pytest.mark.parametrize("kw", [dict(diameter=8, height=5), dict(height=10), dict(slot=30)])
def test_silica_screw_edge_cases_build(kw):
    solids(load("round_silica_gel_container_screw_lid").round_silica_gel_container_screw_lid(**kw))


# ---- found in review


@pytest.mark.parametrize("kw", [dict(turns=1.0), dict(height=5.0), dict(diameter=8.0, height=5.0), dict()])
def test_screw_lid_cannot_lift_off(kw):
    """Even one turn of thread holds the lid: its ridge sits under the jar's."""
    m = load("round_container_screw_lid")
    args = {**SCREW, **kw}
    pitch = m.sizes(**args)[4]
    b, l = m.body(**args), m.lid(**args)
    assert overlap(b, l) < 0.01
    assert overlap(b, l.translate(cq.Vector(0, 0, pitch / 4))) > 0.2
    moved = l.rotate(cq.Vector(0, 0, 0), cq.Vector(0, 0, 1), 90).translate(cq.Vector(0, 0, pitch / 4))
    assert overlap(b, moved) < 0.01


def test_screw_many_turns_is_capped():
    solids(load("round_container_screw_lid").round_container_screw_lid(height=150, pitch=1, turns=100))


def test_press_groove_never_severs_the_lid():
    m = load("round_container_press_lid")
    solids(m.round_container_press_lid(diameter=80, height=2, thickness=0.8, ledge=1, clearance=0.4, top_ratio=0.1))
    s = load("round_silica_gel_container_press_lid")
    kw = dict(thickness=0.4, clearance=0.2)
    lid = solids(s.round_silica_gel_container_press_lid(**kw))[1]
    plain = solids(m.round_container_press_lid(diameter=40.0, height=30.0, **kw))[1]
    assert abs(lid.BoundingBox().zlen - plain.BoundingBox().zlen) < 0.01


@pytest.mark.parametrize("kw", [dict(clearance=0.5), dict(clearance=0.3), dict(thickness=1.2), dict(clearance=2.0)])
def test_press_snaps_and_seats_at_any_clearance(kw):
    m = load("round_container_press_lid")
    b, l = solids(m.round_container_press_lid(**kw))
    args = {**PRESS, **kw}
    r, R, thickness, ledge, clearance, lower, upper = m.sizes(**args)
    bead, groove = m.ridges(thickness, clearance, 3.0, 2.0)
    assert groove >= 0 and bead > clearance
    assert (thickness - clearance) / 2 - groove >= 0.399  # wall left behind the groove
    b, l = m.body(**args, ridge=bead), m.lid(**args, ridge=groove)
    assert overlap(b, l) < 0.01
    assert overlap(b, l.translate(cq.Vector(0, 0, ledge / 4))) > 0.02
