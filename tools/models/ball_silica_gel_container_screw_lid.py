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


def shell(r: float, neck: float, bore: float, half: float, reach: float, gap: float, centred: bool = False):
    """Where the two halves meet, for a neck standing reach above its shoulder; None when the ball is too small.

    Seen in section, the ball's centre at z = 0: the lower half carries a neck (a cylinder of radius neck) that
    stands up inside the upper half, whose rim is bored out to radius bore to take it. Every step in either
    half is a 45 degree cone, so both print dome up, rim on the bed, with no supports at the join. The rims
    meet at z = seam: on the equator, or below it when centred, which puts the middle of the joint on the
    equator so the closed ball is the same above and below.
    """
    outside, seam = bore + half, 0.0
    for _ in range(80):  # the outside radius, the seam and the height of the shoulder depend on each other
        edge = float(np.sqrt(max(outside**2 - seam**2, 0.0)))  # the outside radius where the rims meet
        land = min(0.6, (edge - bore) / 2)  # the flat ring where the two rims touch
        rise = edge - land - neck  # the cone from the land up to the neck is this tall
        if centred:
            seam = -(rise + reach + gap) / 2
        top = seam + rise + reach  # the neck's rim
        outside = float(np.hypot(bore + half, max(top + gap, -seam)))  # leaves the skirt half thick at its ends
    edge = float(np.sqrt(outside**2 - seam**2))
    land = min(0.6, (edge - bore) / 2)
    shoulder = seam + edge - land - neck
    top = shoulder + reach
    across = bore + top + gap
    if top >= r * 0.9 or across**2 >= 2 * r**2:
        return None
    # the cone that closes the bore above the neck, from (bore, top + gap) in and up to the inner sphere
    seat_z = (across - float(np.sqrt(2 * r**2 - across**2))) / 2
    seat = (across - seat_z, seat_z)
    return dict(outside=outside, land=land, edge=edge, seam=seam, shoulder=shoulder, top=top, seat=seat)


def on_sphere(radius: float, start: tuple, end: tuple) -> tuple:
    """The point of a sphere's section half way between two points on it."""
    angle = (np.arctan2(start[1], start[0]) + np.arctan2(end[1], end[0])) / 2
    return float(radius * np.cos(angle)), float(radius * np.sin(angle))


def spin(outline: cq.Workplane) -> cq.Solid:
    return outline.close().revolve(360, (0, 0, 0), (0, 1, 0)).val()


def lower_half(r: float, neck: float, s: dict) -> cq.Solid:
    """The half with the neck, as it sits when the ball is closed: dome down, its rim at the seam."""
    out, rim = s["outside"], (float(np.sqrt(r**2 - s["top"] ** 2)), s["top"])
    return spin(
        cq.Workplane("XZ")
        .moveTo(0, -out)
        .threePointArc(on_sphere(out, (0, -out), (s["edge"], s["seam"])), (s["edge"], s["seam"]))
        .lineTo(s["edge"] - s["land"], s["seam"])
        .lineTo(neck, s["shoulder"])
        .lineTo(neck, s["top"])
        .lineTo(*rim)
        .threePointArc(on_sphere(r, rim, (0, -r)), (0, -r))
    )


def upper_half(r: float, bore: float, gap: float, s: dict) -> cq.Solid:
    """The half that goes over the neck, as it sits when the ball is closed: dome up, its rim at the seam."""
    out, inner = s["outside"], s["edge"] - s["land"]
    return spin(
        cq.Workplane("XZ")
        .moveTo(0, out)
        .threePointArc(on_sphere(out, (0, out), (s["edge"], s["seam"])), (s["edge"], s["seam"]))
        .lineTo(inner, s["seam"])
        .lineTo(bore, s["seam"] + inner - bore)
        .lineTo(bore, s["top"] + gap)
        .lineTo(*s["seat"])
        .threePointArc(on_sphere(r, s["seat"], (0, r)), (0, r))
    )


def sizes(diameter, thickness, pitch, turns, clearance):
    """Inside radius, neck radius, bore radius, pitch, turns, thread depth, clearance and the shell's measures."""
    r = max(5.0, diameter / 2)
    half = max(0.8, thickness / 2)  # the neck's wall, and the skirt's
    pitch = max(1.0, pitch)
    turns = max(1.0, min(turns, 10.0))
    neck = r + half
    while True:  # shorten, then fine down, the thread until it fits inside the ball
        gap = min(max(0.0, clearance), pitch / 12, half / 2)
        depth = pitch * 0.3
        bore = neck + depth + gap
        s = shell(r, neck, bore, half, pitch * (turns + 1), gap, True)
        if s is not None:
            return r, neck, bore, pitch, turns, depth, gap, s
        if turns > 1.0:
            turns = max(1.0, turns - 0.25)
        elif pitch > 1.0:
            pitch = max(1.0, pitch * 0.9)
        else:
            raise ValueError("the ball is too small for a thread: use a larger diameter or a smaller thickness")


def body(diameter, thickness, pitch, turns, clearance) -> cq.Solid:
    """The lower half, with the thread around its neck, as it sits when the ball is closed."""
    r, neck, bore, pitch, turns, depth, gap, s = sizes(diameter, thickness, pitch, turns, clearance)
    ridge = thread(neck, pitch, turns, depth, pitch * 0.2, False).translate(cq.Vector(0, 0, s["shoulder"] + pitch / 2))
    return join(lower_half(r, neck, s), ridge)


def lid(diameter, thickness, pitch, turns, clearance) -> cq.Solid:
    """The upper half, with the thread inside its rim, as it sits when the ball is screwed shut."""
    r, neck, bore, pitch, turns, depth, gap, s = sizes(diameter, thickness, pitch, turns, clearance)
    # half a turn round from the lower half's thread, which puts it half a pitch lower: each ridge runs in
    # the other's groove, and this one is hooked under the other, so the halves cannot pull apart
    ridge = (
        thread(bore, pitch, turns, depth, pitch * 0.2 - 2 * gap, True)
        .rotate(cq.Vector(0, 0, 0), cq.Vector(0, 0, 1), 180)
        .translate(cq.Vector(0, 0, s["shoulder"] + pitch / 2))
    )
    return join(upper_half(r, bore, gap, s), ridge)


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


def dome_plan(r: float, low: float, slot: float, gap: float, longest: float) -> tuple:
    """The slots for one dome of inside radius r, whose wall may be cut from low above the join upward.

    The top of the dome, out to 0.7 of the radius, gets straight slots cut down through it like a floor;
    the steeper wall below gets upright slots all the way round. Both print as laid out, dome up.
    """
    cap = 0.7 * r
    cap_z = float(np.sqrt(r**2 - cap**2))  # the inside of the dome is this high where the cap begins
    high = cap_z - gap
    reach = float(np.sqrt(r**2 - high**2)) if high > 0 else r  # the inside radius at the top of the wall slots
    return wall_plan(reach, low, high, slot, gap, longest), disc_plan(cap - 1.5, slot, gap, longest), cap_z, reach


def band(s: dict, gap: float) -> float:
    """How far above and below the equator the wall stays solid, to cover the joint inside it."""
    return max(s["seat"][1], -s["seam"]) + gap


def dome_cutters(plan: tuple, outside: float, slot: float, up: bool) -> list[cq.Solid]:
    """The cutters for a dome_plan, for the dome above the join, or mirrored for the one below it."""
    wall, disc, cap_z, reach = plan
    cutters = wall_cutters(wall, reach, outside - reach, slot) + disc_cutters(disc, cap_z, outside - cap_z, slot)
    return cutters if up else [c.mirror("XY") for c in cutters]


def parts(diameter, thickness, slot, slot_gap, slot_length, pitch, turns, clearance) -> tuple:
    """The two slotted halves as they sit when the ball is closed, and the shell's measures."""
    slot, gap, longest = slot_sizes(slot, slot_gap, slot_length)
    args = (diameter, thickness, pitch, turns, clearance)
    r, neck, bore, pitch, turns, depth, clear, s = sizes(*args)
    # the same slots above and below: the joint is centred on the equator, and so is the solid band over it
    below = above = dome_plan(r, band(s, gap), slot, gap, longest)
    check(slot_count([below[0], above[0]], [below[1], above[1]]))
    lower = perforate(body(*args), dome_cutters(below, s["outside"], slot, False))
    upper = perforate(lid(*args), dome_cutters(above, s["outside"], slot, True))
    return lower, upper, s


def ball_silica_gel_container_screw_lid(
    diameter: float = 40.0,
    thickness: float = 2.0,
    slot: float = 2.0,
    slot_gap: float = 1.5,
    slot_length: float = 12.0,
    pitch: float = 2.0,
    turns: float = 1.5,
    clearance: float = 0.1,
) -> cq.Workplane:
    """Two slotted hemispheres that screw together into a ball for silica gel packets.

    diameter is the inside of the ball. slot is the slot width, slot_gap the solid material between slots and
    slot_length the longest a slot may be before it is split in two. Both domes are slotted so air reaches
    the packets; the threaded band where the halves join stays solid and sits on the equator, so the closed
    ball looks the same above and below (the seam itself is a little below the middle). At most 600 slots: a
    large ball needs a wider slot or slot_gap. pitch and turns size the thread (a small ball gets a shorter,
    finer one than asked) and clearance is the gap between the threads. Print both dome up as laid out.
    """
    lower, upper, s = parts(diameter, thickness, slot, slot_gap, slot_length, pitch, turns, clearance)
    # the necked half is turned over to stand on its neck; the other already stands on its rim
    lower = lower.rotate(cq.Vector(0, 0, 0), cq.Vector(1, 0, 0), 180).translate(cq.Vector(0, 0, s["top"]))
    upper = upper.translate(cq.Vector(s["outside"] * 2 * 1.2, 0, -s["seam"]))
    return cq.Workplane(obj=cq.Compound.makeCompound([lower, upper]))
