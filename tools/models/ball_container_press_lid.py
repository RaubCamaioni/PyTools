import cadquery as cq
import numpy as np


def ring(radius: float, z: float, radial: float, axial: float) -> cq.Workplane:
    """A ring centred on a cylinder of this radius, half of it standing proud: a flat crest between two slopes.

    Straight sides, not a rounded section: cones cost the site's preview drawing far less than a curved ring.
    """
    section = [(-1, -1 / 3), (0, -1), (1, -1 / 3), (1, 1 / 3), (0, 1), (-1, 1 / 3)]
    outline = [(radius + radial * x, z + axial * y) for x, y in section]
    return cq.Workplane("XZ").polyline(outline).close().revolve(360, (0, 0, 0), (0, 1, 0))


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


def sizes(diameter, thickness, ledge, clearance):
    """Inside radius, neck radius, bore radius, ledge, clearance, half the wall and the shell's measures."""
    r = max(5.0, diameter / 2)
    half = max(0.8, thickness / 2)  # the neck's wall, and the skirt's
    gap = min(max(0.0, clearance), half / 2)
    neck = r + half
    bore = neck + gap
    ledge = max(1.0, ledge)
    while True:  # shorten the neck until it fits inside the ball
        s = shell(r, neck, bore, half, ledge, gap)
        if s is not None:
            return r, neck, bore, ledge, gap, half, s
        if ledge <= 1.0:
            raise ValueError("the ball is too small for this wall: use a larger diameter or a smaller thickness")
        ledge = max(1.0, ledge * 0.9)


def ridges(half: float, gap: float, ridge_bot: float, ridge_top: float) -> tuple[float, float]:
    """How far the bead stands out of the neck and how deep the groove goes into the rim that covers it.

    The groove leaves 0.4 mm of wall behind it, and the bead is no bigger than the gap plus the groove,
    so the closed halves sit free. Whatever the bead has over the gap is the snap.
    """
    groove = min(max(0.0, gap * ridge_top), max(0.0, half - 0.4))
    bead = min(max(0.0, gap * ridge_bot), gap + groove)
    return bead, groove


def body(diameter, thickness, ledge, clearance, ridge) -> cq.Solid:
    """The lower half, with a bead around its neck, as it sits when the ball is closed."""
    r, neck, bore, ledge, gap, half, s = sizes(diameter, thickness, ledge, clearance)
    part = cq.Workplane(obj=lower_half(r, neck, s))
    if ridge > 0:
        part = part.union(ring(neck, s["shoulder"] + ledge / 2, ridge, ledge / 8))
    return part.val()


def lid(diameter, thickness, ledge, clearance, ridge) -> cq.Solid:
    """The upper half, with a groove inside its rim, as it sits when the ball is pressed shut."""
    r, neck, bore, ledge, gap, half, s = sizes(diameter, thickness, ledge, clearance)
    part = cq.Workplane(obj=upper_half(r, bore, gap, s))
    if ridge > 0:
        part = part.cut(ring(bore, s["shoulder"] + ledge / 2, ridge, ledge / 8))
    return part.val()


def ball_container_press_lid(
    diameter: float = 40.0,
    thickness: float = 2.0,
    ledge: float = 4.0,
    clearance: float = 0.1,
    ridge_top: float = 2.0,
    ridge_bot: float = 3.0,
) -> cq.Workplane:
    """Two hemispheres side by side that press together into a hollow ball; a ring bead holds them.

    diameter is the inside of the ball. One half carries a neck set in from the edge; the other presses
    over it, so the closed ball is smooth outside. ledge is how far the neck goes in (a small ball gets a
    shorter one than asked). ridge_bot (the bead on the neck) and ridge_top (the groove that takes it) are
    multiples of clearance: raise ridge_bot for a tighter snap; with no clearance there is no bead. Print
    both dome up as laid out; the inside of each dome is a steep overhang near its top, which small balls
    bridge but large ones need supports for.
    """
    args = (diameter, thickness, ledge, clearance)
    r, neck, bore, ledge, gap, half, s = sizes(*args)
    bead, groove = ridges(half, gap, ridge_bot, ridge_top)
    # the necked half is turned over to stand on its neck; the other already stands on its rim
    lower = body(*args, bead).rotate(cq.Vector(0, 0, 0), cq.Vector(1, 0, 0), 180).translate(cq.Vector(0, 0, s["top"]))
    upper = lid(*args, groove).translate(cq.Vector(s["outside"] * 2 * 1.2, 0, -s["seam"]))
    return cq.Workplane(obj=cq.Compound.makeCompound([lower, upper]))
