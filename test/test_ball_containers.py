"""Geometry tests for the ball container models. Needs cadquery and pytest (not in the server venv)."""

import importlib
import pathlib
import sys

import cadquery as cq
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "tools" / "models"))

O, X, Z = cq.Vector(0, 0, 0), cq.Vector(1, 0, 0), cq.Vector(0, 0, 1)


def load(name):
    return importlib.import_module(name)


def solids(wp):
    out = wp.val().Solids()
    assert len(out) == 2 and all(s.isValid() for s in out)
    return out


def overlap(a, b):
    return a.intersect(b).Volume()


def check_ball(b, l, inside, outside, whole_skin=True):
    """Closed, the halves do not collide, are a ball outside and leave a ball free inside."""
    assert b.isValid() and l.isValid()
    assert overlap(b, l) < 0.01
    hollow = cq.Solid.makeSphere(inside - 0.2, O, Z, -90, 90, 360)
    assert overlap(b, hollow) < 0.01 and overlap(l, hollow) < 0.01
    beyond = cq.Solid.makeSphere(outside + 20, O, Z, -90, 90, 360).cut(
        cq.Solid.makeSphere(outside + 0.001, O, Z, -90, 90, 360)
    )
    assert overlap(b, beyond) < 1e-6 and overlap(l, beyond) < 1e-6
    both = b.fuse(l)
    box = both.BoundingBox()
    for length in (box.xlen, box.ylen, box.zlen):
        assert abs(length - 2 * outside) < 0.02
    # a smooth ball: the two together fill the whole shell at the join, bar the hidden gaps inside it
    if not whole_skin:
        return
    skin = cq.Solid.makeSphere(outside, O, Z, -90, 90, 360).cut(cq.Solid.makeSphere(outside - 0.3, O, Z, -90, 90, 360))
    assert overlap(both, skin) > 0.999 * skin.Volume()


# ---- ball_container_screw_lid

SCREW = dict(diameter=40.0, thickness=2.0, pitch=2.0, turns=1.5, clearance=0.1)
SCREW_CASES = [dict(), dict(diameter=28.0), dict(diameter=80.0, pitch=3.0, turns=2.0), dict(thickness=4.0)]


def test_ball_screw_builds_two_halves_side_by_side():
    m = load("ball_container_screw_lid")
    b, l = solids(m.ball_container_screw_lid())
    bb, lb = b.BoundingBox(), l.BoundingBox()
    assert abs(bb.zmin) < 1e-6 and abs(lb.zmin) < 1e-6 and lb.xmin > bb.xmax
    assert abs(bb.xlen - lb.xlen) < 0.01 and 44 < bb.xlen < 50


@pytest.mark.parametrize("kw", SCREW_CASES)
def test_ball_screw_closes_into_a_ball(kw):
    m = load("ball_container_screw_lid")
    args = {**SCREW, **kw}
    r, neck, bore, pitch, turns, depth, gap, s = m.sizes(**args)
    check_ball(m.body(**args), m.lid(**args), r, s["outside"])


@pytest.mark.parametrize("kw", SCREW_CASES)
def test_ball_screw_holds_and_unscrews(kw):
    m = load("ball_container_screw_lid")
    args = {**SCREW, **kw}
    pitch = m.sizes(**args)[3]
    b, l = m.body(**args), m.lid(**args)
    assert overlap(b, l.translate(Z * pitch / 4)) > 0.2  # pulled straight apart, the threads collide
    assert overlap(b, l.rotate(O, Z, 90).translate(Z * pitch / 4)) < 0.01  # turned a quarter, it rises free


@pytest.mark.parametrize("kw", [dict(diameter=30.0, pitch=5.0, turns=6.0), dict(clearance=0), dict(diameter=150.0)])
def test_ball_screw_edge_cases_build(kw):
    solids(load("ball_container_screw_lid").ball_container_screw_lid(**kw))


def test_ball_screw_too_small_says_so():
    with pytest.raises(ValueError, match="too small"):
        load("ball_container_screw_lid").ball_container_screw_lid(diameter=10.0)


def test_ball_screw_prints_without_supports_at_the_join():
    """As laid out, no face near the bed leans out past 45 degrees (the dome's inside, higher up, may)."""
    m = load("ball_container_screw_lid")
    r, neck, bore, pitch, turns, depth, gap, s = m.sizes(**SCREW)
    for part in solids(m.ball_container_screw_lid()):
        verts, tris = part.tessellate(0.02, 0.1)
        for a, b_, c in tris:
            pa, pb, pc = verts[a], verts[b_], verts[c]
            n = (pb - pa).cross(pc - pa)
            if n.Length < 1e-9:
                continue
            centre_z = (pa.z + pb.z + pc.z) / 3
            if 0.05 < centre_z < s["top"] + gap and n.z / n.Length < -0.72:
                span = max(abs(pa.x - pb.x), abs(pa.y - pb.y), abs(pa.x - pc.x), abs(pa.y - pc.y))
                flat_ring = abs(centre_z - s["top"]) < 0.05  # the 0.6 mm land where the rims meet
                assert flat_ring, (centre_z, n.z / n.Length, span)


# ---- ball_container_press_lid

PRESS = dict(diameter=40.0, thickness=2.0, ledge=4.0, clearance=0.1)
PRESS_CASES = [dict(), dict(diameter=16.0), dict(diameter=80.0, ledge=8.0), dict(thickness=4.0, clearance=0.3)]


def test_ball_press_builds_two_halves_side_by_side():
    m = load("ball_container_press_lid")
    b, l = solids(m.ball_container_press_lid())
    bb, lb = b.BoundingBox(), l.BoundingBox()
    assert abs(bb.zmin) < 1e-6 and abs(lb.zmin) < 1e-6 and lb.xmin > bb.xmax
    assert abs(bb.xlen - lb.xlen) < 0.01 and 44 < bb.xlen < 48


@pytest.mark.parametrize("kw", PRESS_CASES)
def test_ball_press_closes_into_a_ball_and_snaps(kw):
    m = load("ball_container_press_lid")
    args = {**PRESS, **kw}
    r, neck, bore, ledge, gap, half, s = m.sizes(**args)
    bead, groove = m.ridges(half, gap, 3.0, 2.0)
    assert bead > gap and half - groove >= 0.399
    b, l = m.body(**args, ridge=bead), m.lid(**args, ridge=groove)
    check_ball(b, l, r, s["outside"])
    assert overlap(b, l.translate(Z * ledge / 4)) > 0.02  # the rim has to spring over the bead


@pytest.mark.parametrize(
    "kw", [dict(clearance=0), dict(ridge_top=0, ridge_bot=0), dict(diameter=150.0), dict(ledge=50)]
)
def test_ball_press_edge_cases_build(kw):
    solids(load("ball_container_press_lid").ball_container_press_lid(**kw))


def test_ball_press_too_small_says_so():
    with pytest.raises(ValueError, match="too small"):
        load("ball_container_press_lid").ball_container_press_lid(diameter=10.0, thickness=6.0)


# ---- slotted balls

SLOTTED = [
    ("ball_silica_gel_container_press_lid", (4.0, 0.1, 2.0, 3.0)),
    ("ball_silica_gel_container_screw_lid", (2.0, 1.5, 0.1)),
]
SLOT_ARGS = (1.5, 1.5, 12.0)


def unslotted(m, name, diameter, rest):
    if "press" in name:
        r, neck, bore, ledge, gap, half, s = m.sizes(diameter, 2.0, rest[0], rest[1])
        bead, groove = m.ridges(half, gap, rest[3], rest[2])
        return m.body(diameter, 2.0, rest[0], rest[1], bead), m.lid(diameter, 2.0, rest[0], rest[1], groove)
    return m.body(diameter, 2.0, *rest), m.lid(diameter, 2.0, *rest)


@pytest.mark.parametrize("name,rest", SLOTTED)
@pytest.mark.parametrize("diameter", [40.0, 28.0, 80.0])
def test_slotted_ball_is_slotted_symmetric_and_still_a_ball(name, rest, diameter):
    m = load(name)
    b, l, s = m.parts(diameter, 2.0, *SLOT_ARGS, *rest)
    out = s["outside"]
    assert len(b.Solids()) == 1 and len(l.Solids()) == 1
    check_ball(b, l, diameter / 2, out, whole_skin=False)
    pb, pl = unslotted(m, name, diameter, rest)
    assert b.Volume() < 0.95 * pb.Volume() and l.Volume() < 0.95 * pl.Volume()
    # the band over the joint is untouched, and is centred on the equator
    reach = m.band(s, 1.5) - 0.05
    solid = cq.Solid.makeCylinder(out + 5, 2 * reach, cq.Vector(0, 0, -reach))
    assert abs(overlap(b, solid) - overlap(pb, solid)) < 0.01 and abs(overlap(l, solid) - overlap(pl, solid)) < 0.01
    # closed, the outside is the same above the equator as below it
    skin = cq.Solid.makeSphere(out, O, Z, -90, 90, 360).cut(cq.Solid.makeSphere(out - 0.3, O, Z, -90, 90, 360))
    shown = b.fuse(l).intersect(skin)
    upper = shown.intersect(cq.Solid.makeCylinder(out + 5, out + 5, O)).Volume()
    assert upper < 0.97 * skin.Volume() / 2 and abs(2 * upper - shown.Volume()) < 0.002 * shown.Volume()


@pytest.mark.parametrize("name,rest", SLOTTED)
def test_slotted_ball_tool_builds_and_caps_slots(name, rest):
    m = load(name)
    b, l = solids(getattr(m, name)())
    assert abs(b.BoundingBox().zmin) < 1e-6 and abs(l.BoundingBox().zmin) < 1e-6
    solids(getattr(m, name)(slot=30.0))
    solids(getattr(m, name)(slot_length=500.0))
    with pytest.raises(ValueError, match="600"):
        getattr(m, name)(diameter=200.0, slot=0.5, slot_gap=0.4)
