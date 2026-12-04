"""An art chair: one dished band swept from seat to top rail, tapered at the top.

Built on the project's own kernel (CadQuery / OCCT). The seat and back are a
single swept surface with a concave section, so the piece reads as one sculpted
shell; a lofted block trims the band narrower towards the top rail.

Coordinates: X = depth (negative = front), Y = width, Z = up, millimetres.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import cadquery as cq

OUT = Path("tmp/art_chair.step")

WIDTH = 470.0
THICK = 38.0
DISH = 26.0
TOP_WIDTH = 300.0

PROFILE = [
    (-238.0, 452.0),
    (-196.0, 424.0),
    (-126.0, 408.0),
    (-44.0, 404.0),
    (38.0, 413.0),
    (104.0, 447.0),
    (150.0, 522.0),
    (186.0, 652.0),
    (201.0, 800.0),
    (196.0, 952.0),
    (171.0, 1078.0),
    (120.0, 1162.0),
    (54.0, 1188.0),
]


def band_path() -> cq.Wire:
    points = [cq.Vector(x, 0.0, z) for x, z in PROFILE]
    return cq.Wire.assembleEdges([cq.Edge.makeSpline(points, periodic=False)])


def dished_section() -> cq.Wire:
    half = WIDTH / 2.0
    profile = (
        cq.Workplane("XY")
        .moveTo(-half, 0.0)
        .threePointArc((0.0, -DISH), (half, 0.0))
        .lineTo(half, THICK)
        .threePointArc((0.0, THICK - DISH), (-half, THICK))
        .close()
    )
    return profile.wire().val()


def build_band() -> cq.Workplane:
    path = band_path()
    plane = cq.Plane(origin=path.startPoint(), xDir=cq.Vector(0, 1, 0), normal=path.tangentAt(0.0))
    section = dished_section().moved(cq.Location(plane))
    solid = cq.Solid.sweep(section, [], path, makeSolid=True, isFrenet=True)
    return cq.Workplane(obj=solid)


def taper_block() -> cq.Workplane:
    """A lofted block that leaves the seat untouched and narrows the back."""
    sections = [
        cq.Workplane("XY", origin=(0, 0, 120)).rect(760.0, WIDTH + 40).wire().val(),
        cq.Workplane("XY", origin=(0, 0, 880)).rect(760.0, WIDTH + 40).wire().val(),
        cq.Workplane("XY", origin=(0, 0, 1320)).rect(760.0, TOP_WIDTH).wire().val(),
    ]
    return cq.Workplane(obj=cq.Solid.makeLoft(sections, ruled=True))


def leg(x: float, y: float, top_z: float, splay: float) -> cq.Workplane:
    bottom = cq.Wire.makeCircle(19.0, cq.Vector(x + splay, y + math.copysign(26.0, y), 12.0), cq.Vector(0, 0, 1))
    top = cq.Wire.makeCircle(14.0, cq.Vector(x, y, top_z), cq.Vector(0, 0, 1))
    return cq.Workplane(obj=cq.Solid.makeLoft([bottom, top], ruled=False))


def build_legs() -> cq.Workplane:
    legs = None
    for x, top_z, splay in ((-172.0, 404.0, -30.0), (152.0, 452.0, 26.0)):
        for y in (-158.0, 158.0):
            piece = leg(x, y, top_z + 26.0, splay)
            legs = piece if legs is None else legs.union(piece)
    return legs


def build_stretcher() -> cq.Workplane:
    """One turned cross-rail instead of two rectangular rails."""
    return cq.Workplane("YZ").circle(13.0).extrude(340).translate((-10.0, -170.0, 210.0))


def build_handle_slot() -> cq.Workplane:
    """A single slot near the top rail: the piece's one graphic gesture."""
    return (
        cq.Workplane("YZ")
        .workplane(offset=196.0)
        .slot2D(150.0, 34.0)
        .extrude(260.0)
        .translate((0, 0, 1042))
    )


def main() -> int:
    band = build_band()
    try:
        band = band.intersect(taper_block())
    except Exception as error:  # pragma: no cover - kernel tolerance
        print(f"  skipped taper: {error}")
    try:
        band = band.edges().fillet(9.0)
    except Exception as error:  # pragma: no cover - kernel tolerance
        print(f"  skipped band fillet: {error}")

    chair = band.union(build_legs()).union(build_stretcher()).clean()
    try:
        chair = chair.cut(build_handle_slot()).clean()
    except Exception as error:  # pragma: no cover - kernel tolerance
        print(f"  skipped handle slot: {error}")

    cq.exporters.export(chair, str(OUT))
    box = chair.val().BoundingBox()
    print(f"written {OUT} ({OUT.stat().st_size} bytes)")
    print(f"solids={len(chair.solids().vals())} valid={chair.val().isValid()} volume={chair.val().Volume():.0f} mm^3")
    print(f"bbox {box.xlen:.1f} x {box.ylen:.1f} x {box.zlen:.1f} mm")
    return 0


if __name__ == "__main__":
    sys.exit(main())
