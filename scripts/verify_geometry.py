"""Extended geometry evidence only; this does not certify the complete Day 6-10 plan."""

from __future__ import annotations

import argparse
from collections import Counter
import json
import logging
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from backend import engine
from backend.main import app
from scripts.baseline import environment
from scripts.verify_phase1 import check_build


def load_cases(directory):
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(Path(directory).glob("*.json"))]


def check_negative(client, case):
    # A private output directory makes leak detection independent of the
    # user's running local service and unrelated builds in another process.
    original_export_dir = engine.EXPORT_DIR
    with tempfile.TemporaryDirectory(prefix="aegis-negative-") as negative_output:
        try:
            engine.EXPORT_DIR = Path(negative_output)
            response = client.post("/api/build", json=case["request"])
            payload = response.json()
            leaked_files = [path.name for path in engine.EXPORT_DIR.iterdir()]
        finally:
            engine.EXPORT_DIR = original_export_dir
    expected = case["expected"]
    record = {"id": case["id"], "kind": expected["kind"], "httpStatus": response.status_code,
              "diagnostics": payload.get("diagnostics", []), "errors": []}
    if response.status_code != expected["httpStatus"]:
        record["errors"].append(f"expected HTTP {expected['httpStatus']}, got {response.status_code}")
    if payload.get("status") != expected["status"]:
        record["errors"].append("negative input was reported as a success")
    if payload.get("files"):
        record["errors"].append("failed build published an export")
    if payload.get("mesh", {}).get("vertices"):
        record["errors"].append("failed build returned a success mesh")
    if leaked_files:
        record["errors"].append("failed build left a file behind")
    diagnostic = next((item for item in record["diagnostics"] if item.get("code") == expected["diagnosticCode"]), None)
    if diagnostic is None:
        record["errors"].append(f"missing {expected['diagnosticCode']} diagnostic")
    else:
        if not diagnostic.get("message") or not diagnostic.get("suggestion"):
            record["errors"].append("diagnostic is not actionable")
        if expected.get("requireFeatureId") and not diagnostic.get("featureId"):
            record["errors"].append("kernel failure lacks featureId")
        if expected.get("operation") and diagnostic.get("operation") != expected["operation"]:
            record["errors"].append("kernel failure attributed to wrong operation")
        if expected.get("field") and diagnostic.get("field") != expected["field"]:
            record["errors"].append("parameter failure attributed to wrong field")
        if expected.get("requireFeatureId"):
            plan = client.post("/api/plan", json={"template": case["request"]["template"]})
            canonical = plan.json().get("document", {}).get("features", [])
            correct_id = next((feature["id"] for feature in canonical if feature["op"] == expected.get("operation")), None)
            if correct_id is None or diagnostic.get("featureId") != correct_id:
                record["errors"].append("parameter/kernel failure featureId does not match its canonical operation")
    record["passed"] = not record["errors"]
    return record


def verify_geometry():
    cases, negative = load_cases(ROOT / "tests" / "golden"), load_cases(ROOT / "tests" / "golden_invalid")
    counts = Counter(case["request"]["template"] for case in cases)
    if counts != {"bracket": 10, "flange": 10, "gearbox": 10}:
        raise ValueError(f"expected 10 cases per template, got {dict(counts)}")
    report = {"phase": "extended-geometry-regression", "scope": "Extended Day 6-10 geometry evidence; the full daily checklist has not been individually audited",
              "environment": environment(), "fixtureCounts": dict(counts), "cases": [], "negativeCases": [],
              "knownGaps": [
                  "The complete Day 6-10 checklist still needs an individual acceptance audit; this report covers the stated geometry checks only.",
                  "The kernel executes canonical template stages, not arbitrary FeatureGraph operations planned for a later phase.",
                  "Chamfer is unsupported; it is not counted as geometry coverage.",
                  "STEP read-back uses the same OCCT family; SolidWorks/FreeCAD/Onshape interoperability is unverified.",
                  "Valid gearbox wallThicknessBox=15 radius=3 can fail at the fillet stage; this is a tracked kernel negative.",
              ]}
    with TestClient(app) as client, tempfile.TemporaryDirectory(prefix="aegis-geometry-") as temporary_dir:
        for case in cases:
            report["cases"].append(check_build(client, case, temporary_dir))
        for case in negative:
            report["negativeCases"].append(check_negative(client, case))
        below_plan_limit = client.post("/api/build", json={
            "template": "gearbox", "model": {"wallThicknessBox": 1.5, "radius": 0, "holeDiameter": 6}, "export": ["mesh"]})
        observed = below_plan_limit.json()
        report["manufacturingRuleObservation"] = {
            "rule": "Gearbox walls below 2 mm must be rejected before the kernel",
            "testedWallThicknessMm": 1.5, "httpStatus": below_plan_limit.status_code,
            "status": observed.get("status"), "valid": observed.get("stats", {}).get("valid"),
            "blockedAsPlanned": below_plan_limit.status_code == 422 and any(d.get("code") == "PARAM_OUT_OF_RANGE" for d in observed.get("diagnostics", [])),
            "diagnostics": observed.get("diagnostics", []),
            "impact": "Explicit manufacturing boundary evidence; included in the geometry gate result",
        }
    good = report["cases"]
    mesh_drift, step_drift, step_volume_drift, stl_drift = [], [], [], []
    for record in good:
        stats, mesh, step = record.get("stats", {}), record.get("meshBBoxMm"), record.get("stepRoundtrip")
        bbox = stats.get("bboxMm")
        if bbox and mesh:
            expected = {"x": bbox["x"], "y": bbox["z"], "z": bbox["y"]}
            mesh_drift.extend(abs(mesh[axis]-expected[axis]) for axis in ("x", "y", "z"))
        if bbox and step:
            step_drift.extend(abs(step["bboxMm"][axis]-bbox[axis]) for axis in ("x", "y", "z"))
            step_volume_drift.append(abs(step["volumeMm3"]-stats["volumeMm3"])/stats["volumeMm3"])
        if bbox and record.get("stlParsed"):
            stl_drift.extend(abs(record["stlParsed"]["bboxMm"][axis]-bbox[axis]) for axis in ("x", "y", "z"))
    report["passed"] = all(item["passed"] for item in report["cases"] + report["negativeCases"]) and report["manufacturingRuleObservation"]["blockedAsPlanned"]
    report["summary"] = {
        "geometryGate": "PASS" if report["passed"] else "FAIL",
        "wholeDay06To10": "INCOMPLETE",
        "goldenPassed": sum(item["passed"] for item in report["cases"]),
        "goldenCount": len(cases), "negativePassed": sum(item["passed"] for item in report["negativeCases"]),
        "negativeCount": len(negative), "materialProbeCount": sum(len(item.get("materialProbes", [])) for item in good),
        "stepRoundtripCount": sum(bool(item.get("stepRoundtrip")) for item in good),
        "stlParsedCount": sum(bool(item.get("stlParsed")) for item in good),
        "meshBBoxMaxErrorMm": max(mesh_drift, default=None),
        "stepBBoxMaxErrorMm": max(step_drift, default=None),
        "stepVolumeMaxRelativeError": max(step_volume_drift, default=None),
        "meshVolumeMaxRelativeError": max((item.get("meshMetrics", {}).get("volumeRelativeError", 0) for item in good), default=None),
        "stlBBoxMaxErrorMm": max(stl_drift, default=None),
        "stlVolumeMaxRelativeError": max((item.get("stlParsed", {}).get("volumeRelativeError", 0) for item in good), default=None),
    }
    return report


def write_report(report, output):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = report["summary"]
    lines = ["# Extended geometry regression evidence", "",
             f"Geometry gate: **{summary['geometryGate']}**. Complete Day 6-10 plan: **INCOMPLETE**.", "",
             f"Golden: {summary['goldenPassed']}/{summary['goldenCount']}; negatives: {summary['negativePassed']}/{summary['negativeCount']}; engineering material/void probes: {summary['materialProbeCount']}.", "",
             "| Case | Template | Valid | Solids | STEP | STL | Probe count | Result |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    cases = {case["id"]: case for case in load_cases(ROOT / "tests" / "golden")}
    for item in report["cases"]:
        stats = item.get("stats", {})
        lines.append(f"| {item['id']} | {cases[item['id']]['request']['template']} | {stats.get('valid')} | {stats.get('solidCount')} | {bool(item.get('stepRoundtrip'))} | {bool(item.get('stlParsed'))} | {len(item.get('materialProbes', []))} | {'PASS' if item['passed'] else '; '.join(item['errors'])} |")
    lines += ["", "## Measured errors", ""]
    for name in ("meshBBoxMaxErrorMm", "stepBBoxMaxErrorMm", "stepVolumeMaxRelativeError", "meshVolumeMaxRelativeError", "stlBBoxMaxErrorMm", "stlVolumeMaxRelativeError"):
        lines.append(f"- {name}: {summary[name]}")
    schemas = sorted({item.get("exports", {}).get("step", {}).get("fileSchema", "unknown") for item in report["cases"]})
    lines += ["", "Actual STEP FILE_SCHEMA: " + "; ".join(schemas), "",
              "STL evidence is a stdlib binary triangle parse plus bounds/volume/normal checks, not an independent CAD reader.", "",
              "## Expected failures", "", "| Case | HTTP | Diagnostic | Result |", "| --- | --- | --- | --- |"]
    for item in report["negativeCases"]:
        lines.append(f"| {item['id']} | {item['httpStatus']} | {', '.join(d.get('code', '') for d in item['diagnostics'])} | {'PASS' if item['passed'] else '; '.join(item['errors'])} |")
    lines += ["", "## Remaining gaps", ""] + ["- "+gap for gap in report["knownGaps"]] + [""]
    observed = report["manufacturingRuleObservation"]
    lines += [f"Observed 1.5 mm housing wall: HTTP {observed['httpStatus']}, status={observed['status']}, valid={observed['valid']}, blockedAsPlanned={observed['blockedAsPlanned']}.", ""]
    output.with_suffix(".md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "reports" / "geometry-day06-10")
    args = parser.parse_args()
    logging.disable(logging.INFO)
    result = verify_geometry()
    write_report(result, args.output)
    print(json.dumps(result["summary"], ensure_ascii=False))
    raise SystemExit(0 if result["passed"] else 1)

