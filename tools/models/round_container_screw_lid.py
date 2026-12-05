import cadquery as cq
import numpy as np


def thread(radius: float, pitch: float, turns: float, depth: float, crest: float, inward: bool) -> cq.Compound:
    """A right-hand helical ridge on a cylinder of this radius, its centre line climbing from z = 0.

    The ridge is a trapezoid with 45 degree flanks, crest wide at its tip: it prints without supports.
    It stands out from the cylinder, or into it when inward, and is rooted 0.2 mm inside the wall.
    It is made half a turn at a time, end to end: one long ridge makes the site's preview drawing very slow.
    """
    side = -1 if inward else 1
    root = crest / 2 + depth
    outline = [
        (radius - side * 0.2, -root),
        (radius, -root),
        (radius + side * depth, -crest / 2),
        (radius + side * depth, crest / 2),
        (radius, root),
        (radius - side * 0.2, root),
    ]
    count = max(1, int(np.ceil(turns * 2 - 1e-9)))
    each = turns / count
    helix = cq.Wire.makeHelix(pitch, pitch * each, radius)
    piece = cq.Workplane("XZ").polyline(outline).close().sweep(cq.Workplane(obj=helix), isFrenet=True).val()
    origin, up = cq.Vector(0, 0, 0), cq.Vector(0, 0, 1)
    # 37 degrees round, so no blunt end sits on the seam every cylinder has at angle zero
    pieces = [piece.rotate(origin, up, 37 + 360 * each * i).translate(up * pitch * each * i) for i in range(count)]
    return cq.Compound.makeCompound(pieces)


def join(part: cq.Shape, ridge: cq.Compound) -> cq.Solid:
    """Fuse a thread onto its wall. The tolerance matters: an exact fuse silently drops the ridge at some sizes."""
    joined = part.fuse(*ridge.Solids(), tol=0.001).Solids()
    if len(joined) != 1:
        raise ValueError("the thread did not join the wall: try a slightly different diameter or pitch")
    return joined[0]


def sizes(diameter, height, thickness, pitch, turns, clearance):
    """Inside and neck radius, height, thickness, pitch, turns, thread depth, clearance, thread band, outside radius.

    The wall is built up from the inside out: the neck, the thread, the gap and the lid's skirt. Below the
    neck the jar's wall is all of that in one piece, which is what lets the lid sit flush with it.
    """
    thickness = max(0.4, thickness)
    r = max(1.0, diameter / 2)
    height = max(2.0, height)
    pitch = min(max(1.0, pitch), height / 2)  # the band (turns + 1 pitches) never outgrows the wall
    turns = max(1.0, min(turns, 10.0, height / pitch - 1))
    clearance = min(max(0.0, clearance), pitch / 12, thickness / 2)  # more would leave the lid's ridge no crest
    depth = pitch * 0.3
    half = max(0.8, thickness / 2)  # the neck's wall, and the skirt's
    neck = r + half
    return (
        r,
        neck,
        height,
        thickness,
        pitch,
        turns,
        depth,
        clearance,
        pitch * (turns + 1),
        neck + depth + clearance + half,
    )


def revolve(points: list) -> cq.Workplane:
    """Spin a closed (radius, z) outline around the Z axis."""
    return cq.Workplane("XZ").polyline(points).close().revolve(360, (0, 0, 0), (0, 1, 0))


def body(diameter, height, thickness, pitch, turns, clearance) -> cq.Solid:
    """The jar, standing on z = 0. Its top band is a neck set in from the outside, with the thread around it."""
    r, neck, height, thickness, pitch, turns, depth, clearance, band, outside = sizes(
        diameter, height, thickness, pitch, turns, clearance
    )
    top = thickness + height
    shoulder = top - band
    cup = revolve(
        [
            (0, 0),
            (outside, 0),
            (outside, shoulder),
            (neck, shoulder),
            (neck, top),
            (r, top),
            (r, thickness),
            (0, thickness),
        ]
    )
    ridge = thread(neck, pitch, turns, depth, pitch * 0.2, False).translate(cq.Vector(0, 0, shoulder + pitch / 2))
    return join(cup.val(), ridge)


def lid(diameter, height, thickness, pitch, turns, clearance) -> cq.Solid:
    """The lid where it sits when screwed down: its top plate on the jar's rim, its skirt flush with the jar."""
    r, neck, height, thickness, pitch, turns, depth, clearance, band, outside = sizes(
        diameter, height, thickness, pitch, turns, clearance
    )
    top = thickness + height
    shoulder = top - band
    bore = neck + depth + clearance
    cap = revolve(
        [(0, top + thickness), (outside, top + thickness), (outside, shoulder), (bore, shoulder), (bore, top), (0, top)]
    )
    # half a turn round from the jar's thread, which puts it half a pitch lower: each ridge runs in the
    # other's groove, and the lid's ridge is hooked under the jar's, so the lid cannot lift off
    ridge = (
        thread(bore, pitch, turns, depth, pitch * 0.2 - 2 * clearance, True)
        .rotate(cq.Vector(0, 0, 0), cq.Vector(0, 0, 1), 180)
        .translate(cq.Vector(0, 0, shoulder + pitch / 2))
    )
    return join(cap.val(), ridge)


def round_container_screw_lid(
    diameter: float = 30.0,
    height: float = 20.0,
    thickness: float = 2.0,
    pitch: float = 3.0,
    turns: float = 2.0,
    clearance: float = 0.1,
) -> cq.Workplane:
    """A round jar and its screw-on lid side by side; closed, the lid sits flush with the jar.

    diameter and height are the inside space of the closed jar. The thread is on a neck set in from
    the edge, so the jar's wall is thicker than thickness: half of it for the neck, the thread, the
    gap and half of it for the lid's skirt. It prints without supports. pitch is the distance the lid climbs
    in one turn and turns how many turns of thread the jar has. clearance is the gap left between the
    two threads: raise it if the lid binds (it is held to a twelfth of pitch, so raise pitch too
    for a very loose fit). pitch is at most half of height and turns between 1 and 10.
    """
    args = (diameter, height, thickness, pitch, turns, clearance)
    r, neck, height, thickness, pitch, turns, depth, clearance, band, outside = sizes(*args)
    # turned open side up and set down beside the jar, ready to print
    upper_part = (
        lid(*args)
        .rotate(cq.Vector(0, 0, 0), cq.Vector(1, 0, 0), 180)
        .translate(cq.Vector(outside * 2 * 1.2, 0, height + thickness * 2))
    )
    return cq.Workplane(obj=cq.Compound.makeCompound([body(*args), upper_part]))
