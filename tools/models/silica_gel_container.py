from cadquery.occ_impl import shapes as occ_shapes
import cadquery as cq
import numpy as np


def loft_faces(f1: occ_shapes.Face, f2: occ_shapes.Face) -> occ_shapes.Solid:
    solid = cq.Solid.makeLoft([f1.outerWire(), f2.outerWire()])

    for inner1, inner2 in zip(f1.innerWires(), f2.innerWires()):
        solid_inner = cq.Solid.makeLoft([inner1, inner2])
        solid = solid.cut(solid_inner)

    return solid


def container(
    width,
    depth,
    height,
    thickness,
    ledge,
    exterior_ledge,
    fillet,
    angle,
    clearance,
    ridge,
):
    radians = np.deg2rad(angle)
    throw = depth * np.arctan(radians)
    height = height + throw / 2

    # create base box
    outer = cq.Workplane("XY").rect(width, depth).extrude(height)
    inner = (
        cq.Workplane("XY")
        .rect(width - thickness * 2, depth - thickness * 2)
        .extrude(height)
        .translate([0, 0, thickness])
    )
    box = outer.cut(inner)

    # cut angle
    if radians > 0:
        side_cut = (
            outer.faces(">X")
            .workplane()
            .moveTo(depth / 2, height)
            .lineTo(-depth / 2, height - throw)
            .lineTo(-depth / 2, height)
            .close()
            .extrude(-width, combine=False)
        )
        box = box.cut(side_cut)

    # cut ledge
    ledge_face = box.faces(">Z").val()
    outer_wire = ledge_face.outerWire()
    inner_wire = ledge_face.innerWires()[0]

    if exterior_ledge:
        tolerance_thickness = thickness - clearance
        offset_wire = inner_wire.offset2D(tolerance_thickness / 2)[0]
        cut_face = occ_shapes.Face.makeFromWires(outer_wire, [offset_wire])
    else:
        tolerance_thickness = thickness + clearance
        offset_wire = inner_wire.offset2D(tolerance_thickness / 2)[0]
        cut_face = occ_shapes.Face.makeFromWires(offset_wire, [inner_wire])
    cut_solid = loft_faces(cut_face, cut_face.translate([0, 0, -ledge]))

    # fillet vertical edges
    box = box.cut(cq.Workplane(obj=cut_solid)).edges("|Z").fillet(fillet)

    # fillet mating edges
    normal = cq.Vector(0, -np.sin(radians), np.cos(radians))
    box = (
        box.cut(cq.Workplane(obj=cut_solid))
        .faces(cq.selectors.ParallelDirSelector(normal, tolerance=0.1))
        .faces(cq.selectors.AreaNthSelector(0))
        .edges(cq.selectors.LengthNthSelector(0))
        .fillet(thickness / 4)
    )

    # extrude retention ridge
    edge: cq.Edge
    for edge in offset_wire.edges():
        if not edge.geomType() == "LINE":
            continue
        tangent: cq.Vector = edge.Center() - offset_wire.Center()
        tangent.z = 0
        x_dir = edge.positionAt(0.45) - edge.positionAt(0.55)

        upward_direction = cq.Vector(0, 0, 1)
        cross_product = tangent.cross(upward_direction)
        if not cross_product.dot(x_dir) < 0:
            x_dir = -x_dir

        plane = cq.Plane(
            origin=edge.Center(),
            xDir=x_dir,
            normal=tangent,
        )

        plane2 = plane.rotated(cq.Vector(0, 1, 0) * -90)

        a = ridge
        b = ledge / 8

        arc = (
            cq.Workplane(plane2)
            .moveTo(-thickness / 4, -b)
            .lineTo(0, -b)
            .ellipseArc(a, b, -90, 90, startAtCurrent=True)
            .lineTo(-thickness / 4, b)
            .close()
        )

        arc = arc.extrude(edge.Length() / 2 - 2, both=True)
        arc = arc.translate(-cq.Vector(0, 0, 1) * ledge / 2.0)

        if exterior_ledge:
            box = box.union(arc)
        else:
            box = box.cut(arc)

    return box.val()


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


def slots(plane: str, points: list, length: float, slot: float, depth: float) -> cq.Workplane:
    """Slots standing along the plane's second axis at each point, cut depth deep both ways."""
    cutter = cq.Workplane(plane).pushPoints(points)
    # a slot too short to have straight sides is a round hole
    cutter = cutter.slot2D(length, slot, 90) if length > slot + 0.01 else cutter.circle(slot / 2)
    return cutter.extrude(depth, both=True)


def perforate(part, width, depth, top, thickness, fillet, slot, gap, longest):
    """Cut rows of slots through the four walls and the floor of one half (box or lid).

    Wall slots stand upright between the floor and top; the mating band above top is left solid, so the
    lid still seals on the ledge and snaps over the ridge. Floor slots run front to back.
    """
    pitch = slot + gap
    corner = thickness + fillet  # keeps the slots off the rounded corners
    xs = grid(width - 2 * corner - slot, pitch)
    ys = grid(depth - 2 * corner - slot, pitch)
    floor_ys, floor_length = segments(-depth / 2 + corner, depth / 2 - corner, longest, gap)
    zs, wall_length = segments(thickness + gap / 2, top, longest, gap)
    if floor_length < slot:
        floor_ys = []
    if wall_length < slot:
        zs = []

    if len(xs) * len(floor_ys) + 2 * (len(xs) + len(ys)) * len(zs) > MAX_SLOTS:
        raise ValueError(f"more than {MAX_SLOTS} slots: use a wider slot or slot_gap, or a smaller container")

    body = cq.Workplane(obj=part)
    if xs and floor_ys:  # the floor (the top face, for the lid)
        body = body.cut(slots("XY", [(x, y) for x in xs for y in floor_ys], floor_length, slot, thickness * 3))
    if xs and zs:  # front and back walls, one cut through both
        body = body.cut(slots("XZ", [(x, z) for x in xs for z in zs], wall_length, slot, depth))
    if ys and zs:  # left and right walls
        body = body.cut(slots("YZ", [(y, z) for y in ys for z in zs], wall_length, slot, width))
    return body.val()


MAX_SLOTS = 600  # each slot costs sandbox time; past this a run would not finish


def silica_gel_container(
    width: float = 30.0,
    depth: float = 80.0,
    height: float = 20.0,
    thickness: float = 2.0,
    slot: float = 2.0,
    slot_gap: float = 2.0,
    slot_length: float = 12.0,
    ledge: float = 5.0,
    fillet: float = 2.0,
    angle: float = 0.0,
    clearance: float = 0.1,
    top_ratio: float = 0.3,
    ridge_top: float = 2.0,
    ridge_bot: float = 3.0,
) -> cq.Workplane:
    """A snap-lid box for silica gel packets: every wall is cut with slots so air reaches the packets.

    width, depth and height are the inside space for the packets. slot is the slot width, slot_gap the
    solid material between slots and slot_length the longest a slot may be before it is split in two.
    Drop the closed box into a larger container to keep it dry.
    """
    slot = max(0.5, slot)
    slot_gap = max(0.4, slot_gap)
    slot_length = max(slot * 2 + slot_gap, slot_length)  # so a split slot is never shorter than it is wide
    width = width + thickness * 2
    depth = depth + thickness * 2
    height = height + thickness * 2 + ledge
    lower_height = height * (1 - top_ratio)
    upper_height = height * top_ratio
    ridge_top = clearance * ridge_top
    ridge_bot = clearance * ridge_bot
    # the lowest point of each half's slanted rim, less the mating band: wall slots stay below this
    throw = depth * np.arctan(np.deg2rad(angle))
    band = throw / 2 + ledge + slot_gap

    lower = container(width, depth, lower_height, thickness, ledge, True, fillet, angle, clearance, ridge_bot)
    lower = perforate(lower, width, depth, lower_height - band, thickness, fillet, slot, slot_gap, slot_length)

    higher = container(width, depth, upper_height, thickness, ledge, False, fillet, angle, clearance, ridge_top)
    higher = perforate(higher, width, depth, upper_height - band, thickness, fillet, slot, slot_gap, slot_length)
    higher = higher.translate([width * 1.2, 0, 0])

    return cq.Workplane(obj=cq.Compound.makeCompound([lower, higher]))
