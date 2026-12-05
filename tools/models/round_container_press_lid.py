import cadquery as cq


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


def round_container_press_lid(
    diameter: float = 30.0,
    height: float = 20.0,
    thickness: float = 2.0,
    ledge: float = 5.0,
    clearance: float = 0.1,
    top_ratio: float = 0.3,
    ridge_top: float = 2.0,
    ridge_bot: float = 3.0,
) -> cq.Workplane:
    """A round box and its lid side by side; the lid presses over the box's rim and a ring bead holds it.

    diameter and height are the inside space of the closed box. ledge is how far the lid overlaps the
    box, top_ratio the lid's share of the height. ridge_bot (the bead on the box) and ridge_top (the
    groove in the lid) are multiples of clearance: raise ridge_bot for a tighter snap. With no
    clearance there is no bead. thickness is at least 1.2 and clearance at most a quarter of it.
    """
    args = (diameter, height, thickness, ledge, clearance, top_ratio)
    r, R, thickness, ledge, clearance, lower, upper = sizes(*args)
    bead, groove = ridges(thickness, clearance, ridge_bot, ridge_top)
    lower_part = body(*args, bead)
    # turned open side up and set down beside the box, ready to print
    upper_part = (
        lid(*args, groove)
        .rotate(cq.Vector(0, 0, 0), cq.Vector(1, 0, 0), 180)
        .translate(cq.Vector(R * 2 * 1.2, 0, lower - ledge + upper))
    )
    return cq.Workplane(obj=cq.Compound.makeCompound([lower_part, upper_part]))
