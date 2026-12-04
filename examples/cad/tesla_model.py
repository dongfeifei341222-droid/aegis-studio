"""A Tesla-style sedan built directly on the project's kernel (CadQuery / OCCT).

The operation graph can loft between polygonal sections only, so the body here is
lofted through *periodic splines* — same OCCT kernel, more control than the graph
exposes. Everything is real B-Rep; the STEP is what Aegis would export.

Coordinates: X = length (+X forward), Y = width, Z = up, millimetres.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import cadquery as cq

OUT = Path("tmp/tesla_model.step")

LENGTH = 4694.0
WIDTH = 1849.0
HEIGHT = 1443.0
WHEELBASE = 2875.0
TRACK = 1580.0
TYRE_R = 337.0
TYRE_W = 235.0
ARCH_R = 402.0
FLOOR = 150.0

FRONT_AXLE = WHEELBASE / 2.0
REAR_AXLE = -WHEELBASE / 2.0
HALF_L = LENGTH / 2.0
HALF_W = WIDTH / 2.0


def lerp(table: list[tuple[float, float]], u: float) -> float:
    if u <= table[0][0]:
        return table[0][1]
    if u >= table[-1][0]:
        return table[-1][1]
    for (u0, v0), (u1, v1) in zip(table, table[1:]):
        if u0 <= u <= u1:
            return v0 + (v1 - v0) * (u - u0) / (u1 - u0)
    return table[-1][1]


# u = x / HALF_L, -1 = tail, +1 = nose
WIDTH_RATIO = [
    (-1.06, 0.100), (-1.00, 0.300), (-0.92, 0.425), (-0.80, 0.462), (-0.60, 0.482),
    (-0.35, 0.497), (0.00, 0.500), (0.35, 0.497), (0.55, 0.492), (0.72, 0.480),
    (0.85, 0.455), (0.94, 0.398), (1.00, 0.300), (1.06, 0.100),
]
# Top of the car: rear deck -> roof -> windscreen -> bonnet -> nose.
TOP_RATIO = [
    (-1.06, 0.400), (-1.00, 0.520), (-0.96, 0.600), (-0.90, 0.700), (-0.82, 0.760),
    (-0.70, 0.860), (-0.55, 0.955), (-0.40, 0.990), (-0.20, 1.000), (0.00, 1.000),
    (0.16, 0.985), (0.30, 0.930), (0.40, 0.855), (0.50, 0.760), (0.62, 0.680),
    (0.76, 0.640), (0.88, 0.600), (0.955, 0.545), (1.00, 0.500), (1.06, 0.400),
]
# Beltline: the crease the glass sits on, as a fraction of the section height.
BELT_RATIO = [
    (-1.00, 0.560), (-0.88, 0.600), (-0.65, 0.605), (-0.40, 0.600), (0.00, 0.590),
    (0.25, 0.580), (0.46, 0.560), (0.62, 0.520), (0.80, 0.500), (1.00, 0.500),
]


def section_wire(u: float) -> cq.Wire:
    """A car cross-section at ``x = u * HALF_L``.

    Built from three tangent arcs per side rather than a spline: an arc-based
    section keeps the loft surface G1 and, unlike a periodic spline through
    sharp profile points, stays robust under the booleans that follow.
    """
    x = u * HALF_L
    half_width = lerp(WIDTH_RATIO, u) * WIDTH
    top = lerp(TOP_RATIO, u) * HEIGHT
    belt = FLOOR + (top - FLOOR) * lerp(BELT_RATIO, u)
    lower = max(belt - FLOOR, 1.0)
    upper = max(top - belt, 1.0)
    w = max(half_width, 1.0)

    plane = cq.Workplane("YZ", origin=(x, 0, 0))
    half = (
        plane.moveTo(0.0, FLOOR + 0.03 * lower)
        .lineTo(0.52 * w, FLOOR)
        .threePointArc((0.93 * w, FLOOR + 0.12 * lower), (w, belt))
        .threePointArc((0.995 * w, belt + 0.42 * upper), (0.90 * w, belt + 0.78 * upper))
        .threePointArc((0.80 * w, top - 0.06 * upper), (0.44 * w, top - 0.012 * upper))
        .threePointArc((0.24 * w, top), (0.0, top))
    )
    outline = half.mirrorY()
    return outline.wire().val()


def build_body() -> cq.Workplane:
    # Stations run slightly past the bumper (|u| <= 1.06) and the nose/tail are
    # then trimmed square, so the ends curve in instead of ending on a flat cap.
    stations = [round(-1.06 * math.cos(math.pi * i / 30.0), 5) for i in range(31)]
    wires = [section_wire(u) for u in stations]
    solid = cq.Solid.makeLoft(wires, ruled=False)
    return cq.Workplane(obj=solid)


def disc(radius: float, thickness: float, y_top: float) -> cq.Workplane:
    return cq.Workplane("XZ").circle(radius).extrude(thickness).translate((0, y_top, 0))


def build_wheel(sign: int) -> cq.Workplane:
    y_face = TYRE_W / 2.0
    tyre = disc(TYRE_R, TYRE_W, y_face)
    tyre = tyre.faces(">Y").edges().fillet(42).faces("<Y").edges().fillet(42)
    tyre = tyre.cut(disc(TYRE_R - 60, 48, y_face + 1))

    rim = disc(TYRE_R - 62, 42, y_face - 3)
    for angle in range(0, 360, 72):
        slot = cq.Workplane("XZ").slot2D(148, 56).extrude(60).translate((0, y_face - 42, 0))
        slot = slot.rotate((0, 0, 0), (0, 1, 0), angle)
        slot = slot.translate((math.cos(math.radians(angle)) * 116, 0, math.sin(math.radians(angle)) * 116))
        rim = rim.cut(slot)

    hub = disc(54, 14, y_face - 2)
    brake = disc(176, 20, 36)

    wheel = tyre.union(rim).union(hub).union(brake)
    if sign < 0:
        wheel = wheel.mirror("XZ")
    return wheel


def arch_cut(x: float) -> cq.Workplane:
    """A wheel arch: a Y-axis cylinder centred on the axle, through both sides."""
    return cq.Workplane("XZ").center(x, TYRE_R).circle(ARCH_R).extrude(WIDTH + 200, both=True)


def arch_lip(x: float, sign: int) -> cq.Workplane:
    """A shallow, wider recess just outside the arch so the fender reads as a lip."""
    cylinder = cq.Solid.makeCylinder(
        ARCH_R + 17,
        70,
        cq.Vector(x, sign * (HALF_W - 45), TYRE_R),
        cq.Vector(0, sign, 0),
    )
    return cq.Workplane(obj=cylinder)


def rounded_box(width: float, depth: float, height: float, radius: float) -> cq.Workplane:
    box = cq.Workplane("XY").box(width, depth, height)
    try:
        box = box.edges().fillet(radius)
    except Exception:
        pass
    return box


def beltline_groove(sign: int) -> cq.Workplane:
    """A thin crease tube sitting on the beltline so cutting it leaves a shut line."""
    stations = [round(-0.90 + 1.80 * i / 36.0, 5) for i in range(37)]
    sections = []
    for u in stations:
        x = u * HALF_L
        w = lerp(WIDTH_RATIO, u) * WIDTH
        top = lerp(TOP_RATIO, u) * HEIGHT
        belt = FLOOR + (top - FLOOR) * lerp(BELT_RATIO, u)
        wire = (
            cq.Workplane("YZ", origin=(x, 0, 0))
            .center(sign * w, belt)
            .rect(7.0, 3.0)
            .wire()
            .val()
        )
        sections.append(wire)
    return cq.Workplane(obj=cq.Solid.makeLoft(sections, ruled=False))


def _volume(shape: cq.Workplane) -> float:
    try:
        return float(shape.val().Volume())
    except Exception:
        return 0.0


def build_details(body: cq.Workplane) -> cq.Workplane:
    """Panel gaps, lamps, mirrors, spoiler — the things that read as a real car.

    Every boolean is guarded: OCCT occasionally returns an empty or exploded
    result for a cut that grazes a spline surface, and a silently missing body
    is worse than a missing lamp.
    """
    result = body
    reference = _volume(body)

    def apply(label: str, candidate: cq.Workplane | None) -> None:
        nonlocal result
        if candidate is None:
            return
        volume = _volume(candidate)
        if volume < reference * 0.6 or len(candidate.solids().vals()) > len(result.solids().vals()) + 8:
            print(f"  skipped {label}: volume {volume:.0f} vs {reference:.0f}")
            return
        result = candidate

    # --- headlights: shallow pockets that read as slim lamps -----------------
    for sign in (-1, 1):
        lens = (
            rounded_box(190, 250, 46, 18)
            .translate((HALF_L - 336, sign * 636, 906))
            .rotate((HALF_L - 336, sign * 636, 906), (HALF_L - 336, sign * 636, 906 + 1), -sign * 14)
        )
        apply("headlight pocket", result.cut(cq.Workplane(obj=lens.val().scale(1.0))))

    # --- tail light bar ------------------------------------------------------
    bar = rounded_box(60, 1560, 64, 26).translate((-HALF_L + 40, 0, 962))
    apply("tail bar pocket", result.cut(cq.Workplane(obj=bar.val().scale(0.98))))

    # --- lower front intake and diffuser ------------------------------------
    apply("front intake", result.cut(rounded_box(120, 900, 120, 40).translate((HALF_L - 92, 0, 470))))
    apply("rear diffuser", result.cut(rounded_box(180, 1200, 90, 30).translate((-HALF_L + 96, 0, 405))))
    apply("drl line", result.cut(cq.Workplane("XY").box(24, 1180, 14).translate((HALF_L - 74, 0, 792))))
    apply("grille slot", result.cut(cq.Workplane("XY").box(18, 760, 26).translate((HALF_L - 40, 0, 640))))

    # --- side mirrors --------------------------------------------------------
    for sign in (-1, 1):
        stalk = cq.Workplane("XY").box(40, 96, 26).translate((FRONT_AXLE - 690, sign * 900, 1010))
        housing = rounded_box(148, 86, 70, 30).translate((FRONT_AXLE - 668, sign * 984, 1022))
        apply("mirror", result.union(stalk).union(housing))

    # --- door shut lines -----------------------------------------------------
    for sign in (-1, 1):
        apply("beltline crease", result.cut(beltline_groove(sign)))
        for x in (FRONT_AXLE - 700, -180, REAR_AXLE + 560):
            pillar = cq.Workplane("XY").box(4.0, 320, 470).translate((x, sign * 815, 1155))
            apply("pillar line", result.cut(pillar))
        for x in (FRONT_AXLE - 720, -120, REAR_AXLE + 640):
            line = cq.Workplane("XY").box(3.2, 120, 640).translate((x, sign * 905, 700))
            apply("door line", result.cut(line))

    # --- rear deck lip (a crease, not a bolt-on wing) ------------------------
    apply("deck lip", result.cut(cq.Workplane("XY").box(3.0, 1300, 26).translate((-HALF_L + 300, 0, 930))))

    return result


def main() -> int:
    body = build_body()
    body = body.intersect(cq.Workplane("XY").box(LENGTH, WIDTH + 260, HEIGHT + 300).translate((0, 0, (HEIGHT + 300) / 2 + FLOOR - 70)))

    for axle in (FRONT_AXLE, REAR_AXLE):
        body = body.cut(arch_cut(axle))

    # Round the trimmed nose and tail so they stop looking like cut-off slabs.
    for selector, radius in ((">X", 120.0), ("<X", 96.0)):
        try:
            body = body.faces(selector).edges().fillet(radius)
        except Exception as error:
            print(f"  skipped {selector} fillet: {error}")

    body = body.clean()
    body = build_details(body)

    wheels = None
    for axle in (FRONT_AXLE, REAR_AXLE):
        for sign in (-1, 1):
            wheel = build_wheel(sign).translate((axle, sign * TRACK / 2, TYRE_R))
            wheels = wheel if wheels is None else wheels.union(wheel)

    model = body.union(wheels).clean()

    cq.exporters.export(model, str(OUT))
    print(f"written {OUT} ({OUT.stat().st_size} bytes)")
    print(f"solids={len(model.solids().vals())} valid={model.val().isValid()} volume={model.val().Volume():.0f}")
    box = model.val().BoundingBox()
    print(f"bbox {box.xlen:.1f} x {box.ylen:.1f} x {box.zlen:.1f} mm")
    return 0


if __name__ == "__main__":
    sys.exit(main())
