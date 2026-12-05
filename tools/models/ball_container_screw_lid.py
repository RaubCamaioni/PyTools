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
        s = shell(r, neck, bore, half, pitch * (turns + 1), gap)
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


def ball_container_screw_lid(
    diameter: float = 40.0,
    thickness: float = 2.0,
    pitch: float = 2.0,
    turns: float = 1.5,
    clearance: float = 0.1,
) -> cq.Workplane:
    """Two hemispheres side by side that screw together into a hollow ball.

    diameter is the inside of the ball. One half carries a threaded neck set in from the edge; the other
    screws over it, so the closed ball is smooth outside. The wall is thicker than thickness to make room
    for that: half of it for the neck, the thread, the gap and half of it for the rim that covers the neck.
    pitch is the distance the halves close in one turn and turns how many turns of thread there are; a small
    ball gets a shorter, finer thread than asked. clearance is the gap between the threads: raise it if they
    bind. Print both dome up as laid out; the inside of each dome is a steep overhang near its top, which
    small balls bridge but large ones need supports for.
    """
    args = (diameter, thickness, pitch, turns, clearance)
    s = sizes(*args)[-1]
    # the necked half is turned over to stand on its neck; the other already stands on its rim
    lower = body(*args).rotate(cq.Vector(0, 0, 0), cq.Vector(1, 0, 0), 180).translate(cq.Vector(0, 0, s["top"]))
    upper = lid(*args).translate(cq.Vector(s["outside"] * 2 * 1.2, 0, -s["seam"]))
    return cq.Workplane(obj=cq.Compound.makeCompound([lower, upper]))
