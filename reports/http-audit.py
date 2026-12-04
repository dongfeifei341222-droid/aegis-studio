"""Focused HTTP verification for the frontend workflow; does not control a browser."""
from __future__ import annotations

import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = "http://127.0.0.1:8000"
OUT = Path(__file__).with_name("http-audit.json")
cases: list[dict] = []


def call(path: str, payload=None):
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(BASE + path, data=data, headers={"Content-Type": "application/json", "Origin": "http://127.0.0.1:4173"})
    try:
        with urlopen(request, timeout=60) as response:
            raw = response.read()
            return response.status, raw, dict(response.headers)
    except HTTPError as response:
        return response.code, response.read(), dict(response.headers)


def json_call(path: str, payload=None):
    status, body, headers = call(path, payload)
    return status, json.loads(body), headers


status, health, headers = json_call("/api/health")
cases.append({"case": "health", "passed": status == 200 and health["engine"] == "cadquery-occt", "data": health})

prompts = {
    "bracket": "生成一块 L 型安装支架：底板 120×80×8，立板高 90×8，内侧 R6，底板四孔 Ø10，两条三角加强筋",
    "flange": "做一个法兰传动轴：轴长 180，主轴 Ø30，两端 Ø60 法兰厚 12，法兰 6×Ø8 等分孔，键槽 8×4×50",
    "gearbox": "做一个齿轮箱壳体：外包络 160×120×80，壁厚 6，顶部开口，四角安装座 Ø10，边缘圆角 R3",
}

for template, prompt in prompts.items():
    status, plan, headers = json_call("/api/plan", {"prompt": prompt, "template": template})
    cases.append({"case": f"{template}-plan", "passed": status == 200 and plan["template"] == template,
                  "httpStatus": status, "model": plan.get("model"), "actions": plan.get("actions"),
                  "cors": headers.get("access-control-allow-origin")})
    document = plan["document"]
    status, result, headers = json_call("/api/build", {"document": document, "export": ["mesh", "step", "stl"]})
    cases.append({"case": f"{template}-build", "passed": status == 200 and result["status"] == "ok" and result["stats"]["valid"],
                  "httpStatus": status, "stats": result.get("stats"), "featureStates": result.get("featureStates"), "diagnostics": result.get("diagnostics")})
    for fmt, path in result["files"].items():
        status, body, headers = call(path)
        cases.append({"case": f"{template}-{fmt}-export", "passed": status == 200 and len(body) > 100,
                      "httpStatus": status, "bytes": len(body), "contentType": headers.get("content-type"), "disposition": headers.get("content-disposition")})
    # Saved documents use precisely this result envelope field.
    saved = json.loads(json.dumps(result["document"]))
    status, validation, _ = json_call("/api/document/validate", saved)
    cases.append({"case": f"{template}-save-open-roundtrip", "passed": status == 200 and validation.get("valid") and validation.get("document") == saved,
                  "httpStatus": status})

    changed = dict(saved["model"])
    changed["shaftLength" if template == "flange" else "width"] += 10
    status, changed_plan, _ = json_call("/api/plan", {"template": template, "model": changed})
    status2, changed_result, _ = json_call("/api/build", {"document": changed_plan["document"], "export": ["mesh"]})
    cases.append({"case": f"{template}-parameter-rebuild", "passed": status == 200 and status2 == 200 and changed_result["status"] == "ok",
                  "httpStatus": status2, "model": changed_plan["document"]["model"]})

for name, payload in [
    ("negative-width", {"template": "bracket", "model": {"width": -1}}),
    ("fractional-hole-count", {"template": "bracket", "model": {"holeCount": 2.5}}),
    ("out-of-boundary-hole-pattern", {"template": "bracket", "model": {"spacingX": 119}}),
    ("flange-too-small", {"template": "flange", "model": {"flangeDiameter": 20}}),
    ("keyway-too-deep", {"template": "flange", "model": {"keyDepth": 20}}),
    ("shell-no-cavity", {"template": "gearbox", "model": {"wallThicknessBox": 70}}),
]:
    status, error, _ = json_call("/api/plan", payload)
    cases.append({"case": name, "passed": status == 422 and bool(error.get("diagnostics")), "httpStatus": status, "diagnostics": error.get("diagnostics")})

report = {"kind": "HTTP integration audit; browser unavailable", "base": BASE, "passed": all(c["passed"] for c in cases), "cases": cases}
OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({"passed": report["passed"], "count": len(cases), "report": str(OUT)}, ensure_ascii=False))
raise SystemExit(0 if report["passed"] else 1)
