"""Offline standard-part catalog compiled to ordinary editable feature graphs.

Dimension tables: Gumyr/cq_warehouse, Apache-2.0; see vendor/cq_warehouse/SOURCE.json.
No upstream executable Python is evaluated or downloaded at runtime.
"""
from __future__ import annotations

import csv
import math
from functools import lru_cache
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

from .runtime_paths import asset_root
from .generative_schema import GenericDocument, validate_generic_document

router = APIRouter(prefix="/api/library", tags=["standard parts"])
DATA = asset_root() / "vendor" / "cq_warehouse"
SOURCE = {
    "name": "cq_warehouse", "author": "Gumyr", "license": "Apache-2.0",
    "url": "https://github.com/gumyr/cq_warehouse",
    "commit": "daa46507ecc429c0e2dce11d9d5ffd09b12a42af",
}
FAMILIES = [
    ("iso4017", "六角头全牙螺栓", "螺栓与螺钉", "hex_head_parameters.csv", "hex", ("k", "s", "short", "long")),
    ("iso4762", "内六角圆柱头螺钉", "螺栓与螺钉", "socket_head_cap_parameters.csv", "socket", ("dk", "k", "s", "t", "short", "long")),
    ("iso10642", "内六角沉头螺钉", "螺栓与螺钉", "countersunk_head_parameters.csv", "countersunk", ("a", "dk", "k", "s", "t", "short", "long")),
    ("iso4032", "六角螺母", "螺母", "hex_nut_parameters.csv", "nut", ("m", "s")),
    ("iso4033", "加厚六角螺母", "螺母", "hex_nut_parameters.csv", "nut", ("m", "s")),
    ("iso4035", "薄六角螺母", "螺母", "hex_nut_parameters.csv", "nut", ("m", "s")),
    ("iso7089", "平垫圈", "垫圈", "plain_washer_parameters.csv", "washer", ("d1", "d2", "h")),
    ("iso7091", "粗制平垫圈", "垫圈", "plain_washer_parameters.csv", "washer", ("d1", "d2", "h")),
    ("iso7093", "大平垫圈", "垫圈", "plain_washer_parameters.csv", "washer", ("d1", "d2", "h")),
    ("iso7094", "特大平垫圈", "垫圈", "plain_washer_parameters.csv", "washer", ("d1", "d2", "h")),
    ("din1662", "小六角法兰螺栓", "螺栓与螺钉", "hex_head_with_flange_parameters.csv", "flange_hex", ("c", "dc", "k", "s", "short", "long")),
    ("din1665", "六角法兰螺栓", "螺栓与螺钉", "hex_head_with_flange_parameters.csv", "flange_hex", ("c", "dc", "k", "s", "short", "long")),
    ("iso7380_1", "内六角圆头螺钉", "螺栓与螺钉", "button_head_parameters.csv", "button", ("dk", "dl", "k", "s", "t", "short", "long")),
    ("iso7380_2", "带法兰内六角圆头螺钉", "螺栓与螺钉", "button_head_with_collar_parameters.csv", "collar_button", ("dk", "dl", "dc", "c", "k", "s", "t", "short", "long")),
    ("iso1207", "一字槽圆柱头螺钉", "螺栓与螺钉", "cheese_head_parameters.csv", "slotted", ("dk", "k", "n", "t", "short", "long")),
    ("iso1580", "一字槽盘头螺钉", "螺栓与螺钉", "pan_head_parameters.csv", "slotted", ("dk", "k", "n", "t", "short", "long")),
    ("iso4026", "内六角平端紧定螺钉", "螺栓与螺钉", "setscrew_parameters.csv", "set_screw", ("s", "t", "short", "long")),
    ("din557", "方螺母", "螺母", "square_nut_parameters.csv", "square_nut", ("m", "s")),
    ("din1665_nut", "六角法兰螺母", "螺母", "hex_nut_with_flange_parameters.csv", "flange_nut", ("c", "dc", "m", "s")),
    ("bearing_deep", "深沟球轴承（包络）", "轴承", "single_row_deep_groove_ball_bearing_parameters.csv", "bearing", ("d", "D", "B")),
    ("bearing_capped", "双面防尘深沟球轴承（包络）", "轴承", "single_row_capped_deep_groove_ball_bearing_parameters.csv", "bearing", ("d", "D", "B")),
    ("bearing_angular", "角接触球轴承（包络）", "轴承", "single_row_angular_contact_ball_bearing_parameters.csv", "bearing", ("d", "D", "B")),
    ("bearing_roller", "圆柱滚子轴承（包络）", "轴承", "single_row_cylindrical_roller_bearing_parameters.csv", "bearing", ("d", "D", "B")),
    ("bearing_tapered", "圆锥滚子轴承（包络）", "轴承", "single_row_tapered_roller_bearing_parameters.csv", "bearing", ("d", "D", "T")),
]
SCREW_KINDS = {"hex", "socket", "countersunk", "flange_hex", "button", "collar_button", "slotted", "set_screw"}
NUT_KINDS = {"nut", "square_nut", "flange_nut"}
WARNINGS = ["尺寸来自 cq_warehouse 的开源数据表，部分为极限尺寸；未核对最新标准版本、公差、材料和强度等级，不作为制造认证。",
            "模型保留主要尺寸与结构，省略头部圆角、端部倒角和退刀槽。修改尺寸后需重新核对标准符合性。"]


@lru_cache(maxsize=1)
def catalog() -> dict:
    with (DATA / "nominal_screw_lengths.csv").open(encoding="utf-8-sig", newline="") as stream:
        lengths = {row["Screw_Type"]: [float(v) for v in row["Nominal_Sizes"].split(",")]
                   for row in csv.DictReader(stream) if row["Unit"] == "mm"}
    families = []
    for standard, name, category, filename, kind, required in FAMILIES:
        sizes = []
        with (DATA / filename).open(encoding="utf-8-sig", newline="") as stream:
            for raw in csv.DictReader(stream):
                row = {k.strip(): v.strip() for k, v in raw.items()}
                key = row.get("Size", row.get("", ""))
                if not key.startswith("M"):
                    continue
                prefix = "SKT" if kind == "bearing" else "din1665" if standard == "din1665_nut" else standard
                dimensions = {k: row.get(f"{prefix}:{k}", "") for k in required}
                if not all(dimensions.values()):
                    continue
                # Only finite decimal data, never expressions from a CSV.
                dimensions = {k: float(v) for k, v in dimensions.items()}
                # Two upstream ISO10642 rows list 60 degrees. Do not advertise
                # these as validated 90-degree countersunk variants.
                if kind == "countersunk" and dimensions["a"] != 90:
                    continue
                if not all(math.isfinite(v) and v > 0 for v in dimensions.values()):
                    raise ValueError(f"Invalid vendored dimension table: {filename}/{key}")
                d, *pitch = [float(v) for v in key[1:].split("-")]
                item = {"id": key, "label": key.replace("-", " × "), "diameter": d,
                        "pitch": pitch[0] if pitch and kind != "bearing" else None, "dimensions": dimensions}
                if kind == "bearing":
                    designation = row.get("SKT:Designation", "").strip().lstrip("* ")
                    item["designation"] = designation if designation not in {"", "–", "-"} else ""
                    item["label"] = (item["designation"] + " · " if item["designation"] else "") + key[1:].replace("-", " × ") + " mm"
                if kind in SCREW_KINDS:
                    item["lengths"] = [v for v in lengths[standard] if dimensions["short"] <= v <= dimensions["long"]]
                    if kind == "set_screw":
                        item["lengths"] = [v for v in item["lengths"] if v > dimensions["t"]]
                    if not item["lengths"]:
                        continue
                sizes.append(item)
        sizes.sort(key=lambda item: (item["diameter"], item["pitch"] or 0))
        display = "开源尺寸表" if kind == "bearing" else standard.removesuffix("_nut").upper().replace("ISO", "ISO ").replace("DIN", "DIN ").replace("_", "-")
        if standard == "din1665_nut":
            display = "上游 din1665 表"
        families.append({"id": standard, "standard": display,
                         "name": name, "category": category, "kind": kind, "sizes": sizes,
                         "sourceFile": filename, "hasLength": kind in SCREW_KINDS,
                         "realExternalThread": kind in SCREW_KINDS,
                         "representation": "envelope" if kind == "bearing" else "simplified-internal-thread" if kind in NUT_KINDS else "parametric"})
    return {"source": SOURCE, "families": families, "warnings": WARNINGS,
            "familyCount": len(families), "sizeCount": sum(len(f["sizes"]) for f in families),
            "variantCount": sum(len(s.get("lengths", [None])) for f in families for s in f["sizes"])}


class LibraryPartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    family: str = Field(min_length=1, max_length=40)
    size: str = Field(min_length=1, max_length=40)
    length: float | None = Field(default=None, gt=0, le=2000)
    thread: Literal["simplified", "real"] = "simplified"


class LibraryThreadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document: GenericDocument


def add_library_thread(document: GenericDocument) -> dict:
    """Add geometry to an existing library screw, retaining edits and identity."""
    doc = validate_generic_document(document).model_dump(mode="json")
    nodes = {f["id"]: f for f in doc["features"]}
    shaft = nodes.get("std_shaft")
    headed = "std_head" in nodes and "std_body" in nodes
    set_screw = "std_socket" in nodes and "std_socket_tool" in nodes and "headHeight" not in doc["parameters"]
    if (not shaft or shaft["op"] != "cylinder" or shaft["suppressed"]
            or not (headed or set_screw)
            or "threadPitch" not in doc["parameters"]):
        raise ValueError("当前零件没有可识别的标准件螺杆，请从标准件库选择真实外螺纹。")
    if "std_thread" in nodes or any(f["op"] == "external_thread" for f in doc["features"]):
        raise ValueError("当前零件已有外螺纹特征，请检查是否被抑制或选择了其他零件。")
    for f in doc["features"]:
        f["inputs"] = ["std_thread" if fid == "std_shaft" else fid for fid in f["inputs"]]
    doc["features"].insert(doc["features"].index(shaft) + 1, {
        "id": "std_thread", "op": "external_thread", "label": "真实右旋外螺纹（近似牙型）",
        "inputs": ["std_shaft"], "params": {"diameter": shaft["params"]["diameter"],
            "pitch": "$threadPitch", "length": shaft["params"]["height"], "handedness": "right"},
        "suppressed": False,
    })
    if doc["outputId"] == "std_shaft":
        doc["outputId"] = "std_thread"
    # Validate bounds/turn count before accepting any change to the original.
    if "（简化光杆）" in doc["name"]:
        doc["name"] = doc["name"].replace("（简化光杆）", "（真实牙）")
    elif not doc["name"].endswith("（真实牙）"):
        doc["name"] = doc["name"][:154] + "（真实牙）"
    validated = validate_generic_document(doc)
    return {"status": "ok", "document": validated.model_dump(mode="json"),
            "warnings": [*WARNINGS, "已在当前螺杆上添加公制 60° 近似真实外螺纹，保留原有尺寸与后续特征。牙型包含在 STEP/STL 中，未包含公差等级和端部收尾。"]}


def plan_library_part(request: LibraryPartRequest) -> dict:
    family = next((f for f in catalog()["families"] if f["id"] == request.family), None)
    if family is None:
        raise ValueError("未找到该标准件系列，请刷新标准件库。")
    size = next((s for s in family["sizes"] if s["id"] == request.size), None)
    if size is None:
        raise ValueError("该系列没有此规格，请从数据表中选择。")
    if family["hasLength"]:
        if request.length not in size["lengths"]:
            raise ValueError("长度不在该规格的开源标准件数据表范围内，请选择列表中的长度。")
    elif request.length is not None or request.thread == "real":
        raise ValueError("该系列没有杆长和真实外螺纹选项；螺母为简化光孔，轴承为装配包络。")

    p, expressions, features = {}, {}, []
    def expr(name, op, *args):
        expressions[name] = {"op": op, "args": list(args)}
        return "$" + name
    def feature(fid, op, label, params=None, inputs=()):
        features.append({"id": fid, "op": op, "label": label, "inputs": list(inputs), "params": params or {}})
        return fid
    def hex_points(parameter, prefix):
        radius = 1 / math.sqrt(3)
        return [[expr(f"{prefix}_{i}_{axis}", "multiply", "$" + parameter, radius * fn(i * math.pi / 3))
                 for axis, fn in enumerate((math.cos, math.sin))] for i in range(6)]

    dims, kind = size["dimensions"], family["kind"]
    warnings = list(WARNINGS)
    if kind == "set_screw":
        p.update(nominalDiameter=size["diameter"], nominalLength=request.length, threadPitch=size["pitch"], socketAcrossFlats=dims["s"], socketDepth=dims["t"])
        output = feature("std_shaft", "cylinder", "紧定螺钉毛坯", {"diameter": "$nominalDiameter", "height": "$nominalLength"})
        if request.thread == "real":
            output = feature("std_thread", "external_thread", "真实右旋外螺纹（近似牙型）", {"diameter": "$nominalDiameter", "pitch": "$threadPitch", "length": "$nominalLength", "handedness": "right"}, [output])
        tool = feature("std_socket_tool", "polygon_extrude", "内六角刀具", {"points": hex_points("socketAcrossFlats", "socket"), "height": expr("socketToolHeight", "add", "$socketDepth", .1), "position": [0, 0, expr("socketStart", "subtract", "$nominalLength", "$socketDepth")]})
        output = feature("std_socket", "cut", "内六角凹槽", inputs=[output, tool])
        warnings.append("紧定螺钉为平端近似模型，省略端部倒角和凹槽底部过渡。" + ("已生成真实外螺纹。" if request.thread == "real" else "当前为光杆，没有螺旋牙。"))
    elif family["hasLength"]:
        p.update(nominalDiameter=size["diameter"], nominalLength=request.length, threadPitch=size["pitch"], headHeight=dims["k"])
        shank_length = expr("shankLength", "subtract", "$nominalLength", "$headHeight") if kind == "countersunk" else "$nominalLength"
        shaft = feature("std_shaft", "cylinder", "螺杆毛坯", {"diameter": "$nominalDiameter", "height": shank_length})
        if request.thread == "real":
            shaft = feature("std_thread", "external_thread", "真实右旋外螺纹（近似牙型）",
                            {"diameter": "$nominalDiameter", "pitch": "$threadPitch", "length": shank_length, "handedness": "right"}, [shaft])
            warnings.append("真实外螺纹采用现有内核的公制 60° 近似牙型，支持 1–64 圈；不包含公差等级和端部收尾。")
        else:
            warnings.append("当前为简化光杆，未生成螺旋牙；可在插入前选择真实外螺纹。")
        if kind in {"hex", "flange_hex"}:
            p["acrossFlats"] = dims["s"]
            head = feature("std_head", "polygon_extrude", "六角头", {"points": hex_points("acrossFlats", "head"), "height": "$headHeight", "position": [0, 0, shank_length]})
        elif kind in {"socket", "slotted"}:
            p["headDiameter"] = dims["dk"]
            head = feature("std_head", "cylinder", "圆柱头", {"diameter": "$headDiameter", "height": "$headHeight", "position": [0, 0, shank_length]})
        elif kind in {"button", "collar_button"}:
            p.update(headDiameter=dims["dk"], headTopDiameter=dims["dl"])
            # Editable sampled rounded silhouette; deliberately not a claim
            # to reproduce the upstream rf arc or manufacturing transitions.
            r = expr("headRadius", "divide", "$headDiameter", 2)
            top = expr("headTopRadius", "divide", "$headTopDiameter", 2)
            delta = expr("headRadiusDelta", "subtract", r, top)
            base = 0
            if kind == "collar_button":
                p["flangeThickness"] = dims["c"]
                base = "$flangeThickness"
            crown = expr("crownHeight", "subtract", "$headHeight", base)
            points = [[0, 0], [r, 0]]
            if base:
                points.append([r, base])
            for i in range(1, 9):
                t = i / 8
                radial = expr(f"crownRadius{i}", "add", top, {"op": "multiply", "args": [delta, math.sqrt(max(0, 1-t*t))]})
                z = expr(f"crownZ{i}", "add", base, {"op": "multiply", "args": [crown, t]})
                points.append([radial, z])
            points.append([0, "$headHeight"])
            head = feature("std_head", "revolve_profile", "圆头近似旋转轮廓", {"points": points, "position": [0, 0, shank_length]})
            warnings.append("圆头使用保留头径、顶径和头高的采样近似轮廓，未复现表中 rf 圆弧及全部过渡。")
        else:
            p["headDiameter"] = dims["dk"]
            if dims["a"] != 90:
                raise ValueError("当前沉头模型仅支持表内 90° 规格。")
            radius = expr("headRadius", "divide", "$headDiameter", 2)
            bottom = expr("headBottomRadius", "subtract", radius, "$headHeight")
            head = feature("std_head", "revolve_profile", "90° 沉头", {"points": [[0, 0], [bottom, 0], [radius, "$headHeight"], [0, "$headHeight"]], "position": [0, 0, shank_length]})
        if kind in {"flange_hex", "collar_button"}:
            p["flangeDiameter"] = dims["dc"]
            p["flangeThickness"] = dims["c"]
            flange = feature("std_flange", "cylinder", "头下法兰", {"diameter": "$flangeDiameter", "height": "$flangeThickness", "position": [0, 0, shank_length]})
            output = feature("std_body", "union", "头杆与法兰合并", inputs=[shaft, head, flange])
        else:
            output = feature("std_body", "union", "头杆合并", inputs=[shaft, head])
        if kind in {"socket", "countersunk", "button", "collar_button"}:
            p.update(socketAcrossFlats=dims["s"], socketDepth=dims["t"])
            top = expr("topHeight", "add", shank_length, "$headHeight")
            z = expr("socketStart", "subtract", top, "$socketDepth")
            depth = expr("socketToolHeight", "add", "$socketDepth", 0.1)
            tool = feature("std_socket_tool", "polygon_extrude", "内六角刀具", {"points": hex_points("socketAcrossFlats", "socket"), "height": depth, "position": [0, 0, z]})
            output = feature("std_socket", "cut", "内六角凹槽", inputs=[output, tool])
        elif kind == "slotted":
            p.update(slotWidth=dims["n"], slotDepth=dims["t"])
            z = expr("slotStart", "subtract", {"op": "add", "args": [shank_length, "$headHeight"]}, "$slotDepth")
            tool = feature("std_slot_tool", "box", "一字槽刀具", {"width": expr("slotToolWidth", "add", "$headDiameter", .2), "depth": "$slotWidth", "height": expr("slotToolHeight", "add", "$slotDepth", .1), "position": [0, 0, z]})
            output = feature("std_slot", "cut", "一字槽", inputs=[output, tool])
    elif kind in NUT_KINDS:
        p.update(nominalDiameter=size["diameter"], thickness=dims["m"], acrossFlats=dims["s"])
        if kind == "square_nut":
            body = feature("std_blank", "box", "方螺母毛坯", {"width": "$acrossFlats", "depth": "$acrossFlats", "height": "$thickness"})
        else:
            body = feature("std_blank", "polygon_extrude", "六角螺母毛坯", {"points": hex_points("acrossFlats", "nut"), "height": "$thickness"})
        if kind == "flange_nut":
            p.update(flangeDiameter=dims["dc"], flangeThickness=dims["c"])
            flange = feature("std_flange", "cylinder", "螺母法兰", {"diameter": "$flangeDiameter", "height": "$flangeThickness"})
            body = feature("std_flanged_blank", "union", "法兰与螺母合并", inputs=[body, flange])
        tool = feature("std_bore_tool", "cylinder", "公称直径光孔刀具", {"diameter": "$nominalDiameter", "height": expr("boreToolHeight", "add", "$thickness", 0.2), "position": [0, 0, -0.1]})
        output = feature("std_bore", "cut", "简化内孔（无内螺纹）", inputs=[body, tool])
        warnings.append("螺母为装配包络模型：内孔按公称直径生成光孔，没有真实内螺纹，不可直接作为攻丝加工孔径。")
    else:
        bearing = kind == "bearing"
        p.update(outerDiameter=dims["D"] if bearing else dims["d2"], innerDiameter=dims["d"] if bearing else dims["d1"], thickness=dims.get("B", dims.get("T")) if bearing else dims["h"])
        body = feature("std_blank", "cylinder", "轴承外包络" if bearing else "垫圈毛坯", {"diameter": "$outerDiameter", "height": "$thickness"})
        tool = feature("std_bore_tool", "cylinder", "轴承安装孔刀具" if bearing else "垫圈通孔刀具", {"diameter": "$innerDiameter", "height": expr("boreToolHeight", "add", "$thickness", 0.2), "position": [0, 0, -0.1]})
        output = feature("std_bore", "cut", "轴承装配包络（不含滚动体）" if bearing else "垫圈通孔", inputs=[body, tool])
        if bearing:
            warnings.append("此轴承仅生成内径、外径和总宽的单实体装配包络，不包含内外圈分体、滚动体、保持架、滚道或真实质量；圆锥轴承亦未复现锥形内部结构，不作运动或载荷分析。型号名称按上游原表展示，未验证厂商授权或等效替换。")
    suffix = f" × {request.length:g}" if request.length is not None else ""
    name = f"{family['standard']} {family['name']} {size['label']}{suffix}"
    if kind in NUT_KINDS:
        name += "（简化光孔）"
    elif family["hasLength"]:
        name += "（真实牙）" if request.thread == "real" else "（简化光杆）"
    doc = validate_generic_document({"schemaVersion": "2.0", "documentId": str(uuid4()), "name": name,
                                    "parameters": p, "parameterExpressions": expressions, "features": features, "outputId": output})
    return {"status": "ok", "document": doc.model_dump(mode="json"), "planningRoute": "offline-standard-library",
            "summary": name, "needsClarification": False, "warnings": warnings, "assumptions": [],
            "libraryPart": {**request.model_dump(), "source": SOURCE, "sourceFile": family["sourceFile"], "dimensions": dims},
            "parameters": [{"field": k, "value": v, "source": "explicit", "unit": "mm"} for k, v in p.items()]}


@router.get("/catalog")
def get_catalog():
    return catalog()


@router.post("/plan")
def post_plan(request: LibraryPartRequest):
    try:
        return plan_library_part(request)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/thread")
def post_thread(request: LibraryThreadRequest):
    try:
        return add_library_thread(request.document)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
