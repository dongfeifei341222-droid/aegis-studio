"""One-sentence concept modelling: plan, build, self-repair, multi-body fallback.

The planner is a language model, so a single round is not reliable: it can emit
a dimension outside the 2000 mm envelope, a cut that removes nothing, or a
body that is really an assembly. This module owns that retry policy so the API
layer stays thin and the behaviour is testable without a network call.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence

from pydantic import BaseModel, Field

from .generative_engine import build_generated
from .model_provider import ProviderError, plan_with_provider, repair_with_provider
from .regression import compare_invariants, snapshot

DIAGNOSTIC_FIELDS = ("code", "featureId", "operation", "message", "suggestion")
SINGLE_SOLID_FAILURES = {"FINAL_MULTI_SOLID"}
CONCEPT_RETRY_PROMPT = (
    "{prompt}\n\n"
    "补充要求：这是方案阶段的概念模型，请不要再追问尺寸，直接按该类产品的公开典型比例给出一版"
    "可构建的操作图（整车常用 1:10，所有尺寸落在 2000 mm 内），把假设写进 assumptions 与 warnings。"
)


class ConceptBuildRequest(BaseModel):
    """One sentence plus optional hints; the flow owns retries and fallbacks."""

    prompt: str = Field(min_length=2, max_length=12000)
    hints: dict[str, Any] = Field(default_factory=dict)
    export: list[str] = Field(default_factory=lambda: ["mesh", "step"])
    attempts: int = Field(default=3, ge=1, le=4)


def narrow_diagnostics(diagnostics: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Keep only the fields the repair prompt accepts, dropping detail payloads."""

    narrowed = []
    for item in diagnostics:
        entry = {key: item[key] for key in DIAGNOSTIC_FIELDS if item.get(key) is not None}
        if entry.get("code"):
            narrowed.append(entry)
    return narrowed[:16]


def build_with_fallback(
    document: Mapping[str, Any],
    *,
    exports: Sequence[str] = ("mesh", "step"),
    build: Callable[..., dict[str, Any]] = build_generated,
) -> dict[str, Any]:
    """Build as one solid; if the model is really an assembly, return it as parts."""

    result = build(document, exports=tuple(exports))
    if result.get("status") == "ok":
        return result
    codes = {diagnostic.get("code") for diagnostic in result.get("diagnostics") or []}
    if codes & SINGLE_SOLID_FAILURES:
        return build(document, exports=tuple(exports), multi_body=True)
    return result


def concept_build(
    prompt: str,
    *,
    attempts: int = 3,
    exports: Sequence[str] = ("mesh", "step"),
    hints: Mapping[str, Any] | None = None,
    plan: Callable[..., dict[str, Any]] = plan_with_provider,
    repair: Callable[..., dict[str, Any]] = repair_with_provider,
    build: Callable[..., dict[str, Any]] = build_generated,
) -> dict[str, Any]:
    """Plan from one sentence and drive build/repair until it holds or runs out.

    Returns ``{"status": "ok"|"error", "result": ..., "plan": ..., "trace": [...]}``
    where ``trace`` records what each round produced, so a failure is explainable
    rather than a single opaque message.
    """

    trace: list[dict[str, Any]] = []
    try:
        planned = plan(prompt, hints=dict(hints or {}))
    except ProviderError as error:
        return {"status": "error", "result": None, "plan": None, "trace": [{"stage": "plan", "error": str(error)}]}
    document = planned.get("document")
    if not document:
        # The planner defaults to asking for dimensions. In concept mode that is
        # the wrong answer: ask again for one proportion-based attempt instead.
        trace.append(
            {
                "stage": "plan",
                "status": "no-document",
                "questions": planned.get("questions"),
                "warnings": planned.get("warnings"),
            }
        )
        try:
            planned = plan(CONCEPT_RETRY_PROMPT.format(prompt=prompt), hints=dict(hints or {}))
        except ProviderError as error:
            trace.append({"stage": "plan", "error": str(error)})
            return {"status": "error", "result": None, "plan": None, "trace": trace}
        document = planned.get("document")
        trace.append({"stage": "plan", "status": "retry", "hasDocument": bool(document)})
    if not document:
        return {
            "status": "error",
            "result": None,
            "plan": planned,
            "trace": trace + [{"stage": "plan", "error": "planner asked for clarification", "questions": planned.get("questions")}],
        }

    last_result: dict[str, Any] | None = None
    accepted: dict[str, Any] | None = None
    regression: dict[str, Any] | None = None
    for round_index in range(1, max(1, attempts) + 1):
        result = build_with_fallback(document, exports=exports, build=build)
        codes = [diagnostic.get("code") for diagnostic in result.get("diagnostics") or []]
        trace.append({"stage": "build", "round": round_index, "status": result.get("status"), "codes": codes})
        last_result = result
        if result.get("status") == "ok":
            current = snapshot(result)
            if accepted is not None:
                regression = compare_invariants(accepted, current)
                trace.append(
                    {
                        "stage": "regression",
                        "round": round_index,
                        "status": regression["status"],
                        "summary": regression["summary"],
                    }
                )
                if regression["status"] == "changed":
                    result.setdefault("warnings", [])
                    result["warnings"] = list(result["warnings"]) + [regression["summary"]]
            accepted = current
        failed_checks = _failing_checks(result)
        if result.get("status") == "ok" and not failed_checks:
            return {"status": "ok", "result": result, "plan": planned, "trace": trace, "regression": regression}
        if result.get("status") == "ok" and failed_checks:
            trace[-1]["failedChecks"] = [check.get("operation") for check in failed_checks]
        failure = narrow_diagnostics(result.get("diagnostics") or []) or failed_checks
        if not failure:
            break
        if round_index >= max(1, attempts):
            break
        try:
            repaired = repair(prompt, document=document, diagnostics=failure)
        except ProviderError as error:
            trace.append({"stage": "repair", "round": round_index, "error": str(error)})
            break
        document = repaired.get("document")
        if not document:
            trace.append({"stage": "repair", "round": round_index, "error": "no document returned"})
            break
        planned = repaired

    if last_result is not None and last_result.get("status") == "ok":
        # The geometry built, it just failed its own acceptance checks; return it
        # with the report intact rather than pretending the build never happened.
        return {
            "status": "ok",
            "result": last_result,
            "plan": planned,
            "trace": trace,
            "acceptance": "issues",
            "regression": regression,
        }
    return {"status": "error", "result": last_result, "plan": planned, "trace": trace, "regression": regression}


def _failing_checks(result: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Turn failed acceptance checks into repair diagnostics."""

    report = result.get("dimensionChecks") or {}
    if report.get("status") != "issues":
        return []
    failures = []
    for check in report.get("checks") or []:
        if check.get("status") != "fail":
            continue
        failures.append(
            {
                "code": "ACCEPTANCE_FAILED",
                "featureId": None,
                "operation": check.get("id"),
                "message": f"{check.get('label')}未通过：{check.get('detail')}",
                "suggestion": "按检查指出的尺寸或拓扑问题修改建模参数后重建",
            }
        )
    return failures[:8]
