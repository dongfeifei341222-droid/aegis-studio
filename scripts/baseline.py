"""Record the current API, exports and independent STEP properties without restarting servers."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import platform
import re
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import cadquery as cq
from fastapi.testclient import TestClient

from backend.main import app


def environment():
    return {
        "python": sys.version,
        "platform": platform.platform(),
        "packages": {name: importlib.metadata.version(name) for name in (
            "cadquery", "cadquery-ocp", "fastapi", "pydantic", "pytest", "pytest-cov", "httpx", "hypothesis", "psutil")},
    }


def bbox_mesh(mesh):
    return {axis: max(v[i] for v in mesh["vertices"]) - min(v[i] for v in mesh["vertices"])
            for i, axis in enumerate(("x", "y", "z"))}


def shape_properties(shape):
    from OCP.BRepBndLib import BRepBndLib
    from OCP.Bnd import Bnd_Box

    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape.wrapped, bounds, False, False)
    xmin, ymin, zmin, xmax, ymax, zmax = bounds.Get()
    return {"valid": shape.isValid(), "solidCount": len(shape.Solids()), "volumeMm3": shape.Volume(),
            "bboxMm": {"x": xmax - xmin, "y": ymax - ymin, "z": zmax - zmin}}


def step_file_schema(content: bytes) -> str | None:
    match = re.search(r"FILE_SCHEMA\s*\(\s*\((.*?)\)\s*\)\s*;", content.decode("ascii", errors="replace"), flags=re.S)
    return match.group(1).strip() if match else None


def capture():
    report = {"phase": "current-api-baseline", "environment": environment(), "cases": []}
    with TestClient(app) as client, tempfile.TemporaryDirectory(prefix="aegis-baseline-") as task_tmp:
        report["health"] = client.get("/api/health").json()
        for template in ("bracket", "flange", "gearbox"):
            request = {"template": template, "model": {}, "export": ["mesh", "step", "stl"]}
            plan = client.post("/api/plan", json={"template": template, "model": {}})
            start = time.perf_counter()
            response = client.post("/api/build", json=request)
            payload = response.json()
            record = {"template": template, "planStatus": plan.status_code, "plan": plan.json(),
                      "buildStatus": response.status_code, "wallMs": (time.perf_counter() - start) * 1000,
                      "build": {k: v for k, v in payload.items() if k != "mesh"}, "exports": {}}
            if payload.get("mesh") and payload["mesh"].get("vertices"):
                record["meshBBoxMm"] = bbox_mesh(payload["mesh"])
            for fmt, url in payload.get("files", {}).items():
                exported = client.get(url)
                record["exports"][fmt] = {"status": exported.status_code, "bytes": len(exported.content)}
                if fmt == "step" and exported.status_code == 200:
                    record["exports"][fmt]["fileSchema"] = step_file_schema(exported.content)
                    export_path = Path(task_tmp) / f"{template}.step"
                    export_path.write_bytes(exported.content)
                    record["stepRoundtrip"] = shape_properties(cq.importers.importStep(str(export_path)).val())
            report["cases"].append(record)
    return report


def write_report(report, prefix: Path):
    prefix.parent.mkdir(parents=True, exist_ok=True)
    prefix.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# API/CAD baseline", "", f"Python {report['environment']['python'].split()[0]}, CadQuery {report['environment']['packages']['cadquery']}", "",
             "| Template | Plan | Build | Engine/status | Wall ms | STEP solid count | Valid | FILE_SCHEMA |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for case in report["cases"]:
        step, build = case.get("stepRoundtrip", {}), case["build"]
        schema = case.get("exports", {}).get("step", {}).get("fileSchema", "n/a")
        lines.append(f"| {case['template']} | {case['planStatus']} | {case['buildStatus']} | {build.get('engine')}/{build.get('status')} | {case['wallMs']:.1f} | {step.get('solidCount', 'n/a')} | {step.get('valid', 'n/a')} | {schema} |")
    lines += ["", "The immutable pre-refactor record is reports/legacy_baseline.json.", ""]
    prefix.with_suffix(".md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "reports" / "baseline")
    args = parser.parse_args()
    result = capture()
    write_report(result, args.output)
    print(f"Saved {args.output.with_suffix('.json')}")

