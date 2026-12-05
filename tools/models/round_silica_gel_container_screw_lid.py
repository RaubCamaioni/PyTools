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


MAX_SLOTS = 600  # each slot costs sandbox time; past this a run would not finish


def grid(span: float, pitch: float) -> list[float]:
    """Centres spaced by pitch and centred on zero, all within +-span / 2 (none when span is negative)."""
    if span < 0:
        return []
    count = int(span // pitch) + 1
    return [(i - (count - 1) / 2) * pitch for i in range(count)]


def segments(start: float, end: float, longest: float, gap: float) -> tuple[list[float], float]:
    """Split start..end into equal slots no longer than longest with gap between: their centres and length."""
    span = end - start
    if span <= 0:
        return [], 0.0
    count = max(1, int(np.ceil((span + gap) / (longest + gap))))
    length = (span - (count - 1) * gap) / count
    return [start + length / 2 + i * (length + gap) for i in range(count)], length


def wall_plan(radius: float, z0: float, z1: float, slot: float, gap: float, longest: float) -> tuple:
    """Upright slots around a wall of this inside radius, from z0 to z1: how many around, their heights, length."""
    around = int(2 * np.pi * radius // (slot + gap))
    zs, length = segments(z0, z1, longest, gap)
    if around < 1 or length < slot:
        return 0, [], 0.0
    return around, zs, length


def disc_plan(radius: float, slot: float, gap: float, longest: float) -> list[tuple]:
    """Parallel slots filling a disc of this radius: for each row its x, the y centres of its slots, their length."""
    rows = []
    for x in grid(2 * radius - slot, slot + gap):
        reach = radius**2 - (abs(x) + slot / 2) ** 2
        if reach <= 0:
            continue
        half = float(np.sqrt(reach))
        ys, length = segments(-half, half, longest, gap)
        if length >= slot:
            rows.append((x, ys, length))
    return rows


def slot_count(walls: list[tuple], discs: list[list[tuple]]) -> int:
    """How many slots these plans would cut."""
    return sum(around * len(zs) for around, zs, _ in walls) + sum(len(ys) for rows in discs for _, ys, _ in rows)


def check(count: int) -> None:
    if count > MAX_SLOTS:
        raise ValueError(f"more than {MAX_SLOTS} slots: use a wider slot or slot_gap, or a smaller container")


def slot_sizes(slot: float, slot_gap: float, slot_length: float) -> tuple[float, float, float]:
    """The slot width, gap and longest length, kept printable."""
    slot = max(0.5, slot)
    slot_gap = max(0.4, slot_gap)
    return slot, slot_gap, max(slot * 2 + slot_gap, slot_length)  # so a split slot is never shorter than wide


def outline(plane: cq.Workplane, points: list, length: float, slot: float) -> cq.Workplane:
    """Slots standing along the plane's second axis at each point; one too short for straight sides is a hole."""
    spots = plane.pushPoints(points)
    return spots.slot2D(length, slot, 90) if length > slot + 0.01 else spots.circle(slot / 2)


def wall_cutters(plan: tuple, radius: float, thickness: float, slot: float) -> list[cq.Solid]:
    """Cutters for a wall_plan, each passing straight out through a wall this thick."""
    around, zs, length = plan
    if not around:
        return []
    plane = cq.Workplane("XZ").workplane(offset=radius - 1)
    spoke = outline(plane, [(0, z) for z in zs], length, slot).extrude(thickness + 2).val()
    axis = cq.Vector(0, 0, 0), cq.Vector(0, 0, 1)
    return [s for i in range(around) for s in spoke.rotate(*axis, i * 360 / around).Solids()]


def disc_cutters(rows: list[tuple], z: float, thickness: float, slot: float) -> list[cq.Solid]:
    """Cutters for a disc_plan, passing up through a plate this thick whose underside is at z."""
    cutters = []
    for x, ys, length in rows:
        plane = cq.Workplane("XY").workplane(offset=z - 1)
        cutters += outline(plane, [(x, y) for y in ys], length, slot).extrude(thickness + 2).val().Solids()
    return cutters


def perforate(part: cq.Solid, cutters: list[cq.Solid]) -> cq.Solid:
    """Cut every slot in one pass."""
    if not cutters:
        return part
    pieces = part.cut(*cutters, tol=0.001).Solids()
    if len(pieces) != 1:
        raise ValueError("the slots cut the part in two: use a wider slot_gap or a thicker wall")
    return pieces[0]


def round_silica_gel_container_screw_lid(
    diameter: float = 40.0,
    height: float = 30.0,
    thickness: float = 2.0,
    slot: float = 2.0,
    slot_gap: float = 2.0,
    slot_length: float = 12.0,
    pitch: float = 3.0,
    turns: float = 2.0,
    clearance: float = 0.1,
) -> cq.Workplane:
    """A round screw-lid jar for silica gel packets, lid flush with the jar: wall, floor and lid top are slotted.

    diameter and height are the inside space for the packets. slot is the slot width, slot_gap the
    solid material between slots and slot_length the longest a slot may be before it is split in two.
    The slots let air reach the packets. pitch and turns size the thread, which is on a neck set in from
    the edge; the threaded band and the lid's skirt stay solid. A model may
    have 600 slots at most: a large jar needs a wider slot or slot_gap. Drop the closed jar into a
    larger container to keep it dry.
    """
    slot, gap, longest = slot_sizes(slot, slot_gap, slot_length)
    args = (diameter, height, thickness, pitch, turns, clearance)
    r, neck, height, thickness, pitch, turns, depth, clearance, band, outside = sizes(*args)
    top = thickness + height

    disc = disc_plan(r - gap, slot, gap, longest)
    wall = wall_plan(r, thickness + gap / 2, top - band - gap, slot, gap, longest)
    check(slot_count([wall], [disc, disc]))

    lower_part = perforate(
        body(*args), wall_cutters(wall, r, outside - r, slot) + disc_cutters(disc, 0, thickness, slot)
    )
    upper_part = perforate(lid(*args), disc_cutters(disc, top, thickness, slot))
    # turned open side up and set down beside the jar, ready to print
    upper_part = upper_part.rotate(cq.Vector(0, 0, 0), cq.Vector(1, 0, 0), 180).translate(
        cq.Vector(outside * 2 * 1.2, 0, top + thickness)
    )
    return cq.Workplane(obj=cq.Compound.makeCompound([lower_part, upper_part]))
