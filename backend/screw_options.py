"""User-selected screw settings compiled to the same editable feature graph."""
from __future__ import annotations

from typing import Literal
from uuid import UUID
import re

from pydantic import BaseModel, ConfigDict, Field

from .generative_planner import PlannerInputError, is_simple_screw_request, plan_generated_part
from .generative_schema import validate_generic_document

COARSE_PITCH = {3: 0.5, 4: 0.7, 5: 0.8, 6: 1, 8: 1.25, 10: 1.5, 12: 1.75, 16: 2, 20: 2.5}


class ScrewOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    mode: Literal["simplified", "real"] = "real"
    diameter: float | None = Field(default=None, ge=1, le=100)
    length: float | None = Field(default=None, ge=1, le=500)
    pitch: float | None = Field(default=None, ge=0.2, le=10)
    threadExtent: Literal["full", "partial"] = "full"
    threadLength: float | None = Field(default=None, ge=0.2, le=500)
    handedness: Literal["right", "left"] = "right"
    profile: Literal["metric60"] = "metric60"
    headDiameter: float | None = Field(default=None, ge=1, le=200)
    headHeight: float | None = Field(default=None, ge=0.5, le=100)


class ScrewPlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str = Field(min_length=1, max_length=12000)
    options: ScrewOptions
    documentId: UUID | None = None


def plan_screw_options(request: ScrewPlanRequest) -> dict:
    options = request.options
    # Only terms represented by the controls may be removed. Other requested
    # features must never disappear when switching into the local option path.
    prompt = re.sub(r"(?:添加|加上|带有|带|生成|真实|简化|无|不带|公制|60[°度]?|全牙|部分牙|左旋|右旋|外螺纹|螺纹)", "", request.prompt).replace("外六角", "六角")
    if not is_simple_screw_request(prompt):
        raise PlannerInputError("螺丝选项仅支持外六角头、公制 60° 单线外螺纹。描述包含其他结构时，请关闭螺丝选项并使用 AI 规划。", field="prompt")
    hints = {field: value for field, value in {
        "screwDiameter": options.diameter, "screwLength": options.length,
        "headDiameter": options.headDiameter, "headHeight": options.headHeight,
    }.items() if value is not None}
    result = plan_generated_part(prompt, hints=hints)
    if not result["document"]:
        return result
    document = result["document"]
    if request.documentId:
        document["documentId"] = str(request.documentId)
    result["planningRoute"] = "user-screw-options"
    if options.mode == "simplified":
        result["screwOptions"] = options.model_dump(mode="json")
        return result
    diameter, length = document["parameters"]["screwDiameter"], document["parameters"]["screwLength"]
    pitch = options.pitch if options.pitch is not None else COARSE_PITCH.get(diameter)
    if pitch is None:
        raise PlannerInputError("自定义直径没有默认粗牙螺距，请填写螺距。", field="options.pitch")
    thread_length = length if options.threadExtent == "full" else options.threadLength
    if thread_length is None:
        raise PlannerInputError("部分牙模式需要填写螺纹长度。", field="options.threadLength")
    if thread_length > length:
        raise PlannerInputError("螺纹长度不能超过头下螺杆长度。", field="options.threadLength")
    document["name"] = "六角头螺丝（真实外螺纹）"
    document["parameters"]["threadPitch"] = pitch
    if options.threadExtent == "full":
        document["parameterExpressions"]["threadLength"] = {"op": "multiply", "args": ["$screwLength", 1]}
    else:
        document["parameters"]["threadLength"] = thread_length
    document["features"][0]["label"] = "螺杆毛坯"
    document["features"].insert(1, {
        "id": "screw_thread", "op": "external_thread", "label": "公制 60° 外螺纹 · " + ("右旋" if options.handedness == "right" else "左旋"),
        "inputs": ["screw_shaft"], "params": {"diameter": "$screwDiameter", "pitch": "$threadPitch", "length": "$threadLength", "handedness": options.handedness}, "suppressed": False,
    })
    document["features"][-1]["inputs"] = ["screw_thread", "screw_head"]
    validated = validate_generic_document(document)
    result["document"] = validated.model_dump(mode="json")
    result["resolvedParameters"] = validated.resolved_parameters()
    result["warnings"] = ["真实螺纹由螺旋扫掠牙型切除生成，包含在 STEP/STL 中；当前为公制 60° 单线近似牙型，未包含配合公差等级、端部倒角、退刀槽或制造认证。"]
    result["parameters"] += [{"field": key, "value": value, "unit": "mm", "source": "user_hint" if explicit else "engineering_assumption", "confidence": 1 if explicit else 0.8, "evidence": "螺丝选项"} for key, value, explicit in [("threadPitch", pitch, options.pitch is not None), ("threadLength", thread_length, options.threadExtent == "partial")]]
    result["assumptions"].append("螺纹从杆端起始，" + ("全牙长度随杆长联动。" if options.threadExtent == "full" else "头下保留未加工光杆。"))
    if options.pitch is None:
        result["assumptions"].append(f"按 M{diameter:g} 常用粗牙取螺距 {pitch:g} mm，可自行修改。")
    result["screwOptions"] = options.model_dump(mode="json")
    result["summary"] = "已生成含真实外螺纹的 4 步建模计划，请核对选项后构建。"
    return result
