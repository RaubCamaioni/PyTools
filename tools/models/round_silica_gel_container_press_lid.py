import cadquery as cq
import numpy as np


def revolve(points: list) -> cq.Workplane:
    """Spin a closed (radius, z) outline around the Z axis."""
    outline = [p for i, p in enumerate(points) if i == 0 or p != points[i - 1]]
    return cq.Workplane("XZ").polyline(outline).close().revolve(360, (0, 0, 0), (0, 1, 0))


def ring(radius: float, z: float, radial: float, axial: float) -> cq.Workplane:
    """A ring of elliptical section centred on a cylinder of this radius: half of it stands proud."""
    return cq.Workplane("XZ").moveTo(radius, z).ellipse(radial, axial).revolve(360, (0, 0, 0), (0, 1, 0))


def sizes(diameter, height, thickness, ledge, clearance, top_ratio):
    """Inside radius, outside radius, ledge, clearance and the heights of the body and the lid."""
    thickness = max(1.2, thickness)  # the wall is halved where the lid overlaps the box
    r = max(1.0, diameter / 2)
    height = max(1.0, height)
    ledge = min(max(1.0, ledge), height)  # so the body and the lid can both carry the whole ledge
    clearance = min(max(0.0, clearance), thickness / 4)
    total = height + thickness * 2 + ledge
    least = thickness + ledge
    upper = min(max(total * top_ratio, least), total - least)
    return r, r + thickness, thickness, ledge, clearance, total - upper, upper


def ridges(thickness: float, clearance: float, ridge_bot: float, ridge_top: float) -> tuple[float, float]:
    """How far the bead stands out of the box and how deep the groove goes into the lid.

    The groove leaves 0.4 mm of lid wall behind it, and the bead is no bigger than the gap plus the
    groove, so the closed lid sits free. Whatever the bead has over the gap is the snap.
    """
    groove = min(max(0.0, clearance * ridge_top), max(0.0, (thickness - clearance) / 2 - 0.4))
    bead = min(max(0.0, clearance * ridge_bot), clearance + groove)
    return bead, groove


def body(diameter, height, thickness, ledge, clearance, top_ratio, ridge) -> cq.Solid:
    """The cup, standing on z = 0. The top ledge of its wall is cut back outside and carries the bead."""
    r, R, thickness, ledge, clearance, lower, _ = sizes(diameter, height, thickness, ledge, clearance, top_ratio)
    neck = r + (thickness - clearance) / 2
    shoulder = lower - ledge
    cup = revolve(
        [(0, 0), (R, 0), (R, shoulder), (neck, shoulder), (neck, lower), (r, lower), (r, thickness), (0, thickness)]
    )
    if ridge > 0:
        cup = cup.union(ring(neck, lower - ledge / 2, ridge, ledge / 8))
    return cup.val()


def lid(diameter, height, thickness, ledge, clearance, top_ratio, ridge) -> cq.Solid:
    """The lid where it sits when closed: open side down, its rim on the body's shoulder."""
    r, R, thickness, ledge, clearance, lower, upper = sizes(diameter, height, thickness, ledge, clearance, top_ratio)
    skirt = r + (thickness + clearance) / 2
    rim = lower - ledge
    top = rim + upper
    cap = revolve(
        [
            (0, top),
            (R, top),
            (R, rim),
            (skirt, rim),
            (skirt, lower),
            (r, lower),
            (r, top - thickness),
            (0, top - thickness),
        ]
    )
    if ridge > 0:
        cap = cap.cut(ring(skirt, lower - ledge / 2, ridge, ledge / 8))
    return cap.val()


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


def round_silica_gel_container_press_lid(
    diameter: float = 40.0,
    height: float = 30.0,
    thickness: float = 2.0,
    slot: float = 2.0,
    slot_gap: float = 2.0,
    slot_length: float = 12.0,
    ledge: float = 5.0,
    clearance: float = 0.1,
    top_ratio: float = 0.3,
    ridge_top: float = 2.0,
    ridge_bot: float = 3.0,
) -> cq.Workplane:
    """A round press-lid box for silica gel packets: the wall, floor and lid are slotted so air reaches the packets.

    diameter and height are the inside space for the packets. slot is the slot width, slot_gap the
    solid material between slots and slot_length the longest a slot may be before it is split in two.
    The band where the lid presses on stays solid. A model may have 600 slots at most: a large box
    needs a wider slot or slot_gap. Drop the closed box into a larger container to keep it dry.
    """
    slot, gap, longest = slot_sizes(slot, slot_gap, slot_length)
    args = (diameter, height, thickness, ledge, clearance, top_ratio)
    r, R, thickness, ledge, clearance, lower, upper = sizes(*args)
    top = lower - ledge + upper
    bead, groove = ridges(thickness, clearance, ridge_bot, ridge_top)

    disc = disc_plan(r - gap, slot, gap, longest)
    body_wall = wall_plan(r, thickness + gap / 2, lower - ledge - gap, slot, gap, longest)
    lid_wall = wall_plan(r, lower + gap, top - thickness - gap / 2, slot, gap, longest)
    check(slot_count([body_wall, lid_wall], [disc, disc]))

    lower_part = perforate(
        body(*args, bead),
        wall_cutters(body_wall, r, thickness, slot) + disc_cutters(disc, 0, thickness, slot),
    )
    upper_part = perforate(
        lid(*args, groove),
        wall_cutters(lid_wall, r, thickness, slot) + disc_cutters(disc, top - thickness, thickness, slot),
    )
    # turned open side up and set down beside the box, ready to print
    upper_part = upper_part.rotate(cq.Vector(0, 0, 0), cq.Vector(1, 0, 0), 180).translate(
        cq.Vector(R * 2 * 1.2, 0, top)
    )
    return cq.Workplane(obj=cq.Compound.makeCompound([lower_part, upper_part]))
