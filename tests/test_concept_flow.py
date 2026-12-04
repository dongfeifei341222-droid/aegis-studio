"""Concept flow policy: retries, multi-body fallback, diagnostic narrowing."""
from uuid import uuid4

import pytest

from backend.concept import build_with_fallback, concept_build, narrow_diagnostics

pytestmark = pytest.mark.unit


def node(fid, op, params=None, inputs=None):
    return {"id": fid, "op": op, "label": fid, "params": params or {}, "inputs": inputs or []}


def doc(features, output=None):
    return {
        "schemaVersion": "2.0",
        "documentId": str(uuid4()),
        "name": "concept-test",
        "parameters": {},
        "features": features,
        "outputId": output or features[-1]["id"],
    }


DISJOINT = doc([
    node("body", "box", {"width": 60, "depth": 120, "height": 30}),
    node("wheel", "cylinder", {"diameter": 30, "height": 10, "axis": "Y", "position": [0, 70, 15]}),
    node("all", "union", {}, ["body", "wheel"]),
])


def test_diagnostics_are_narrowed_to_the_repair_schema():
    narrowed = narrow_diagnostics([
        {"code": "CUT_NO_EFFECT", "featureId": "cut1", "message": "切除工具没有移除材料", "suggestion": "检查刀具", "extra": {"volume": 0}},
        {"message": "no code"},
        {"code": "FINAL_MULTI_SOLID", "severity": "error"},
    ])
    assert narrowed == [
        {"code": "CUT_NO_EFFECT", "featureId": "cut1", "message": "切除工具没有移除材料", "suggestion": "检查刀具"},
        {"code": "FINAL_MULTI_SOLID"},
    ]


def test_fallback_returns_parts_when_the_design_is_really_an_assembly():
    result = build_with_fallback(DISJOINT, exports=("mesh",))
    assert result["status"] == "ok"
    assert result["stats"]["solidCount"] == 2
    assert len(result["parts"]) == 2


def test_fallback_does_not_mask_other_failures():
    broken = doc([node("plate", "box", {"width": 20, "depth": 20, "height": 10}),
                  node("tool", "box", {"width": 5, "depth": 5, "height": 5, "position": [100, 100, 100]}),
                  node("cut", "cut", {}, ["plate", "tool"])])
    result = build_with_fallback(broken, exports=("mesh",))
    assert result["status"] == "error"
    assert result["diagnostics"][0]["code"] == "CUT_NO_EFFECT"


def test_concept_build_retries_once_after_a_repair():
    calls = {"plan": 0, "repair": 0}

    def fake_plan(prompt, hints=None):
        calls["plan"] += 1
        broken = doc([node("plate", "box", {"width": 20, "depth": 20, "height": 10}),
                      node("tool", "box", {"width": 5, "depth": 5, "height": 5, "position": [100, 100, 100]}),
                      node("cut", "cut", {}, ["plate", "tool"])])
        return {"document": broken, "questions": [], "warnings": []}

    def fake_repair(prompt, document=None, diagnostics=None):
        calls["repair"] += 1
        single = doc([node("plate", "box", {"width": 40, "depth": 40, "height": 8})])
        return {"document": single, "questions": []}

    outcome = concept_build("design a plate", plan=fake_plan, repair=fake_repair)
    assert calls == {"plan": 1, "repair": 1}
    assert outcome["status"] == "ok"
    assert outcome["result"]["stats"]["solidCount"] == 1
    assert [entry["stage"] for entry in outcome["trace"]] == ["build", "build"]


def test_concept_build_reports_why_it_stopped():
    def fake_plan(prompt, hints=None):
        broken = doc([node("plate", "box", {"width": 20, "depth": 20, "height": 10}),
                      node("tool", "box", {"width": 5, "depth": 5, "height": 5, "position": [100, 100, 100]}),
                      node("cut", "cut", {}, ["plate", "tool"])])
        return {"document": broken, "questions": [], "warnings": []}

    def fake_repair(prompt, document=None, diagnostics=None):
        return {"document": None, "questions": ["请给出孔位"]}

    outcome = concept_build("design a plate", plan=fake_plan, repair=fake_repair)
    assert outcome["status"] == "error"
    assert outcome["trace"][0]["codes"] == ["CUT_NO_EFFECT"]
    assert outcome["trace"][-1]["stage"] == "repair"


def test_concept_build_repairs_when_geometry_fails_its_own_checks():
    calls = {"build": 0, "repair": 0}
    single = doc([node("plate", "box", {"width": 40, "depth": 40, "height": 8})])

    def fake_plan(prompt, hints=None):
        return {"document": single, "questions": [], "warnings": []}

    def fake_repair(prompt, document=None, diagnostics=None):
        calls["repair"] += 1
        assert any(item["code"] == "ACCEPTANCE_FAILED" for item in diagnostics)
        assert any("未闭合" in item["message"] for item in diagnostics)
        return {"document": single, "questions": []}

    def fake_build(document, exports=("mesh",), multi_body=False):
        calls["build"] += 1
        healthy = calls["build"] > 1
        report = {
            "status": "pass" if healthy else "issues",
            "passed": 1,
            "failed": 0 if healthy else 1,
            "unverified": 0,
            "checks": [
                {"id": "topology", "label": "拓扑闭合", "status": "pass" if healthy else "fail",
                 "detail": "无自由边，实体闭合" if healthy else "存在 2 条自由边，实体未闭合"}
            ],
            "measurements": {},
        }
        return {"status": "ok", "diagnostics": [], "dimensionChecks": report, "stats": {"solidCount": 1}, "parts": []}

    outcome = concept_build("design a plate", plan=fake_plan, repair=fake_repair, build=fake_build)
    assert calls == {"build": 2, "repair": 1}
    assert outcome["status"] == "ok"
    assert outcome["result"]["dimensionChecks"]["status"] == "pass"


def test_concept_build_retries_when_the_planner_asks_instead_of_modelling():
    prompts = []

    def fake_plan(prompt, hints=None):
        prompts.append(prompt)
        if "不要再追问尺寸" in prompt:
            return {"document": doc([node("plate", "box", {"width": 40, "depth": 40, "height": 8})]),
                    "questions": [], "warnings": ["比例概念模型"]}
        return {"document": None, "questions": ["请提供车长（mm）"], "warnings": []}

    outcome = concept_build("1:10 两厢小车模型", plan=fake_plan)
    assert len(prompts) == 2
    assert "不要再追问尺寸" in prompts[1]
    assert outcome["status"] == "ok"
    assert outcome["trace"][0]["status"] == "no-document"
    assert outcome["trace"][1] == {"stage": "plan", "status": "retry", "hasDocument": True}


def test_concept_build_surfaces_planner_clarification():
    def fake_plan(prompt, hints=None):
        return {"document": None, "questions": ["请说明零件结构"]}

    outcome = concept_build("something vague", plan=fake_plan)
    assert outcome["status"] == "error"
    assert outcome["trace"][0]["questions"] == ["请说明零件结构"]
