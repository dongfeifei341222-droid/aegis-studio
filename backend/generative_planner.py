"""Description and reference-image planning without executable model output.

The local planner creates a v2 feature graph from explicit dimensions.  It also
traces a *front silhouette*, when explicitly requested, into a flat extrusion.
Photographs require a separately configured vision provider; the local path
never silently discards an attached image or invents missing millimetres.
"""

from __future__ import annotations

import base64
import binascii
from collections import deque
from io import BytesIO
import math
import re
from typing import Any, Mapping
from uuid import uuid4

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError


MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000
MAX_IMAGE_SIDE = 4096
MAX_PROMPT_LENGTH = 12000
ALLOWED_IMAGE_TYPES = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}


class PlannerInputError(ValueError):
    def __init__(self, message: str, code: str = "PLANNER_INPUT_INVALID", field: str = "prompt"):
        super().__init__(message)
        self.code, self.field = code, field


def normalize_reference_image(image: Any) -> dict[str, Any] | None:
    """Validate and re-encode an image in memory, stripping all metadata.

    Accept a data URI or {mimeType, dataBase64}; {dataUrl} / {dataUri} wrappers
    are accepted for browser file inputs.  Paths and remote URLs are rejected.
    The returned dataBase64 is for the model provider, not a public response.
    """
    if image is None:
        return None
    if isinstance(image, Mapping):
        if "dataUrl" in image or "dataUri" in image:
            return normalize_reference_image(image.get("dataUrl", image.get("dataUri")))
        mime = image.get("mimeType", image.get("type"))
        encoded = image.get("dataBase64", image.get("base64"))
    elif isinstance(image, str):
        match = re.fullmatch(r"data:([^;,]+);base64,([A-Za-z0-9+/=_-]+)", image)
        if not match:
            raise PlannerInputError("图片必须是 PNG/JPEG/WebP 的 data URI，不能传本地路径或远程网址。", "IMAGE_INVALID", "image")
        mime, encoded = match.groups()
    else:
        raise PlannerInputError("图片必须是 data URI 或带 mimeType/dataBase64 的对象。", "IMAGE_INVALID", "image")
    if mime not in ALLOWED_IMAGE_TYPES:
        raise PlannerInputError("仅支持 PNG、JPEG、WebP 图片。", "IMAGE_TYPE_UNSUPPORTED", "image")
    if not isinstance(encoded, str) or not encoded or len(encoded) > math.ceil(MAX_IMAGE_BYTES / 3) * 4 + 4:
        raise PlannerInputError("图片为空或超过 8 MiB；请先缩小图片。", "IMAGE_TOO_LARGE", "image")
    try:
        data = base64.b64decode(encoded, altchars=b"-_", validate=True)
    except (ValueError, binascii.Error) as error:
        raise PlannerInputError("图片 base64 编码无效。", "IMAGE_INVALID", "image") from error
    if len(data) > MAX_IMAGE_BYTES:
        raise PlannerInputError("图片超过 8 MiB；请先缩小图片。", "IMAGE_TOO_LARGE", "image")
    try:
        with Image.open(BytesIO(data)) as source:
            if source.format != ALLOWED_IMAGE_TYPES[mime]:
                raise PlannerInputError("图片内容与声明的 MIME 类型不一致。", "IMAGE_INVALID", "image")
            width, height = source.size
            if min(width, height) < 8 or max(width, height) > MAX_IMAGE_SIDE or width * height > MAX_IMAGE_PIXELS:
                raise PlannerInputError("图片边长需为 8–4096 像素，总像素不超过 1600 万。", "IMAGE_TOO_LARGE", "image")
            if getattr(source, "n_frames", 1) != 1:
                raise PlannerInputError("请使用静态图片，暂不接受动画图片。", "IMAGE_INVALID", "image")
            source.load()
            oriented = ImageOps.exif_transpose(source)
            clean = Image.new("RGBA" if "A" in oriented.getbands() else "RGB", oriented.size)
            clean.paste(oriented.convert(clean.mode))
            out = BytesIO()
            clean.save(out, format="PNG")
            sanitized = out.getvalue()
            if len(sanitized) > MAX_IMAGE_BYTES:
                raise PlannerInputError("解码后的图片超过 8 MiB；请降低图片分辨率。", "IMAGE_TOO_LARGE", "image")
            import hashlib
            return {
                "mimeType": "image/png", "dataBase64": base64.b64encode(sanitized).decode("ascii"),
                "width": clean.width, "height": clean.height, "bytes": len(sanitized),
                "sha256": hashlib.sha256(sanitized).hexdigest(), "inputMimeType": mime,
            }
    except PlannerInputError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError) as error:
        raise PlannerInputError("图片无法完整解码，请使用有效的 PNG/JPEG/WebP 文件。", "IMAGE_INVALID", "image") from error


def public_image_metadata(image: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if image is None:
        return None
    return {key: image[key] for key in ("mimeType", "width", "height", "bytes", "sha256")}


_NUM = r"(?:\d+(?:\.\d+)?|\.\d+)"
_UNIT = r"\s*(mm|毫米|cm|厘米|m|米)?"
_CN_COUNTS = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "十二": 12, "十六": 16}
_FIELD_PATTERNS: dict[str, tuple[str, ...]] = {
    "screwDiameter": (r"(?:螺杆直径|杆径|公称直径|直径|diameter)\s*[:：=]?\s*[ΦφøØ]?\s*",),
    "screwLength": (r"(?:螺杆长度|杆长|长度|length|长)\s*[:：=]?\s*",),
    "headDiameter": (r"(?:头部外接圆直径|头部直径|头径|head\s*diameter)\s*[:：=]?\s*",),
    "headHeight": (r"(?:头部高度|头高|head\s*height)\s*[:：=]?\s*",),
    "width": (r"(?:底板长(?:度)?|板长|外长|长度|length|长)\s*[:：=]?\s*", r"(?:总宽(?:度)?|轮廓宽(?:度)?|width|宽度)\s*[:：=]?\s*"),
    "depth": (r"(?:底板宽(?:度)?|板宽|外宽|宽度|深度|depth|宽)\s*[:：=]?\s*",),
    "height": (r"(?:总高(?:度)?|轮廓高(?:度)?|外高|高度|height|高)\s*[:：=]?\s*",),
    "thickness": (r"(?:底板厚(?:度)?|板厚|厚度|thickness|厚)\s*[:：=]?\s*",),
    "wallHeight": (r"(?:立板高(?:度)?|竖板高(?:度)?|立壁高(?:度)?|wall\s*height)\s*[:：=]?\s*",),
    "wallThickness": (r"(?:立板厚(?:度)?|竖板厚(?:度)?|壁厚|wall\s*thickness)\s*[:：=]?\s*",),
    "outerDiameter": (r"(?:外径|外直径|盘径|法兰直径|outer\s*diameter|od)\s*[:：=]?\s*[ΦφøØ]?\s*",),
    "innerDiameter": (r"(?:内径|中心孔(?:直径)?|轴孔(?:直径)?|inner\s*diameter|bore|id)\s*[:：=]?\s*[ΦφøØ]?\s*",),
    "diameter": (r"(?:轴径|圆柱直径|shaft\s*diameter|diameter|(?<!孔)直径)\s*[:：=]?\s*[ΦφøØ]?\s*",),
    "holeDiameter": (r"(?:孔径|孔直径|hole\s*diameter)\s*[:：=]?\s*[ΦφøØ]?\s*", r"(?:孔|hole)[^，,;；。\n]{0,8}?(?:直径|diameter|[ΦφøØ])\s*[:：=]?\s*", r"(?:直径|[ΦφøØ])\s*"),
    "pitchDiameter": (r"(?:分度圆(?:直径)?|孔中心圆(?:直径)?|节圆(?:直径)?|孔距圆(?:直径)?|pcd|bolt\s*circle)\s*[:：=]?\s*[ΦφøØ]?\s*",),
    "spacingX": (r"(?:横向孔距|x\s*孔距|孔距x|spacing\s*x)\s*[:：=]?\s*",),
    "spacingY": (r"(?:纵向孔距|y\s*孔距|孔距y|spacing\s*y)\s*[:：=]?\s*",),
    "holeEdgeMargin": (r"(?:孔中心距(?:板)?边|孔距(?:板)?边|距(?:板)?边|edge\s*margin)\s*[:：=]?\s*",),
    "module": (r"(?:模数|module|module\s*m)\s*[:：=]?\s*",),
    "toothCount": (r"(?:齿数|teeth|tooth\s*count)\s*[:：=]?\s*",),
    "pressureAngle": (r"(?:压力角|pressure\s*angle)\s*[:：=]?\s*",),
    "filletRadius": (r"(?:圆角半径|圆角|\bfillet|\br)\s*[:：=]?\s*",),
}


def _mm(value: str, unit: str | None) -> float:
    return float(value) * {"cm": 10, "厘米": 10, "m": 1000, "米": 1000}.get(unit or "mm", 1)


def _read_number(prompt: str, field: str) -> tuple[float, str] | None:
    for prefix in _FIELD_PATTERNS.get(field, ()):
        for match in re.finditer(prefix + "(" + _NUM + ")" + _UNIT, prompt, re.I):
            # A nearby hole diameter must not become the shaft diameter, nor
            # a wall thickness silently become the plate thickness.
            before = prompt[max(0, match.start() - 10):match.start()]
            if field == "screwDiameter" and re.search(r"头部(?:外接圆)?$|头$", before):
                continue
            if field == "diameter" and re.search(r"孔[^，,;；。\n]{0,8}$", before):
                continue
            if field == "thickness" and re.search(r"(?:壁|立板|竖板)$", before):
                continue
            if field == "holeDiameter" and prefix == r"(?:直径|[ΦφøØ])\s*":
                after = prompt[match.end():match.end() + 14]
                if not re.match(r"(?:的)?(?:通)?孔", after.strip()):
                    continue
            return _mm(match.group(1), match.group(2)), match.group(0)
    return None


def _intent(prompt: str, hints: Mapping[str, Any]) -> str | None:
    explicit = hints.get("partType")
    if explicit in {"plate", "shaft", "flange", "enclosure", "bracket", "ring", "gear", "silhouette", "cylinder", "box", "screw"}:
        return str(explicit)
    patterns = (
        ("silhouette", r"轮廓|剪影|正视|silhouette|front\s*view"),
        ("gear", r"齿轮|gear"), ("shaft", r"阶梯轴|传动轴|转轴|轴类|stepped\s*shaft|\bshaft\b"),
        ("flange", r"法兰|flange"), ("bracket", r"支架|角码|l\s*[型形]|bracket"),
        ("enclosure", r"壳体|盒体|外壳|机箱|enclosure|housing"),
        ("ring", r"圆环|圆垫|垫圈|环形|\bring\b|washer"),
        ("plate", r"安装板|底板|平板|连接板|板件|mounting\s*plate|\bplate\b"),
        ("cylinder", r"圆柱|圆棒|cylinder"), ("box", r"长方体|方块|cuboid|\bbox\b"),
        ("screw", r"螺丝|螺钉|螺栓|\bscrews?\b|\bbolts?\b"),
    )
    for name, pattern in patterns:
        if re.search(pattern, prompt, re.I):
            return name
    return None


class _Plan:
    def __init__(self, prompt: str, intent: str | None, hints: Mapping[str, Any], image: Mapping[str, Any] | None):
        self.prompt, self.intent, self.hints = prompt, intent, hints
        self.values: dict[str, float] = {}
        self.expressions: dict[str, dict[str, Any]] = {}
        self.parameters: list[dict[str, Any]] = []
        self.features: list[dict[str, Any]] = []
        self.questions: list[dict[str, Any]] = []
        self.warnings: list[str] = []
        self.assumptions: list[str] = []
        self.image = image
        self.image_evidence = public_image_metadata(image)

    def value(self, field: str, *, required: bool = True, label: str | None = None, minimum: float = 0.1, maximum: float = 2000) -> float | None:
        if field in self.values:
            return self.values[field]
        if field in self.hints:
            value = self.hints[field]
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
                raise PlannerInputError(f"{field} 必须是有限数值。", field=f"hints.{field}")
            found = float(value), "user_hint", 1.0, "已确认尺寸"
        else:
            read = _read_number(self.prompt, field)
            found = (*read[:1], "description", 0.98, read[1]) if read else None
        if found is None:
            if required:
                self.ask(field, f"请提供{label or field}（mm）。", "缺少制造尺寸")
            return None
        value, source, confidence, evidence = found
        if value < minimum or value > maximum:
            self.ask(field, f"{label or field}需要在 {minimum:g}–{maximum:g} 范围内，请修正。", "数值超出支持范围")
            return None
        return self.record(field, value, source, confidence, evidence)

    def record(self, field: str, value: float, source: str, confidence: float, evidence: str) -> float:
        if field not in self.values:
            self.values[field] = value
            self.parameters.append({"field": field, "value": value, "unit": "mm" if field not in {"holeCount", "toothCount", "pressureAngle"} else ("deg" if field == "pressureAngle" else "count"), "source": source, "confidence": confidence, "evidence": evidence})
        return self.values[field]

    def derive(self, field: str, value: float, op: str, args: list[Any], evidence: str) -> float:
        self.expressions[field] = {"op": op, "args": args}
        return self.record(field,value,"derived",1.0,evidence)

    def ask(self, field: str, question: str, reason: str) -> None:
        if not any(item["field"] == field for item in self.questions):
            self.questions.append({"field": field, "question": question, "unit": "mm", "reason": reason})

    def node(self, identifier: str, op: str, params: dict[str, Any], inputs: list[str] | None = None, label: str | None = None) -> str:
        self.features.append({"id": identifier, "op": op, "label": label or identifier, "inputs": inputs or [], "params": params, "suppressed": False})
        return identifier

    def ref(self, field: str) -> str:
        return "$" + field

    def result(self, output: str | None = None) -> dict[str, Any]:
        document = None
        resolved = {}
        readonly = ["width","height"] if self.intent == "silhouette" else ["module","toothCount","pressureAngle","outerDiameter"] if self.intent == "gear" else []
        if output and not self.questions:
            names = {"screw":"六角头螺丝（无真实螺纹）", "plate":"安装板", "shaft":"阶梯轴", "flange":"法兰", "enclosure":"开口壳体", "bracket":"L 型支架", "ring":"圆环", "gear":"直齿轮", "silhouette":"图片轮廓零件", "cylinder":"圆柱", "box":"长方体"}
            document = {"schemaVersion": "2.0", "documentId": str(uuid4()), "name": names.get(self.intent,self.intent or "生成零件"), "units": "mm", "coordinateSystem": "RH_Z_UP", "tolerance": 0.01, "parameters": {key:value for key,value in self.values.items() if key not in self.expressions}, "parameterExpressions":self.expressions, "readOnlyParameters":readonly, "features": self.features, "outputId": output}
            # Validate the same contract used by the executor, when installed.
            # No Python, expressions, scripts, selectors from an LLM execute.
            from backend.generative_schema import GenericDocument
            validated = GenericDocument.model_validate(document)
            resolved = validated.resolved_parameters()
            document = validated.model_dump(mode="json")
        return {"provider": "local", "intent": self.intent, "document": document, "resolvedParameters":resolved,
                "parameters": self.parameters, "missingDimensions": self.questions,
                "questions": self.questions, "needsClarification": bool(self.questions) or document is None,
                "imageEvidence": self.image_evidence, "assumptions": self.assumptions,
                "warnings": self.warnings, "readOnlyParameters": readonly, "summary": "请补充已列出的信息后继续生成。" if document is None else f"已生成包含 {len(self.features)} 个实际几何特征的建模计划。"}


def _tuple_dimensions(plan: _Plan, fields: tuple[str, ...]) -> None:
    pattern = r"(" + _NUM + r")\s*[x×*＊]\s*(" + _NUM + r")\s*[x×*＊]\s*(" + _NUM + r")" + _UNIT
    match = re.search(pattern, plan.prompt, re.I)
    if match:
        for field, number in zip(fields, match.groups()[:3]):
            if field not in plan.hints and _read_number(plan.prompt, field) is None:
                plan.record(field, _mm(number, match.group(4)), "description", 0.93, match.group(0))
        plan.assumptions.append("三维尺寸顺序为长 × 宽 × 厚（长方体/壳体为长 × 宽 × 高），单位未注明时为 mm。")


def _holes(plan: _Plan, base: str, height: float, kind: str) -> str:
    hole_prompt = re.sub(r"(?:中心孔|轴孔|内孔)\s*(?:径|直径)?\s*[:：=]?\s*[ΦφøØ]?\s*" + _NUM + _UNIT, "", plan.prompt, flags=re.I)
    hole_prompt = re.sub(r"(?:中心|中央)\s*(?:孔|通孔|直径)?\s*[ΦφøØ]?\s*" + _NUM + _UNIT + r"\s*(?:的)?\s*(?:通)?孔", "", hole_prompt, flags=re.I)
    match = re.search(r"(\d+|十二|十六|[一二两三四五六七八九十])\s*(?:个|处)?\s*(?:均布|安装|螺栓|通)?\s*(?:孔|holes?)", hole_prompt, re.I)
    if not match:
        match = re.search(r"(\d+|十二|十六|[一二两三四五六七八九十])\s*(?:个|处)[^。；;，,\n]{0,30}?(?:通)?孔", hole_prompt, re.I)
    corners = bool(re.search(r"四角.{0,30}?(?:孔|holes?)", hole_prompt, re.I))
    requested = corners or match is not None or "holeCount" in plan.hints or bool(re.search(r"(?:孔径|孔直径|螺栓孔|安装孔|打孔|开孔|holes?)", hole_prompt, re.I))
    if not requested:
        return base
    count = plan.hints.get("holeCount") if "holeCount" in plan.hints else (4 if corners else int(match.group(1)) if match and match.group(1).isdigit() else _CN_COUNTS.get(match.group(1), 0) if match else None)
    if count is None:
        plan.ask("holeCount", "需要几个安装孔？", "孔数未说明")
        return base
    if isinstance(count, bool) or not isinstance(count, (int, float)) or not math.isfinite(count) or int(count) != count or not 1 <= count <= 32:
        plan.ask("holeCount", "安装孔数需为 1–32 的整数。", "孔数超出支持范围")
        return base
    count = int(plan.record("holeCount", float(count), "user_hint" if "holeCount" in plan.hints else "description", 1.0, match.group(0) if match else "已确认孔数"))
    if "holeDiameter" not in plan.hints:
        read = _read_number(hole_prompt, "holeDiameter")
        if read:
            plan.record("holeDiameter", read[0], "description", 0.98, read[1])
    diameter = plan.value("holeDiameter", label="安装孔直径")
    if diameter is None:
        return base
    height_field = "height" if kind in {"box","enclosure","cylinder"} else "thickness"
    cut_height = plan.derive("holeCutHeight", height + 2, "add", [plan.ref(height_field),2], "孔刀具穿透零件，额外各 1 mm")
    if kind in {"flange", "ring", "gear"} or re.search(r"圆周|均布|环形分布|circular|bolt\s*circle", plan.prompt, re.I):
        pitch = plan.value("pitchDiameter", label="孔中心圆直径")
        if pitch is None:
            return base
        if "outerDiameter" in plan.values and pitch + diameter >= plan.values["outerDiameter"]:
            plan.ask("pitchDiameter", "孔中心圆与孔径超出外圆，请减小孔中心圆或孔径。", "孔超出零件外边界")
            return base
        if "innerDiameter" in plan.values and pitch - diameter <= plan.values["innerDiameter"]:
            plan.ask("pitchDiameter", "安装孔与中心孔相交，请增大孔中心圆直径。", "孔与中心孔相交")
            return base
        if count > 1 and pitch * math.sin(math.pi / count) <= diameter:
            plan.ask("holeDiameter", "相邻安装孔相交，请减小孔径或孔数。", "相邻孔重叠")
            return base
        plan.derive("holeCenterX", pitch / 2, "divide", ["$pitchDiameter",2], "孔中心圆直径的一半")
        tool = plan.node("hole_seed", "cylinder", {"diameter": "$holeDiameter", "height": "$holeCutHeight", "position": ["$holeCenterX", 0, -1]}, label="安装孔刀具")
        if count > 1:
            tool = plan.node("hole_pattern", "circular_pattern", {"count": "$holeCount", "axis": "Z", "center": [0, 0, 0]}, [tool], "孔刀具圆周阵列")
    elif count == 1:
        tool = plan.node("hole_seed", "cylinder", {"diameter": "$holeDiameter", "height": "$holeCutHeight", "position": [0, 0, -1]}, label="中心安装孔刀具")
        plan.assumptions.append("单个安装孔位于零件 XY 中心。")
    elif count in {2, 4}:
        sx = plan.value("spacingX", required=False)
        sy = plan.value("spacingY", required=False) if count == 4 else 0
        edge = plan.value("holeEdgeMargin", required=False)
        if edge is not None and "width" in plan.values:
            sx = sx if sx is not None else plan.derive("spacingX", plan.values["width"] - 2 * edge, "subtract", ["$width",{"op":"multiply","args":[2,"$holeEdgeMargin"]}], "外宽减去两侧孔中心边距")
            if count == 4 and "depth" in plan.values:
                sy = sy if sy is not None else plan.derive("spacingY", plan.values["depth"] - 2 * edge, "subtract", ["$depth",{"op":"multiply","args":[2,"$holeEdgeMargin"]}], "外深减去两侧孔中心边距")
            plan.assumptions.append("距边尺寸解释为孔中心到外边的距离。")
        if sx is None:
            plan.ask("spacingX", "请提供横向孔中心距，或孔中心距边距离。", "孔位置未说明")
        if count == 4 and sy is None:
            plan.ask("spacingY", "请提供纵向孔中心距，或孔中心距边距离。", "孔位置未说明")
        if sx is None or sy is None:
            return base
        if sx <= 0 or (count == 4 and sy <= 0) or sx <= diameter or (count == 4 and sy <= diameter):
            plan.ask("spacingX", "孔中心距需为正数且大于孔径。", "孔重叠或孔距无效")
            return base
        if ("width" in plan.values and sx + diameter >= plan.values["width"]) or (count == 4 and "depth" in plan.values and sy + diameter >= plan.values["depth"]):
            plan.ask("spacingX", "安装孔超出板件边界，请修正孔距或孔径。", "孔超出零件外边界")
            return base
        if kind == "bracket" and sx + diameter + 2 * plan.values["wallThickness"] >= plan.values["width"]:
            plan.ask("spacingX", "左侧安装孔进入立板，请减小横向孔距或移动孔位置。", "安装孔与立板相交")
            return base
        tools = []
        for i, (x, y) in enumerate([(-sx / 2, -sy / 2), (sx / 2, -sy / 2)] + ([(-sx / 2, sy / 2), (sx / 2, sy / 2)] if count == 4 else []), 1):
            plan.derive(f"hole{i}X", x, "multiply", [-0.5 if x < 0 else 0.5,"$spacingX"], "对称孔中心 X 坐标")
            if count == 4:
                plan.derive(f"hole{i}Y", y, "multiply", [-0.5 if y < 0 else 0.5,"$spacingY"], "对称孔中心 Y 坐标")
            else:
                plan.record(f"hole{i}Y",y,"derived",1.0,"两孔的 Y 坐标为 0")
            tools.append(plan.node(f"hole_{i}", "cylinder", {"diameter": "$holeDiameter", "height": "$holeCutHeight", "position": [f"$hole{i}X", f"$hole{i}Y", -1]}, label=f"安装孔刀具 {i}"))
        tool = plan.node("hole_tools", "union", {}, tools, "安装孔刀具组合")
    else:
        plan.ask("holePattern", "请说明孔排列方式；当前本地解析支持 2/4 孔矩形阵列或任意孔数圆周阵列。", "孔布局不明确")
        return base
    return plan.node("drilled_part", "cut", {}, [base, tool], "安装孔切除")


def _plate_additions(plan: _Plan, base: str, height: float, width: float, depth: float) -> str:
    """Compose explicitly central bosses and bores; positions are never guessed."""
    bore_match = re.search(r"(?:中央|中心)(?:孔|通孔)?\s*(?:直径)?\s*[ΦφøØ]?\s*(" + _NUM + ")" + _UNIT + r"\s*(?:的)?\s*(?:通)?孔", plan.prompt, re.I)
    if bore_match is None:
        bore_match = re.search(r"(?:中央孔|中心孔)\s*(?:直径|孔径)?\s*[ΦφøØ]?\s*(" + _NUM + ")" + _UNIT, plan.prompt, re.I)
    bore = plan.hints.get("centralBoreDiameter")
    if bore is None and bore_match:
        bore = _mm(bore_match.group(1), bore_match.group(2))
    if bore is None and re.search(r"(?:中央|中心)(?:通)?孔",plan.prompt,re.I):
        plan.ask("centralBoreDiameter","请提供中央通孔直径（mm）。","中央孔尺寸缺失")
    boss_requested = bool(re.search(r"凸台|boss", plan.prompt, re.I))
    if boss_requested:
        section = re.search(r"(?:顶面|上表面|顶部|中央增加|中心增加|中央有|中心有|中央圆柱|中心圆柱)[^。；;\n]{0,180}", plan.prompt, re.I)
        text = section.group(0) if section else ""
        dmatch = re.search(r"(?:直径|[ΦφøØ])\s*(" + _NUM + ")" + _UNIT, text, re.I)
        hmatch = re.search(r"高(?:度)?\s*[:：=]?\s*(" + _NUM + ")" + _UNIT, text, re.I)
        diameter = plan.hints.get("bossDiameter")
        boss_height = plan.hints.get("bossHeight")
        if diameter is None and dmatch:
            diameter = _mm(dmatch.group(1), dmatch.group(2))
        if boss_height is None and hmatch:
            boss_height = _mm(hmatch.group(1), hmatch.group(2))
        central = bool(re.search(r"(?:中央|中心)", text))
        if not central:
            plan.ask("bossPosition", "请明确凸台位于顶面中央；其他位置需提供模型规划服务。", "凸台位置未说明")
        if diameter is None:
            plan.ask("bossDiameter", "请提供顶面中央圆柱凸台的直径（mm）。", "凸台尺寸缺失")
        if boss_height is None:
            plan.ask("bossHeight", "请提供凸台从底板顶面算起的高度（mm）。", "凸台尺寸缺失")
        if diameter is None or boss_height is None or not central:
            return base
        if not 0.1 <= diameter < min(width, depth) or not 0.1 <= boss_height <= 2000 - height:
            plan.ask("bossDiameter", "凸台直径需小于底板最短边，总高度不超过 2000 mm。", "凸台尺寸越界")
            return base
        plan.record("bossDiameter", float(diameter), "user_hint" if "bossDiameter" in plan.hints else "description", 0.98, dmatch.group(0) if dmatch else "已确认凸台直径")
        plan.record("bossHeight", float(boss_height), "user_hint" if "bossHeight" in plan.hints else "description", 0.98, hmatch.group(0) if hmatch else "已确认凸台高度")
        boss = plan.node("central_boss", "cylinder", {"diameter":"$bossDiameter","height":"$bossHeight","position":[0,0,"$thickness"]},label="顶面中央圆柱凸台")
        base = plan.node("boss_union", "union", {}, [base,boss],"底板与中央凸台融合")
        plan.assumptions.append("圆柱凸台以底板顶面为起点，轴线穿过底板 XY 中心。")
        if bore is not None and not re.search(r"孔贯穿凸台|孔贯穿.{0,8}凸台|through.{0,20}boss", plan.prompt,re.I):
            plan.ask("centralBoreExtent", "中央孔需要贯穿底板和凸台吗？请在描述中写明“中央孔贯穿凸台”。", "中央孔深度未明确")
            return base
        height += boss_height
    if bore is not None:
        if not 0.1 <= bore < min(width,depth) or (boss_requested and "bossDiameter" in plan.values and bore >= plan.values["bossDiameter"]):
            plan.ask("centralBoreDiameter", "中央孔径应小于底板最短边和凸台直径。", "中央孔越界")
            return base
        plan.record("centralBoreDiameter",float(bore),"user_hint" if "centralBoreDiameter" in plan.hints else "description",0.98,bore_match.group(0) if bore_match else "已确认中央孔径")
        plan.derive("centralBoreCutHeight",height+2,"add",["$thickness","$bossHeight",2] if boss_requested else ["$thickness",2],"中央通孔贯穿底板及凸台")
        tool = plan.node("central_bore_tool","cylinder",{"diameter":"$centralBoreDiameter","height":"$centralBoreCutHeight","position":[0,0,-1]},label="中央通孔刀具")
        base = plan.node("central_bore","cut",{},[base,tool],"中央通孔切除")
    return base


def is_simple_screw_request(prompt: Any, image: Any = None, hints: Any = None) -> bool:
    """Only fast-route fully understood requests; extra geometry stays with AI."""
    if image is not None or not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT_LENGTH:
        return False
    if _intent(prompt, {}) != "screw":
        return False
    if hints and (not isinstance(hints, Mapping) or set(hints) - {"screwDiameter", "screwLength", "headDiameter", "headHeight"}):
        return False
    remaining = re.sub(r"\bM\s*" + _NUM + r"(?:\s*[×x*]\s*" + _NUM + r")?", "", prompt, flags=re.I)
    for field in ("screwDiameter", "screwLength", "headDiameter", "headHeight"):
        for prefix in _FIELD_PATTERNS[field]:
            remaining = re.sub(prefix + _NUM + _UNIT, "", remaining, flags=re.I)
    remaining = re.sub(r"帮我|给我|请|生成|创建|制作|做|一个|一颗|一根|个|颗|根|的|六角头|六角|螺丝|螺钉|螺栓|\b(?:make|create|generate|me|a|an|hex|hexagonal|head|screws?|bolts?)\b", "", remaining, flags=re.I)
    return not re.sub(r"[\s，,。.;；:：!?！？、()（）]", "", remaining)


def _screw_plan(plan: _Plan) -> str | None:
    if re.search(r"内六角|十字|一字|沉头|盘头|圆头|自攻|孔|槽|pitch|socket|phillips|countersunk", plan.prompt, re.I):
        plan.ask("screwDetails", "本地快速生成支持外六角头及光杆；当前头型或附加结构需要 AI 规划和尺寸定义。", "不能静默忽略头型或附加结构")
        return None
    designation = re.search(r"\bM\s*(" + _NUM + r")(?:\s*[×x*]\s*(" + _NUM + r"))?", plan.prompt, re.I)
    parsed = {}
    if designation:
        parsed["screwDiameter"] = float(designation.group(1))
        if designation.group(2):
            parsed["screwLength"] = float(designation.group(2))

    def dimension(field: str, default: float, label: str) -> float | None:
        if field not in plan.hints and field in parsed and _read_number(plan.prompt, field) is None:
            value = parsed[field]
            if not 0.1 <= value <= 2000:
                plan.ask(field, f"{label}需要在 0.1–2000 mm 内。", "尺寸超出范围")
                return None
            return plan.record(field, value, "description", 0.98, designation.group(0))
        if field in plan.hints or _read_number(plan.prompt, field) is not None:
            return plan.value(field, label=label)
        plan.assumptions.append(f"未指定{label}，暂用 {default:g} mm；可在参数面板修改。")
        return plan.record(field, default, "engineering_assumption", 0.5, "明确标注的初始尺寸，需用户检查")

    diameter = dimension("screwDiameter", 8, "螺杆公称直径")
    length = dimension("screwLength", 40, "头下螺杆长度")
    if diameter is None or length is None:
        return None
    head_diameter = dimension("headDiameter", diameter * 1.9, "六角头外接圆直径")
    head_height = dimension("headHeight", diameter * 0.65, "螺丝头高度")
    if head_diameter is None or head_height is None:
        return None
    if head_diameter * math.cos(math.pi / 6) <= diameter:
        plan.ask("headDiameter", "六角头对边宽需大于螺杆直径，请增大头部外接圆直径。", "螺丝头尺寸不合理")
        return None
    if length + head_height > 2000:
        plan.ask("screwLength", "螺杆长度加头高不能超过 2000 mm。", "总长度超出支持范围")
        return None
    points = []
    for i in range(6):
        point = []
        for axis, factor in (("X", math.cos(i * math.pi / 3) / 2), ("Y", math.sin(i * math.pi / 3) / 2)):
            if abs(factor) < 1e-10:
                point.append(0)
            else:
                name = f"head{i}{axis}"
                plan.derive(name, head_diameter * factor, "multiply", ["$headDiameter", factor], "六角头顶点随头径重算")
                point.append(plan.ref(name))
        points.append(point)
    shaft = plan.node("screw_shaft", "cylinder", {"diameter": "$screwDiameter", "height": "$screwLength"}, label="螺杆（无真实螺纹）")
    head = plan.node("screw_head", "polygon_extrude", {"points": points, "height": "$headHeight", "position": [0, 0, "$screwLength"]}, label="六角螺丝头")
    plan.assumptions.append("未指定头型时采用外六角头；长度从头下计算，头部比例为初始建模值，未按紧固件标准认证。")
    plan.warnings.append("当前为无真实螺纹的简化模型，仅包含螺杆和六角头；不能作为已完成螺纹的制造文件。")
    return plan.node("screw_union", "union", {}, [shaft, head], "头杆融合为单一实体")


def _solid_plan(plan: _Plan) -> str | None:
    kind = plan.intent
    if kind == "screw":
        return _screw_plan(plan)
    if kind in {"plate", "box", "enclosure", "bracket"}:
        _tuple_dimensions(plan, ("width", "depth", "height" if kind in {"box", "enclosure"} else "thickness"))
        width = plan.value("width", label="长度/总宽")
        depth = plan.value("depth", label="宽度/深度")
        vertical = "height" if kind in {"box", "enclosure"} else "thickness"
        height = plan.value(vertical, label="高度" if vertical == "height" else "板厚")
        if None in (width, depth, height):
            return None
        base = plan.node("base", "box", {"width": "$width", "depth": "$depth", "height": plan.ref(vertical)}, label="描述尺寸生成的基础实体")
        if kind == "plate":
            base = _plate_additions(plan, base, height, width, depth)
        if kind == "enclosure":
            wall = plan.value("wallThickness", label="壳体壁厚", minimum=2)
            if wall is None:
                return None
            if 2 * wall >= min(width, depth) or wall >= height:
                plan.ask("wallThickness", "壁厚无法留下内腔，请减小壁厚。", "内腔尺寸非正")
                return None
            if not re.search(r"开口|顶部敞开|无盖|open\s*top", plan.prompt, re.I):
                plan.ask("openFace", "壳体需要哪一面开口？本地解析目前支持顶部开口壳体，请在描述中写明顶部开口。", "壳体开口未说明")
                return None
            base = plan.node("hollow", "shell", {"thickness": "$wallThickness", "openFace": "top"}, [base], "顶部开口内腔")
        elif kind == "bracket":
            wall_height = plan.value("wallHeight", label="立板高度")
            wall = plan.value("wallThickness", required=False, label="立板厚度")
            if wall is None and re.search(r"等厚|同厚|equal\s*thickness", plan.prompt, re.I):
                wall = plan.derive("wallThickness", height, "multiply", ["$thickness",1], "用户指定底板和立板等厚")
            if wall is None:
                plan.ask("wallThickness", "请提供立板厚度，或说明底板和立板等厚。", "立板厚度未说明")
            if wall_height is None or wall is None:
                return None
            if wall >= width:
                plan.ask("wallThickness", "立板厚度应小于底板长度。", "立板范围无效")
                return None
            plan.derive("wallPositionX", -width / 2 + wall / 2, "add", [{"op":"multiply","args":[-0.5,"$width"]},{"op":"multiply","args":[0.5,"$wallThickness"]}], "立板在底板左端")
            upright = plan.node("upright", "box", {"width": "$wallThickness", "depth": "$depth", "height": "$wallHeight", "position": ["$wallPositionX", 0, "$thickness"]}, label="立板实体")
            base = plan.node("bracket_union", "union", {}, [base, upright], "底板与立板融合")
            plan.assumptions.append("立板位于底板左端；立板高度从底板上表面算起。")
        base = _holes(plan, base, height, kind)
        radius = plan.value("filletRadius", required=False, minimum=0)
        if radius:
            if radius >= min(width, depth) / 2:
                plan.ask("filletRadius", "圆角半径应小于板件最短边的一半。", "圆角范围无效")
                return None
            base = plan.node("edge_fillet", "fillet", {"radius": "$filletRadius", "selector": "vertical"}, [base], "竖向棱边圆角")
        return base
    if kind in {"flange", "ring", "cylinder"}:
        diameter_key = "diameter" if kind == "cylinder" else "outerDiameter"
        diameter = plan.value(diameter_key, required=False)
        if diameter is None and diameter_key == "outerDiameter":
            read = _read_number(plan.prompt, "diameter")
            if read:
                diameter = plan.record("outerDiameter", read[0], "description", 0.95, read[1])
        if diameter is None:
            plan.ask(diameter_key, "请提供外径（mm）。", "外径未说明")
        height = plan.value("thickness" if kind != "cylinder" else "height", label="厚度" if kind != "cylinder" else "圆柱高度")
        inner = plan.value("innerDiameter", required=kind == "ring", label="内径")
        if None in (diameter, height):
            return None
        if inner is not None and inner >= diameter:
            plan.ask("innerDiameter", "内径应小于外径。", "内孔范围无效")
            return None
        base = plan.node("base", "cylinder", {"diameter": plan.ref(diameter_key), "height": "$thickness" if kind != "cylinder" else "$height"}, label="外圆实体")
        if inner is not None:
            plan.derive("boreCutHeight", height + 2, "add", ["$height" if kind == "cylinder" else "$thickness",2], "中心孔穿透实体")
            bore = plan.node("bore_tool", "cylinder", {"diameter": "$innerDiameter", "height": "$boreCutHeight", "position": [0, 0, -1]}, label="中心孔刀具")
            base = plan.node("bore", "cut", {}, [base, bore], "中心孔切除")
        return _holes(plan, base, height, kind)
    if kind == "shaft":
        segments = re.findall(r"(?:直径|轴径|[ΦφøØ])\s*(" + _NUM + r")" + _UNIT + r"\s*(?:[,，、]\s*)?(?:长(?:度)?|length|[x×])\s*(" + _NUM + ")" + _UNIT, plan.prompt, re.I)
        if not segments:
            diameter = plan.value("diameter", label="轴径")
            length = plan.value("width", label="轴长")
            if diameter is None or length is None:
                return None
            plan.derive("shaftLength", length, "multiply", ["$width",1], "轴长")
            return plan.node("shaft", "cylinder", {"diameter": "$diameter", "height": "$shaftLength"}, label="圆轴实体")
        if len(segments) > 16:
            plan.ask("segments", "阶梯轴最多支持 16 段，请减少分段。", "分段过多")
            return None
        points: list[list[float | str]] = [[0, 0]]
        z = 0.0
        for i, (d, dunit, length, lunit) in enumerate(segments, 1):
            diameter, height = _mm(d, dunit), _mm(length, lunit)
            if min(diameter, height) < 0.1 or max(diameter, height) > 2000 or z + height > 2000:
                plan.ask("segments", "阶梯轴各段尺寸应为 0.1–2000 mm，总长不超过 2000 mm。", "轴尺寸越界")
                return None
            plan.record(f"segment{i}Diameter", diameter, "description", 0.98, f"第 {i} 段轴径")
            plan.record(f"segment{i}Length", height, "description", 0.98, f"第 {i} 段轴长")
            radius = plan.derive(f"segment{i}Radius", diameter / 2, "divide", [f"$segment{i}Diameter",2], "直径的一半")
            start = plan.derive(f"segment{i}StartZ", z, "multiply", [f"$segment{i-1}EndZ",1] if i>1 else [0,1], "前面所有段长度之和")
            z += height
            end = plan.derive(f"segment{i}EndZ", z, "add", [f"$segment{i}StartZ",f"$segment{i}Length"], "本段终点")
            points.extend([[f"$segment{i}Radius", f"$segment{i}StartZ"], [f"$segment{i}Radius", f"$segment{i}EndZ"]])
        points.append([0, f"$segment{len(segments)}EndZ"])
        plan.assumptions.append("各轴段沿 Z 正向按描述顺序排列；分段交界为直角。")
        return plan.node("turned_shaft", "revolve_profile", {"points": points}, label="描述各段生成的旋转轮廓")
    if kind == "gear":
        if re.search(r"斜齿|锥齿|内齿|helical|bevel|internal", plan.prompt, re.I):
            plan.ask("gearType", "本地几何规划只支持直齿外齿轮；斜齿、锥齿与内齿需配置模型规划服务并验证齿形。", "齿轮类型暂不支持")
            return None
        module = plan.value("module", label="模数", minimum=0.1, maximum=50)
        teeth = plan.value("toothCount", label="齿数", minimum=18, maximum=36)
        thickness = plan.value("thickness", label="齿轮厚度")
        pressure = plan.value("pressureAngle", required=False, minimum=15, maximum=30)
        inner = plan.value("innerDiameter", required=False)
        if pressure is None:
            pressure = plan.record("pressureAngle", 20, "engineering_assumption", 0.75, "标准 20° 压力角，需要用户确认")
            plan.assumptions.append("采用 20° 压力角、标准全齿高，无变位和侧隙。")
        if None in (module, teeth, thickness):
            return None
        if teeth != int(teeth):
            plan.ask("toothCount", "齿数需为整数。", "齿数无效")
            return None
        rp, rb, ra, rf = module * teeth / 2, module * teeth / 2 * math.cos(math.radians(pressure)), module * (teeth / 2 + 1), module * (teeth / 2 - 1.25)
        if inner is not None and inner >= rf * 2:
            plan.ask("innerDiameter", "中心孔应小于齿根圆直径。", "中心孔侵入齿根")
            return None
        inv_pitch = math.tan(math.radians(pressure)) - math.radians(pressure)
        half = math.pi / (2 * teeth)
        radii = np.linspace(max(rb, rf), ra, 5)
        offsets = [half + inv_pitch - (math.tan(math.acos(rb / radius)) - math.acos(rb / radius)) for radius in radii]
        points = []
        for i in range(int(teeth)):
            center = 2 * math.pi * i / teeth
            polar = [(rf, center - offsets[0])]
            polar += [(float(radius), center - offset) for radius, offset in zip(radii, offsets)]
            polar += [(float(radius), center + offset) for radius, offset in zip(reversed(radii), reversed(offsets))]
            polar += [(rf, center + offsets[0]), (rf, center + math.pi / teeth)]
            points.extend([[radius * math.cos(angle), radius * math.sin(angle)] for radius, angle in polar])
        plan.record("outerDiameter", ra * 2, "derived", 1.0, "模数 × (齿数 + 2)")
        base = plan.node("gear_profile", "polygon_extrude", {"points": points, "height": "$thickness"}, label="渐开线采样轮廓拉伸")
        plan.warnings.append("齿轮轮廓为渐开线离散近似，齿根连接未经刀具包络求解；侧隙、啮合干涉、强度及制造公差未验收，不能直接作为生产齿轮放行。")
        if inner is not None:
            plan.derive("boreCutHeight", thickness + 2, "add", ["$thickness",2], "中心孔穿透齿轮")
            tool = plan.node("bore_tool", "cylinder", {"diameter": "$innerDiameter", "height": "$boreCutHeight", "position": [0, 0, -1]}, label="齿轮中心孔刀具")
            base = plan.node("bore", "cut", {}, [base, tool], "齿轮中心孔")
        return base
    return None


def _polygon_area(points: list[tuple[float, float]]) -> float:
    return sum(x * yy - xx * y for (x, y), (xx, yy) in zip(points, points[1:] + points[:1])) / 2


def _simplify_line(points: list[tuple[float, float]], tolerance: float) -> list[tuple[float, float]]:
    if len(points) <= 2:
        return points
    start, end = np.array(points[0], dtype=float), np.array(points[-1], dtype=float)
    array = np.array(points[1:-1], dtype=float)
    delta = end - start
    distances = np.linalg.norm(array - start, axis=1) if np.dot(delta, delta) == 0 else np.abs(delta[0] * (array[:, 1] - start[1]) - delta[1] * (array[:, 0] - start[0])) / np.linalg.norm(delta)
    index = int(np.argmax(distances)) + 1
    if distances[index - 1] <= tolerance:
        return [points[0], points[-1]]
    return _simplify_line(points[:index + 1], tolerance)[:-1] + _simplify_line(points[index:], tolerance)


def _simplify_closed(points: list[tuple[float, float]], tolerance: float) -> list[tuple[float, float]]:
    start = points[0]
    far = max(range(1, len(points)), key=lambda i: (points[i][0] - start[0]) ** 2 + (points[i][1] - start[1]) ** 2)
    return _simplify_line(points[:far + 1], tolerance)[:-1] + _simplify_line(points[far:] + [start], tolerance)[:-1]


def _trace_silhouette(image: Mapping[str, Any]) -> tuple[list[list[tuple[float, float]]], dict[str, Any]]:
    """Trace directed pixel edges; the largest outer loop and all holes survive."""
    with Image.open(BytesIO(base64.b64decode(image["dataBase64"]))) as source:
        source.thumbnail((512, 512), Image.Resampling.LANCZOS)
        rgba = np.asarray(source.convert("RGBA"))
    grey = np.dot(rgba[:, :, :3], [0.299, 0.587, 0.114])
    alpha = rgba[:, :, 3]
    border = np.concatenate([grey[0], grey[-1], grey[:, 0], grey[:, -1]])
    border_alpha = np.concatenate([alpha[0], alpha[-1], alpha[:, 0], alpha[:, -1]])
    transparent = np.mean(border_alpha < 32) > 0.95
    if transparent:
        mask = alpha > 128
        method = "alpha-silhouette"
    else:
        background = float(np.median(border))
        if np.mean(np.abs(border - background) > 20) > 0.05:
            raise PlannerInputError("轮廓图需要干净的单色背景和留白边缘；当前边缘包含物体或复杂背景。", "IMAGE_CONTOUR_UNSUITABLE", "image")
        low, high = float(np.min(grey)), float(np.max(grey))
        if high - low < 60:
            raise PlannerInputError("图片没有清晰可分离的轮廓，请使用黑白正视图或透明背景剪影。", "IMAGE_CONTOUR_UNSUITABLE", "image")
        threshold = (low + high) / 2
        mask = grey < threshold if background > threshold else grey > threshold
        # Photographic shading has a broad intermediate band, unlike a flat
        # binary drawing with just anti-aliased edge pixels.
        intermediate = (grey > low + (high - low) * 0.2) & (grey < low + (high - low) * 0.8)
        if np.mean(intermediate) > 0.12:
            raise PlannerInputError("当前图片包含较多阴影/灰阶，不能可靠视为平面剪影；请换为正视轮廓图或配置视觉模型。", "IMAGE_CONTOUR_UNSUITABLE", "image")
        method = "binary-luminance-silhouette"
    if mask[0].any() or mask[-1].any() or mask[:, 0].any() or mask[:, -1].any():
        raise PlannerInputError("零件轮廓碰到图片边缘，请给图片四周留白。", "IMAGE_CONTOUR_UNSUITABLE", "image")
    if mask.sum() < max(20, mask.size * 0.005) or mask.sum() > mask.size * 0.95:
        raise PlannerInputError("图片为空白、前景过小或背景未分离。", "IMAGE_CONTOUR_UNSUITABLE", "image")
    visited = np.zeros_like(mask)
    components: list[list[tuple[int, int]]] = []
    for row, col in zip(*np.where(mask)):
        if visited[row, col]:
            continue
        queue = deque([(int(row), int(col))])
        visited[row, col] = True
        pixels = []
        while queue:
            y, x = queue.popleft()
            pixels.append((y, x))
            for yy, xx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= yy < mask.shape[0] and 0 <= xx < mask.shape[1] and mask[yy, xx] and not visited[yy, xx]:
                    visited[yy, xx] = True
                    queue.append((yy, xx))
        components.append(pixels)
        if len(components) > 128:
            raise PlannerInputError("图片噪点过多，无法可靠提取单个零件。", "IMAGE_CONTOUR_UNSUITABLE", "image")
    components.sort(key=len, reverse=True)
    total = int(mask.sum())
    if len(components) > 1 and sum(map(len, components[1:])) > total * 0.005:
        raise PlannerInputError("图片有多个独立主体或标注，请使用只包含一个零件的正视剪影。", "IMAGE_CONTOUR_UNSUITABLE", "image")
    clean = np.zeros_like(mask)
    for y, x in components[0]:
        clean[y, x] = True
    edges: dict[tuple[int, int], tuple[int, int]] = {}
    for y, x in components[0]:
        candidates = []
        if not clean[y - 1, x]: candidates.append(((x, y), (x + 1, y)))
        if not clean[y, x + 1]: candidates.append(((x + 1, y), (x + 1, y + 1)))
        if not clean[y + 1, x]: candidates.append(((x + 1, y + 1), (x, y + 1)))
        if not clean[y, x - 1]: candidates.append(((x, y + 1), (x, y)))
        for start, end in candidates:
            if start in edges:
                raise PlannerInputError("轮廓有对角接触/零宽连接，请改用封闭且有厚度的轮廓。", "IMAGE_CONTOUR_UNSUITABLE", "image")
            edges[start] = end
    loops: list[list[tuple[float, float]]] = []
    while edges:
        start = next(iter(edges))
        point = start
        loop = []
        while True:
            loop.append(point)
            if point not in edges:
                raise PlannerInputError("轮廓未形成闭合边界。", "IMAGE_CONTOUR_UNSUITABLE", "image")
            point = edges.pop(point)
            if point == start:
                break
        if len(loop) >= 4:
            loops.append(loop)
    loops.sort(key=lambda p: abs(_polygon_area(p)), reverse=True)
    if not loops or _polygon_area(loops[0]) <= 0 or any(_polygon_area(loop) > 0 for loop in loops[1:]):
        raise PlannerInputError("请提供单个封闭平面零件，不能包含嵌套孤岛。", "IMAGE_CONTOUR_UNSUITABLE", "image")
    if len(loops) > 24:
        raise PlannerInputError("内部孔洞超过 23 个，本地轮廓路径暂不支持。", "IMAGE_CONTOUR_UNSUITABLE", "image")
    simplified = []
    tolerance = 0.65
    for loop in loops:
        if abs(_polygon_area(loop)) < 4:
            raise PlannerInputError("轮廓含有低于 4 像素的小孔，无法确定工程尺寸；请提高图片清晰度。", "IMAGE_CONTOUR_UNSUITABLE", "image")
        reduced = _simplify_closed(loop, tolerance)
        while len(reduced) > 128 and tolerance < 4:
            tolerance *= 1.3
            reduced = _simplify_closed(loop, tolerance)
        if len(reduced) < 3 or len(reduced) > 128:
            raise PlannerInputError("轮廓过于复杂或分辨率不足，请简化轮廓或提高清晰度。", "IMAGE_CONTOUR_UNSUITABLE", "image")
        simplified.append(reduced)
    ys, xs = np.where(clean)
    return simplified, {"method": method, "processedWidth": clean.shape[1], "processedHeight": clean.shape[0], "foregroundPixels": int(clean.sum()), "holes": len(simplified) - 1, "simplificationPixels": tolerance, "pixelBounds": [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]}


def _silhouette_plan(plan: _Plan) -> str | None:
    if "width" not in plan.hints and _read_number(plan.prompt, "width") is None:
        alternative = _read_number(plan.prompt, "depth")
        if alternative:
            plan.record("width", alternative[0], "description", 0.98, alternative[1])
    width = plan.value("width", label="正视轮廓总宽")
    height = plan.value("height", label="正视轮廓总高")
    thickness = plan.value("thickness", label="平面拉伸厚度")
    if plan.image is None:
        plan.ask("image", "请附上单个零件的正视轮廓图或剪影。", "轮廓生成需要图片")
        return None
    if None in (width, height, thickness):
        return None
    try:
        loops, evidence = _trace_silhouette(plan.image)
    except PlannerInputError as error:
        plan.ask("image", str(error), error.code)
        return None
    xmin, ymin, xmax, ymax = evidence["pixelBounds"]
    pixel_width, pixel_height = xmax - xmin, ymax - ymin
    aspect_error = abs((width / height) / (pixel_width / pixel_height) - 1)
    if aspect_error > 0.1:
        plan.ask("width", f"输入宽高比与图片轮廓相差 {aspect_error:.0%}，请确认总宽/总高或提供无透视的正视图。", "尺寸与图像比例不一致")
        return None
    plan.image_evidence = {**(plan.image_evidence or {}), **evidence, "used": True, "mode": "silhouette-extrusion", "confidence": 0.8, "physicalScaleSource": "description_or_confirmed_hints"}
    scale_x, scale_y = width / pixel_width, height / pixel_height
    converted = [[[round((x - (xmin + xmax) / 2) * scale_x, 7), round(((ymin + ymax) / 2 - y) * scale_y, 7)] for x, y in loop] for loop in loops]
    outer = plan.node("image_outline", "polygon_extrude", {"points": converted[0], "height": "$thickness"}, label="图片真实外轮廓拉伸")
    current = outer
    for index, hole in enumerate(converted[1:], 1):
        # Same Z interval avoids artificial silhouette-based design dimensions.
        tool = plan.node(f"image_hole_{index}", "polygon_extrude", {"points": hole, "height": "$thickness"}, label=f"图片内部孔洞 {index}")
        current = plan.node(f"image_cut_{index}", "cut", {}, [current, tool], f"保留轮廓孔洞 {index}")
    plan.assumptions += ["图片解释为正视平面轮廓，沿 Z 均匀拉伸；无法从单张图片确定背面、台阶或曲面。", "毫米总宽、总高与厚度来自用户描述/确认，图片像素只提供外形和孔洞比例。"]
    plan.warnings += [f"轮廓以 {evidence['processedWidth']}×{evidence['processedHeight']} 像素处理，最大边界简化约 {evidence['simplificationPixels']:.2f} 像素；需要工程尺寸与公差复核。"]
    return current


def plan_generated_part(prompt: str, image: Any = None, hints: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Plan code-free geometry, or return explicit questions instead of guesses."""
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT_LENGTH:
        raise PlannerInputError("描述不能为空，且不能超过 12000 字符。")
    prompt = prompt.strip()
    if hints is None:
        hints = {}
    if not isinstance(hints, Mapping) or len(hints) > 96 or any(not isinstance(key, str) or len(key) > 80 for key in hints):
        raise PlannerInputError("hints 必须是最多 96 个字段的尺寸对象。", field="hints")
    for key, value in hints.items():
        if key == "partType":
            if not isinstance(value, str) or len(value) > 40:
                raise PlannerInputError("partType 必须是短字符串。", field="hints.partType")
        elif isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
            raise PlannerInputError(f"{key} 必须是有限数值；不接受代码或表达式。", field=f"hints.{key}")
    normalized = normalize_reference_image(image)
    kind = _intent(prompt, hints)
    plan = _Plan(prompt, kind, hints, normalized)
    if normalized is not None and kind != "silhouette":
        plan.ask("visionProvider", "当前附图需要配置视觉模型来理解三维结构；也可改用单个平面零件的正视轮廓图，并注明“轮廓”、总宽、总高和厚度。", "本地解析无法可靠理解三维照片")
        plan.warnings.append("已验证并保留图片供视觉模型使用；本地路径没有忽略图片生成描述模型。")
        result = plan.result()
        result["requiresVisionProvider"] = True
        return result
    if kind is None:
        plan.ask("partType", "请说明零件几何结构及尺寸，例如安装板、分段阶梯轴、法兰、顶部开口壳体、L 型支架、圆环；自由组合需求可配置模型规划服务。", "未识别到可确定的几何结构")
        return plan.result()
    unsupported = re.search(r"键槽|螺纹|加强筋|筋板|自由曲面|斜孔|盲孔|倒角|沉孔|台阶孔|凹槽|开槽|keyway|thread|rib|chamfer|countersink", prompt, re.I)
    if kind != "plate" and re.search(r"凸台|boss",prompt,re.I):
        unsupported = re.search(r"凸台|boss",prompt,re.I)
    if unsupported:
        plan.ask("geometryDetails", f"描述包含“{unsupported.group(0)}”，本地描述解析还不能确定其完整几何；请配置模型规划服务并明确位置与尺寸。", "描述含未支持的特征，不能静默忽略")
        return plan.result()
    output = _silhouette_plan(plan) if kind == "silhouette" else _solid_plan(plan)
    return plan.result(output)
