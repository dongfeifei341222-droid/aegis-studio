"""Check the requested L part by reading its STEP geometry, not its AI plan.

Run after downloading the real generated artifact::

    .venv\\Scripts\\python.exe scripts/verify_reference_l_part.py

The default input is reports/deepseek-l-part.step.  This measures geometry
against a fixed, known request.  STEP import still uses CadQuery/OCCT, the same
kernel family as the producer; it does not certify another CAD application's
import or an arbitrary photograph's interpretation.

Use --width 120 --thickness 10 for the checked source-parameter variant.
The other fixture dimensions remain fixed; this is not a general CAD checker.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys

import cadquery as cq


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STEP = ROOT / "reports" / "deepseek-l-part.step"
DEFAULT_REPORT = ROOT / "reports" / "deepseek-l-geometry.json"
DIMENSION_TOLERANCE_MM = 0.03
POINT_TOLERANCE_MM = 1e-6


def close(actual: float, expected: float, tolerance: float = DIMENSION_TOLERANCE_MM) -> bool:
    return abs(actual - expected) <= tolerance


def verify(step_path: Path, width: float = 100, thickness: float = 8) -> dict:
    if not math.isfinite(width) or not 80 <= width <= 2000 or not math.isfinite(thickness) or not 2 <= thickness <= 100:
        raise ValueError("Fixture width must be 80..2000 mm and thickness 2..100 mm")
    boss_x, top = width - 20, thickness + 12
    report = {
        "artifact": str(step_path.resolve()),
        "checkedAtUtc": datetime.now(timezone.utc).isoformat(),
        "scope": "Measured STEP geometry against the fixed image-plus-description L-part request",
        "limitation": "STEP read-back uses the same OCCT kernel family; independent CAD interoperability remains unverified.",
        "units": "mm",
        "request": {
            "width": width, "height": 100, "verticalArmWidth": 40,
            "horizontalArmHeight": 40, "plateThickness": thickness,
            "plateHole": {"diameter": 18, "centerFromLowerLeft": [20, 80]},
            "boss": {"diameter": 24, "heightAbovePlate": 12, "centerFromLowerLeft": [boss_x, 20]},
            "bossHole": {"diameter": 8, "throughHeight": top},
            "outerVerticalEdgeChamfer": 1,
            "alignment": "L arms point upward and rightward in XY; translation is allowed, rotation is not",
        },
        "tolerances": {"dimensionsMm": DIMENSION_TOLERANCE_MM, "pointClassifierMm": POINT_TOLERANCE_MM},
        "checks": [],
    }

    def record(name: str, passed: bool, **evidence):
        report["checks"].append({"id": name, "passed": bool(passed), **evidence})

    try:
        payload = step_path.read_bytes()
        report["sha256"] = hashlib.sha256(payload).hexdigest()
        report["fileBytes"] = len(payload)
        imported = cq.importers.importStep(str(step_path)).val()
        solids = imported.Solids()
        valid = imported.isValid()
        record("valid-single-solid", valid and len(solids) == 1,
               valid=valid, solidCount=len(solids))
        if not valid or len(solids) != 1:
            raise ValueError("The STEP must contain exactly one valid solid before point probing.")
        solid = solids[0]
        box = solid.BoundingBox()
        origin = [box.xmin, box.ymin, box.zmin]
        extents = [box.xlen, box.ylen, box.zlen]
        report["measured"] = {"boundingBoxMinimum": origin, "boundingBoxSize": extents,
                              "volumeMm3": solid.Volume(), "faceCount": len(solid.Faces())}
        record("overall-envelope", all(close(a, e) for a, e in zip(extents, [width, 100, top])),
               expected=[width, 100, top], actual=extents)

        def probes(name: str, samples):
            failures = []
            count = 0
            for point, expected in samples:
                translated = tuple(point[i] + origin[i] for i in range(3))
                actual = solid.isInside(translated, POINT_TOLERANCE_MM)
                count += 1
                if actual != expected:
                    failures.append({"pointFromBoundingBoxMinimum": list(point),
                                     "expectedMaterial": expected, "actualMaterial": actual})
            record(name, not failures, sampleCount=count, failures=failures)

        # A grid validates both arms and the missing upper-right quadrant.
        # Its spacing avoids holes' walls and the one-millimetre corner bevels.
        grid = []
        for x in range(5, math.ceil(width), 10):
            for y in range(5, 100, 10):
                in_l = x < 40 or y < 40
                in_big_hole = (x - 20) ** 2 + (y - 80) ** 2 < 9 ** 2
                in_small_hole = (x - boss_x) ** 2 + (y - 20) ** 2 < 4 ** 2
                grid.append(((x, y, thickness / 2), in_l and not in_big_hole and not in_small_hole))
        probes("plate-cross-section-grid", grid)

        arm_edges = []
        for distance in (50, 60, 70, 80, 90):
            arm_edges.extend([((39.8, distance, thickness / 2), True), ((40.2, distance, thickness / 2), False)])
        for distance in range(50, math.ceil(width - 1), 10):
            arm_edges.extend([((distance, 39.8, thickness / 2), True), ((distance, 40.2, thickness / 2), False)])
        probes("forty-millimetre-arm-boundaries", arm_edges)
        probes("plate-thickness-and-boss-height", [
            ((20, 40, 0.2), True), ((20, 40, thickness - 0.2), True),
            ((20, 40, -0.2), False), ((20, 40, thickness + 0.2), False),
            ((boss_x + 7, 20, thickness + 0.2), True), ((boss_x + 7, 20, top - 0.2), True), ((boss_x + 7, 20, top + 0.2), False),
        ])

        def radial_samples(center, heights, radii):
            for z in heights:
                for radius, expected in radii:
                    for i in range(16):
                        angle = i * math.tau / 16
                        yield ((center[0] + radius * math.cos(angle),
                                center[1] + radius * math.sin(angle), z), expected)

        probes("eighteen-millimetre-hole-through-plate",
               radial_samples((20, 80), (0.2, thickness / 2, thickness - 0.2), ((0, False), (8.8, False), (9.2, True))))
        probes("eight-millimetre-hole-through-boss-and-plate",
               radial_samples((boss_x, 20), (0.2, thickness / 2, thickness - 0.2, thickness + 1, thickness + 6, top - 0.2), ((0, False), (3.8, False), (4.2, True))))
        probes("twenty-four-millimetre-boss-cross-sections",
               radial_samples((boss_x, 20), (thickness + 1, thickness + 6, top - 0.2), ((7, True), (11.8, True), (12.2, False))))

        cylinders = []
        planes = []
        for face in solid.Faces():
            face_box = face.BoundingBox()
            bounds = {
                "minimum": [face_box.xmin - origin[0], face_box.ymin - origin[1], face_box.zmin - origin[2]],
                "maximum": [face_box.xmax - origin[0], face_box.ymax - origin[1], face_box.zmax - origin[2]],
                "size": [face_box.xlen, face_box.ylen, face_box.zlen],
            }
            if face.geomType() == "CYLINDER":
                cylinder = face._geomAdaptor().Cylinder()
                location, direction = cylinder.Location(), cylinder.Axis().Direction()
                cylinders.append({
                    "radius": cylinder.Radius(),
                    "axisXYFromBoundingBoxMinimum": [location.X() - origin[0], location.Y() - origin[1]],
                    "axisDirection": [direction.X(), direction.Y(), direction.Z()],
                    "zRange": [bounds["minimum"][2], bounds["maximum"][2]],
                    "areaMm2": face.Area(),
                })
            elif face.geomType() == "PLANE":
                planes.append(bounds)
        report["measured"]["cylindricalFaces"] = cylinders

        # Circular walls must have the exact radius and axis location, full
        # circumference, and required height.  Point samples alone are weaker.
        for name, radius, center, z_range in (
            ("plate-hole-cylinder", 9, (20, 80), (0, thickness)),
            ("boss-outer-cylinder", 12, (boss_x, 20), (thickness, top)),
            ("boss-hole-cylinder", 4, (boss_x, 20), (0, top)),
        ):
            matches = [c for c in cylinders if close(c["radius"], radius)
                       and all(close(c["axisXYFromBoundingBoxMinimum"][i], center[i]) for i in range(2))
                       and abs(c["axisDirection"][0]) < 1e-6 and abs(c["axisDirection"][1]) < 1e-6]
            actual_z = [min((c["zRange"][0] for c in matches), default=math.inf),
                        max((c["zRange"][1] for c in matches), default=-math.inf)]
            actual_area = sum(c["areaMm2"] for c in matches)
            expected_area = math.tau * radius * (z_range[1] - z_range[0])
            passed = bool(matches) and all(close(actual_z[i], z_range[i]) for i in range(2)) \
                and abs(actual_area - expected_area) <= max(0.05, expected_area * 1e-4)
            record(name, passed, radius=radius, centerFromBoundingBoxMinimum=list(center),
                   expectedZRange=list(z_range), actualZRange=actual_z if matches else None,
                   expectedWallAreaMm2=expected_area, actualWallAreaMm2=actual_area, matchingFaces=len(matches))

        # Every original vertical L corner has a 1x1 diagonal planar bevel.
        # The re-entrant corner gains a triangle while five convex corners lose
        # one, so the total area change is -2 mm² over the plate thickness.
        corner_boxes = [(0, 0), (width - 1, 0), (width - 1, 39), (40, 40), (39, 99), (0, 99)]
        chamfer_matches = []
        for x, y in corner_boxes:
            matches = [p for p in planes if all(close(p["minimum"][i], v) for i, v in enumerate((x, y, 0)))
                       and all(close(p["size"][i], v) for i, v in enumerate((1, 1, thickness)))]
            chamfer_matches.append({"minimumFromBoundingBoxMinimum": [x, y, 0], "faceCount": len(matches)})
        record("six-one-millimetre-vertical-corner-chamfers",
               all(c["faceCount"] == 1 for c in chamfer_matches), corners=chamfer_matches)

        unchamfered_volume = (40 * 100 + 40 * (width - 40)) * thickness - math.pi * 9 ** 2 * thickness + math.pi * 12 ** 2 * 12 - math.pi * 4 ** 2 * top
        expected_volume = unchamfered_volume - 2 * thickness
        actual_volume = solid.Volume()
        record("analytical-volume-with-six-corner-chamfers", abs(actual_volume - expected_volume) <= 0.5,
               formula="(40*100+40*(width-40))*thickness - pi*9^2*thickness + pi*12^2*12 - pi*4^2*(thickness+12) - 2*thickness",
               unchamferedVolumeMm3=unchamfered_volume, expectedVolumeMm3=expected_volume,
               actualVolumeMm3=actual_volume, toleranceMm3=0.5)
    except Exception as exc:
        report["error"] = {"type": type(exc).__name__, "message": str(exc)}

    report["passed"] = not report.get("error") and bool(report["checks"]) and all(c["passed"] for c in report["checks"])
    report["failedChecks"] = [c["id"] for c in report["checks"] if not c["passed"]]
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", nargs="?", type=Path, default=DEFAULT_STEP)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--width", type=float, default=100)
    parser.add_argument("--thickness", type=float, default=8)
    args = parser.parse_args()
    report = verify(args.step, args.width, args.thickness)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({"passed": report["passed"], "failedChecks": report["failedChecks"],
                      "report": str(args.report.resolve()), "error": report.get("error")}, ensure_ascii=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
