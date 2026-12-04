"""Day 1-5 gate: initial fixtures, B-Rep/mesh/STEP checks and ten bracket rebuilds."""

from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import cadquery as cq
from fastapi.testclient import TestClient

from backend.main import app
from scripts.baseline import bbox_mesh, environment, shape_properties, step_file_schema
from scripts.stl_check import parse_binary_stl


def within_bbox(actual, expected, tolerance):
    return all(math.isfinite(actual[axis]) and abs(actual[axis] - expected[axis]) <= tolerance for axis in ("x", "y", "z"))


def mesh_metrics(vertices, faces):
    """Independent triangle checks; signed volume respects the CAD mesh winding."""
    signed_six_volume, minimum_area = 0.0, math.inf
    for a, b, c in faces:
        p, q, r = vertices[a], vertices[b], vertices[c]
        ux, uy, uz = (q[i] - p[i] for i in range(3))
        vx, vy, vz = (r[i] - p[i] for i in range(3))
        nx, ny, nz = uy*vz-uz*vy, uz*vx-ux*vz, ux*vy-uy*vx
        minimum_area = min(minimum_area, math.sqrt(nx*nx + ny*ny + nz*nz) / 2)
        signed_six_volume += p[0]*(q[1]*r[2]-q[2]*r[1]) + p[1]*(q[2]*r[0]-q[0]*r[2]) + p[2]*(q[0]*r[1]-q[1]*r[0])
    return {"volumeMm3": abs(signed_six_volume)/6, "minimumTriangleAreaMm2": minimum_area}


def check_build(client, case, temporary_dir, repeat=0):
    start = time.perf_counter()
    response = client.post("/api/build", json=case["request"])
    payload = response.json()
    record = {"id": case["id"], "repeat": repeat, "httpStatus": response.status_code,
              "wallMs": (time.perf_counter() - start) * 1000, "errors": []}
    errors = record["errors"]
    if response.status_code != 200:
        errors.append(f"build HTTP {response.status_code}: {payload}")
        return record
    stats = payload.get("stats", {})
    record["stats"] = stats
    record["status"] = payload.get("status")
    record["diagnostics"] = payload.get("diagnostics")
    for field in ("valid", "solidCount", "volumeMm3", "bboxMm", "viewportBBoxMm", "outerEnvelopeVolumeMm3", "buildMs"):
        if field not in stats:
            errors.append(f"missing stats.{field}")
    if payload.get("status") != "ok" or payload.get("engine") != "cadquery-occt":
        errors.append("not an authoritative OCCT success")
    if stats.get("valid") is not True:
        errors.append("invalid B-Rep")
    if stats.get("solidCount") != case["expected"]["solidCount"]:
        errors.append("solidCount mismatch")
    bbox_for_envelope = stats.get("bboxMm")
    envelope = stats.get("outerEnvelopeVolumeMm3")
    if bbox_for_envelope and isinstance(envelope, (int, float)):
        computed_envelope = math.prod(bbox_for_envelope[axis] for axis in ("x", "y", "z"))
        if not math.isclose(envelope, computed_envelope, rel_tol=1e-9, abs_tol=1e-4):
            errors.append("outer envelope is not computed from authoritative B-Rep bounds")
    volume_value = stats.get("volumeMm3")
    if not isinstance(volume_value, (int, float)) or not math.isfinite(volume_value) or volume_value <= 0:
        errors.append("nonpositive/nonfinite volume")
    expected_volume = case["expected"].get("volumeMm3")
    if expected_volume is not None and isinstance(volume_value, (int, float)):
        if abs(volume_value - expected_volume) > case["expected"]["volumeAbsoluteToleranceMm3"]:
            errors.append("B-Rep volume differs from analytic engineering baseline")
    if not payload.get("document"):
        errors.append("missing authoritative document")
    if not isinstance(payload.get("diagnostics"), list):
        errors.append("missing diagnostics list")
    stages = payload.get("featureStates", [])
    record["featureStates"] = stages
    if not stages or any(stage.get("state") != "succeeded" or not isinstance(stage.get("elapsedMs"), (int, float)) or stage["elapsedMs"] < 0 for stage in stages):
        errors.append("successful build lacks timed template-stage evidence")
    vertices = payload.get("mesh", {}).get("vertices", [])
    faces = payload.get("mesh", {}).get("faces", [])
    if not vertices or not faces:
        errors.append("empty mesh")
    elif not all(len(vertex) == 3 and all(math.isfinite(v) for v in vertex) for vertex in vertices):
        errors.append("nonfinite mesh vertices")
    else:
        record["meshBBoxMm"] = bbox_mesh(payload["mesh"])
        view = stats.get("viewportBBoxMm")
        bbox = stats.get("bboxMm")
        # Curved surfaces are tessellated to the configured 0.1 mm chordal
        # tolerance; their sampled extrema need not land on exact CAD extrema.
        if view and not within_bbox(record["meshBBoxMm"], view, case["expected"]["meshBBoxToleranceMm"]):
            errors.append("mesh and viewportBBoxMm differ")
        if view and bbox:
            transformed = {"x": bbox["x"], "y": bbox["z"], "z": bbox["y"]}
            if not within_bbox(view, transformed, case["expected"]["meshBBoxToleranceMm"]):
                errors.append("mesh and B-Rep bounds differ after Z-up to Y-up conversion")
        expected_bbox = case["expected"].get("bboxMm")
        if bbox and expected_bbox and not within_bbox(bbox, expected_bbox, case["expected"]["stepBBoxToleranceMm"]):
            errors.append("B-Rep bbox differs from expected engineering dimensions")
    invalid_indexes = any(len(face) != 3 or any(not isinstance(i, int) or i < 0 or i >= len(vertices) for i in face) for face in faces)
    if invalid_indexes:
        errors.append("invalid triangle indexes")
    elif vertices and faces:
        metrics = mesh_metrics(vertices, faces)
        record["meshMetrics"] = metrics
        if metrics["minimumTriangleAreaMm2"] <= 1e-12:
            errors.append("degenerate triangle area")
        if isinstance(volume_value, (int, float)) and volume_value > 0:
            mesh_volume_drift = abs(metrics["volumeMm3"] - volume_value) / volume_value
            record["meshMetrics"]["volumeRelativeError"] = mesh_volume_drift
            if mesh_volume_drift > case["expected"].get("meshVolumeRelativeTolerance", 0.005):
                errors.append("mesh and B-Rep volume differ beyond tessellation budget")
    exports = {}
    for fmt in ("step", "stl"):
        url = payload.get("files", {}).get(fmt)
        if not url:
            errors.append(f"missing {fmt} export")
            continue
        exported = client.get(url)
        exports[fmt] = {"httpStatus": exported.status_code, "bytes": len(exported.content)}
        if exported.status_code != 200 or len(exported.content) == 0:
            errors.append(f"invalid {fmt} export")
        elif fmt == "step":
            exports[fmt]["fileSchema"] = step_file_schema(exported.content)
            path = Path(temporary_dir) / f"{case['id']}-{repeat}.step"
            path.write_bytes(exported.content)
            try:
                imported = cq.importers.importStep(str(path)).val()
                roundtrip = shape_properties(imported)
                record["stepRoundtrip"] = roundtrip
                probe_results = []
                for probe in case["expected"].get("probes", []):
                    actual_inside = bool(imported.isInside(tuple(probe["pointMm"]), 1e-7))
                    probe_results.append({**probe, "actualInside": actual_inside, "passed": actual_inside == probe["inside"]})
                    if actual_inside != probe["inside"]:
                        errors.append(f"engineering material/void probe failed: {probe['label']}")
                record["materialProbes"] = probe_results
                if not roundtrip["valid"] or roundtrip["solidCount"] != case["expected"]["solidCount"]:
                    errors.append("STEP roundtrip invalid or wrong solid count")
                if stats.get("bboxMm") and not within_bbox(roundtrip["bboxMm"], stats["bboxMm"], case["expected"]["stepBBoxToleranceMm"]):
                    errors.append("STEP roundtrip bounds drift")
                volume = stats.get("volumeMm3")
                if isinstance(volume, (int, float)) and volume > 0 and abs(roundtrip["volumeMm3"] - volume) / volume > case["expected"]["stepVolumeRelativeTolerance"]:
                    errors.append("STEP roundtrip volume drift")
            except Exception as error:
                errors.append(f"STEP import failed: {type(error).__name__}: {error}")
        elif fmt == "stl":
            try:
                stl = parse_binary_stl(exported.content)
                record["stlParsed"] = stl
                if stats.get("bboxMm") and not within_bbox(stl["bboxMm"], stats["bboxMm"], case["expected"]["meshBBoxToleranceMm"]):
                    errors.append("STL parsed triangle bounds differ from B-Rep")
                if isinstance(volume_value, (int, float)) and volume_value > 0:
                    stl["volumeRelativeError"] = abs(stl["volumeMm3"] - volume_value) / volume_value
                    if stl["volumeRelativeError"] > case["expected"].get("meshVolumeRelativeTolerance", 0.005):
                        errors.append("STL parsed triangle volume differs from B-Rep")
            except Exception as error:
                errors.append(f"STL binary triangle parse failed: {type(error).__name__}: {error}")
    record["exports"] = exports
    record["passed"] = not errors
    return record


def verify():
    all_cases = [json.loads(path.read_text(encoding="utf-8")) for path in sorted((ROOT / "tests" / "golden").glob("*.json"))]
    cases = [case for case in all_cases if case.get("suite", "phase1-initial") == "phase1-initial"]
    if len(cases) < 10:
        raise ValueError("Phase 1 needs at least ten legal initial golden cases")
    report = {"phase": "day01-05", "environment": environment(), "initialGoldenCount": len(cases), "cases": [], "determinism": []}
    with TestClient(app) as client, tempfile.TemporaryDirectory(prefix="aegis-phase1-") as temporary_dir:
        for case in cases:
            report["cases"].append(check_build(client, case, temporary_dir))
        bracket = next(case for case in cases if case["id"] == "bracket-default")
        for repeat in range(1, 11):
            report["determinism"].append(check_build(client, bracket, temporary_dir, repeat))
    signatures = [json.dumps({field: r.get("stats", {}).get(field) for field in ("valid", "solidCount", "volumeMm3", "bboxMm", "viewportBBoxMm")}, sort_keys=True) for r in report["determinism"]]
    report["determinismConsistent"] = len(set(signatures)) == 1
    report["passed"] = all(record.get("passed", False) for record in report["cases"] + report["determinism"]) and report["determinismConsistent"]
    report["summary"] = {"goldenPassed": sum(r.get("passed", False) for r in report["cases"]), "repeatsPassed": sum(r.get("passed", False) for r in report["determinism"]), "goNoGo": "GO" if report["passed"] else "NO-GO"}
    mesh_errors, step_errors, volume_errors = [], [], []
    for record in report["cases"]:
        stats, mesh, step = record.get("stats", {}), record.get("meshBBoxMm"), record.get("stepRoundtrip")
        bbox = stats.get("bboxMm")
        if bbox and mesh:
            transformed = {"x": bbox["x"], "y": bbox["z"], "z": bbox["y"]}
            mesh_errors.extend(abs(mesh[axis] - transformed[axis]) for axis in ("x", "y", "z"))
        if bbox and step:
            step_errors.extend(abs(step["bboxMm"][axis] - bbox[axis]) for axis in ("x", "y", "z"))
            volume = stats.get("volumeMm3")
            if volume:
                volume_errors.append(abs(step["volumeMm3"] - volume) / volume)
    report["summary"].update(
        meshBBoxMaxErrorMm=max(mesh_errors, default=None),
        stepBBoxMaxErrorMm=max(step_errors, default=None),
        stepVolumeMaxRelativeError=max(volume_errors, default=None),
    )
    return report


def write_report(report, output: Path):
    output.parent.mkdir(parents=True, exist_ok=True)
    output.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = report["summary"]
    lines = ["# Day 1-5 geometry gate", "", f"Result: **{summary['goNoGo']}**", "", f"Golden: {summary['goldenPassed']}/{report['initialGoldenCount']}; bracket repeats: {summary['repeatsPassed']}/10; deterministic stats: {report['determinismConsistent']}", "",
             "| Fixture | Status | Valid | Solids | Wall ms | FILE_SCHEMA | Problems |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for r in report["cases"]:
        stats = r.get("stats", {})
        schema = r.get("exports", {}).get("step", {}).get("fileSchema", "n/a")
        lines.append(f"| {r['id']} | {'PASS' if r.get('passed') else 'FAIL'} | {stats.get('valid')} | {stats.get('solidCount')} | {r['wallMs']:.1f} | {schema} | {'; '.join(r['errors']) or 'none'} |")
    lines += ["", "Scope: legal initial documents only; this is not a commercial release certification.", ""]
    lines += [f"Mesh/B-Rep maximum axis error: {summary.get('meshBBoxMaxErrorMm')} mm (limit 0.10 mm).",
              f"STEP/B-Rep maximum axis error: {summary.get('stepBBoxMaxErrorMm')} mm (limit 0.05 mm).",
              f"STEP/B-Rep maximum relative volume error: {summary.get('stepVolumeMaxRelativeError')} (limit 0.001).", ""]
    output.with_suffix(".md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "reports" / "phase1")
    args = parser.parse_args()
    result = verify()
    write_report(result, args.output)
    print(json.dumps(result["summary"], ensure_ascii=False))
    raise SystemExit(0 if result["passed"] else 1)
