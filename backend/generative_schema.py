"""Strict, code-free feature DAG for generated parametric solid models.

Numeric leaves accept a number or a ``$parameter`` reference.  Derived
parameters use a bounded arithmetic AST; code, expression strings and arbitrary
selectors are deliberately outside this document format.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any, Literal, Mapping
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_\-]{0,63}$")
MAX_EXTENT = 2000.0
MAX_WORK = 128
EXPRESSION_OPS = {"add":(1,8), "subtract":(2,2), "multiply":(1,8), "divide":(2,2), "min":(1,8), "max":(1,8), "negate":(1,1)}
MAX_EXPRESSION_DEPTH = 8
MAX_EXPRESSION_NODES = 256
OPS: dict[str, tuple[set[str], set[str], int, int]] = {
    "box": ({"width", "depth", "height"}, {"position"}, 0, 0),
    "cylinder": ({"diameter", "height"}, {"position", "axis"}, 0, 0),
    "polygon_extrude": ({"points", "height"}, {"position"}, 0, 0),
    "loft": ({"sections", "levels"}, {"position"}, 0, 0),
    "sweep": ({"profile", "path"}, {"position"}, 0, 0),
    "offset": ({"distance"}, set(), 1, 1),
    "revolve_profile": ({"points"}, {"position"}, 0, 0),
    "union": (set(), set(), 2, 64),
    "cut": (set(), set(), 2, 2),
    "intersect": (set(), set(), 2, 2),
    "transform": (set(), {"translation", "rotation"}, 1, 1),
    # A selector is kept for backwards compatibility with generated plans.
    # Interactive edits may instead carry one persistent edge signature.  The
    # two forms are mutually exclusive and are resolved before execution.
    "fillet": ({"radius"}, {"selector", "edgeKey"}, 1, 1),
    "chamfer": ({"distance"}, {"selector", "edgeKey"}, 1, 1),
    "shell": ({"thickness", "openFace"}, set(), 1, 1),
    "linear_pattern": ({"count", "step"}, set(), 1, 1),
    "circular_pattern": ({"count", "axis", "center"}, {"angle"}, 1, 1),
    "external_thread": ({"diameter", "pitch", "length", "handedness"}, set(), 1, 1),
}


class GenericValidationError(ValueError):
    def __init__(self, message: str, *, field: str | None = None,
                 featureId: str | None = None, operation: str | None = None,
                 code: str = "DSL_INVALID"):
        super().__init__(message)
        self.message, self.field = message, field
        self.featureId, self.operation, self.code = featureId, operation, code


def _fail(message: str, feature: Any = None, field: str | None = None) -> None:
    raise GenericValidationError(message, field=field,
                                 featureId=getattr(feature, "id", None),
                                 operation=getattr(feature, "op", None))


def _number(value: Any, field: str, parameters: Mapping[str, float], feature: Any = None) -> float:
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("$"):
            name = text[1:]
            if name not in parameters:
                _fail(f"未知参数引用 {value}", feature, field)
            return parameters[name]
        # A planner sometimes writes a bare number as text ("40", " 40.5 ");
        # accept that rather than spending a repair round on formatting.
        try:
            number = float(text)
        except ValueError:
            _fail(f"{field} 必须是有限数字或 $参数引用", feature, field)
        if not math.isfinite(number):
            _fail(f"{field} 必须是有限数字", feature, field)
        return number
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail(f"{field} 必须是有限数字或 $参数引用", feature, field)
    try:
        number=float(value)
    except (OverflowError,ValueError):
        _fail(f"{field} 超出有限数值范围",feature,field)
    if not math.isfinite(number):
        _fail(f"{field} 必须是有限数字", feature, field)
    return number


def resolve_document_parameters(document: Any) -> dict[str,float]:
    """Evaluate the finite arithmetic AST without mutating source parameters.

    AST references have a separate acyclic dependency graph.  Every call
    recalculates values so callers cannot accidentally trust saved derived
    numerics after the source dimensions have changed.
    """
    source = document.parameters if hasattr(document,"parameters") else document.get("parameters",{})
    expressions = document.parameterExpressions if hasattr(document,"parameterExpressions") else document.get("parameterExpressions",{})
    if not isinstance(source,dict) or not isinstance(expressions,dict):
        _fail("参数与派生表达式必须为对象",field="parameterExpressions")
    if len(expressions)>64:
        _fail("派生参数最多 64 个",field="parameterExpressions")
    resolved = {name:_number(value,f"parameters.{name}",{}) for name,value in source.items()}
    refs: dict[str,set[str]] = {}; total=[0]
    def validate_ast(ast: Any,path: str,depth: int,dependencies: set[str]) -> None:
        total[0]+=1
        if total[0]>MAX_EXPRESSION_NODES:
            _fail("表达式总节点数超过 256",field=path)
        if depth>MAX_EXPRESSION_DEPTH:
            _fail("表达式嵌套深度超过 8",field=path)
        if isinstance(ast,str):
            if not ast.startswith("$") or not IDENTIFIER.fullmatch(ast[1:]):
                _fail("表达式字符串只能是 $参数引用",field=path)
            name=ast[1:]
            if name not in source and name not in expressions:
                _fail(f"未知表达式引用 {ast}",field=path)
            dependencies.add(name)
        elif isinstance(ast,dict):
            if set(ast)!={"op","args"} or not isinstance(ast.get("op"),str) or ast["op"] not in EXPRESSION_OPS:
                _fail("表达式节点只能含白名单 op 与 args",field=path)
            args=ast["args"]; low,high=EXPRESSION_OPS[ast["op"]]
            if not isinstance(args,list) or not low<=len(args)<=high:
                _fail(f"{ast['op']} 需要 {low}–{high} 个参数",field=path)
            for i,argument in enumerate(args): validate_ast(argument,f"{path}.args.{i}",depth+1,dependencies)
        else:
            _number(ast,path,{})
    for name,ast in expressions.items():
        if not isinstance(name,str) or not IDENTIFIER.fullmatch(name):
            _fail("派生参数名称必须为简短标识符",field="parameterExpressions")
        if name in source:
            _fail("派生参数不能与源 parameters 同名",field=f"parameterExpressions.{name}")
        refs[name]=set(); validate_ast(ast,f"parameterExpressions.{name}",1,refs[name])
    visiting: set[str]=set(); complete: set[str]=set()
    def evaluate_ast(ast: Any,name: str) -> float:
        if isinstance(ast,str): return resolved[ast[1:]]
        if not isinstance(ast,dict): return float(ast)
        values=[evaluate_ast(item,name) for item in ast["args"]]; op=ast["op"]
        try:
            if op=="add": result=sum(values)
            elif op=="subtract": result=values[0]-values[1]
            elif op=="multiply": result=math.prod(values)
            elif op=="divide": result=values[0]/values[1]
            elif op=="min": result=min(values)
            elif op=="max": result=max(values)
            else: result=-values[0]
        except (OverflowError,ZeroDivisionError) as error:
            _fail(f"派生参数 {name} 溢出或除以零",field=f"parameterExpressions.{name}")
        if not math.isfinite(result):
            _fail(f"派生参数 {name} 的结果必须有限",field=f"parameterExpressions.{name}")
        return result
    def evaluate(name: str) -> None:
        if name in complete: return
        if name in visiting:
            _fail("派生参数包含循环依赖",field=f"parameterExpressions.{name}")
        visiting.add(name)
        for dependency in refs[name]:
            if dependency in expressions: evaluate(dependency)
        resolved[name]=evaluate_ast(expressions[name],name)
        visiting.remove(name); complete.add(name)
    for name in expressions: evaluate(name)
    return resolved


def _vector(value: Any, length: int, field: str, parameters: Mapping[str, float], feature: Any) -> list[float]:
    if not isinstance(value, list) or len(value) != length:
        _fail(f"{field} 必须有 {length} 个数值", feature, field)
    return [_number(item, f"{field}.{i}", parameters, feature) for i, item in enumerate(value)]


def _simple_polygon(points: list[list[float]], feature: Any) -> None:
    """Reject degeneracy and crossed/touching nonadjacent edges before OCCT."""
    def cross(a: list[float], b: list[float], c: list[float]) -> float:
        return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    def on(a: list[float], b: list[float], c: list[float]) -> bool:
        return abs(cross(a, b, c)) < 1e-9 and all(min(a[k], b[k])-1e-9 <= c[k] <= max(a[k], b[k])+1e-9 for k in (0, 1))
    for i, a in enumerate(points):
        b = points[(i+1) % len(points)]
        if math.dist(a, b) < 1e-7:
            _fail("轮廓包含重复点/零长度边；无需重复首点", feature, "points")
        for j in range(i+1, len(points)):
            if j == i+1 or (i == 0 and j == len(points)-1):
                continue
            c, d = points[j], points[(j+1) % len(points)]
            if (cross(a, b, c)*cross(a, b, d) < -1e-18 and cross(c, d, a)*cross(c, d, b) < -1e-18) or any((on(a,b,c),on(a,b,d),on(c,d,a),on(c,d,b))):
                _fail("轮廓存在自交或非相邻边接触", feature, "points")
    area = abs(sum(a[0]*points[(i+1)%len(points)][1]-a[1]*points[(i+1)%len(points)][0] for i,a in enumerate(points)))/2
    if area < 1e-6:
        _fail("轮廓面积必须大于零", feature, "points")


def resolve_params(feature: "GenericFeature", parameters: Mapping[str, float]) -> dict[str, Any]:
    required, optional, low, high = OPS[feature.op]
    supplied = set(feature.params)
    if supplied-required-optional or required-supplied:
        _fail(f"{feature.op} 参数不匹配：必需 {sorted(required)}，可选 {sorted(optional)}", feature, "params")
    if feature.op in {"fillet", "chamfer"}:
        supplied_selectors = {key for key in ("selector", "edgeKey") if key in supplied}
        if len(supplied_selectors) != 1:
            _fail("圆角/倒角必须指定 selector 或 edgeKey 其中一个", feature, "params")
    if not low <= len(feature.inputs) <= high:
        _fail(f"{feature.op} 需要 {low}–{high} 个输入", feature, "inputs")
    p: dict[str, Any] = {}
    for key, value in feature.params.items():
        if key in {"axis", "selector", "openFace", "handedness"}:
            allowed = {"axis": {"X","Y","Z"}, "selector": {"vertical","all","top","bottom"}, "openFace": {"top","bottom"}, "handedness": {"right", "left"}}[key]
            if not isinstance(value, str) or value not in allowed:
                _fail(f"{key} 必须为 {sorted(allowed)}", feature, key)
            p[key] = value
        elif key == "edgeKey":
            if not isinstance(value, str) or not re.fullmatch(r"edge:[0-9a-f]{16,64}", value):
                _fail("edgeKey 必须是稳定的 edge: 十六进制签名", feature, key)
            p[key] = value
        elif key in {"position", "translation", "rotation", "step", "center"}:
            p[key] = _vector(value, 3, key, parameters, feature)
            maximum = 3600 if key == "rotation" else MAX_EXTENT
            if any(abs(x) > maximum for x in p[key]):
                _fail(f"{key} 超出 ±{maximum} 范围", feature, key)
        elif key == "profile":
            if not isinstance(value, list) or not 3 <= len(value) <= 512:
                _fail("扫掠截面需要 3–512 个二维点", feature, key)
            p[key] = [_vector(point, 2, f"profile.{i}", parameters, feature) for i, point in enumerate(value)]
            if any(abs(x) > MAX_EXTENT for point in p[key] for x in point):
                _fail("扫掠截面坐标超出 ±2000 mm；大件请按比例缩放到该范围并在 assumptions 注明比例", feature, key)
            _simple_polygon(p[key], feature)
        elif key == "path":
            if not isinstance(value, list) or not 2 <= len(value) <= 64:
                _fail("扫掠路径需要 2–64 个三维点", feature, key)
            p[key] = [_vector(point, 3, f"path.{i}", parameters, feature) for i, point in enumerate(value)]
            if any(abs(x) > MAX_EXTENT for point in p[key] for x in point):
                _fail("扫掠路径坐标超出 ±2000 mm；大件请按比例缩放到该范围并在 assumptions 注明比例", feature, key)
            if any(all(abs(a-b) < 1e-9 for a, b in zip(first, second)) for first, second in zip(p[key], p[key][1:])):
                _fail("扫掠路径相邻点不能重合", feature, key)
        elif key == "distance" and feature.op == "offset":
            p[key] = _number(value, key, parameters, feature)
            if not 0.01 <= abs(p[key]) <= MAX_EXTENT:
                _fail("偏置距离的绝对值必须在 0.01–2000 mm（正=向外，负=向内）", feature, key)
        elif key == "points":
            if not isinstance(value, list) or not 3 <= len(value) <= 512:
                _fail("轮廓需要 3–512 个二维点", feature, key)
            p[key] = [_vector(point, 2, f"points.{i}", parameters, feature) for i,point in enumerate(value)]
            if any(abs(x) > MAX_EXTENT for point in p[key] for x in point):
                _fail("轮廓坐标超出 ±2000 mm；大件请按比例缩放到该范围并在 assumptions 注明比例", feature, key)
            _simple_polygon(p[key], feature)
            if feature.op == "revolve_profile" and (any(pt[0] < 0 for pt in p[key]) or max(pt[0] for pt in p[key]) <= 0):
                _fail("旋转轮廓半径必须非负且不全为零", feature, key)
        elif key == "sections":
            if not isinstance(value, list) or not 2 <= len(value) <= 16:
                _fail("放样需要 2–16 个截面", feature, key)
            sections: list[list[list[float]]] = []
            for index, section in enumerate(value):
                if not isinstance(section, list) or not 3 <= len(section) <= 128:
                    _fail(f"sections.{index} 需要 3–128 个二维点", feature, key)
                points = [_vector(point, 2, f"sections.{index}.{i}", parameters, feature) for i, point in enumerate(section)]
                if any(abs(x) > MAX_EXTENT for point in points for x in point):
                    _fail("截面坐标超出 ±2000 mm；大件请按比例缩放到该范围并在 assumptions 注明比例", feature, key)
                _simple_polygon(points, feature)
                sections.append(points)
            p[key] = sections
        elif key == "levels":
            if not isinstance(value, list) or not 2 <= len(value) <= 16:
                _fail("levels 需要与截面数量相同的 2–16 个 Z 高度", feature, key)
            levels = [_number(item, f"levels.{index}", parameters, feature) for index, item in enumerate(value)]
            if any(abs(item) > MAX_EXTENT for item in levels):
                _fail("放样高度超出 ±2000 mm", feature, key)
            if any(second <= first for first, second in zip(levels, levels[1:])):
                _fail("levels 必须严格递增", feature, key)
            p[key] = levels
        else:
            p[key] = _number(value, key, parameters, feature)
            if key == "count":
                if p[key] != int(p[key]) or not 2 <= p[key] <= 32:
                    _fail("阵列数量必须为 2–32 的整数", feature, key)
                p[key] = int(p[key])
            elif key == "angle":
                if not 0 < p[key] <= 360:
                    _fail("阵列角度必须在 (0,360] 度", feature, key)
            elif not 0.01 <= p[key] <= MAX_EXTENT:
                _fail(f"{key} 必须在 0.01–2000 mm；大件（整车、建筑等）请按比例缩放到该范围，例如整车用 1:10，并在 assumptions 注明比例", feature, key)
    if feature.op in {"box","cylinder","polygon_extrude","revolve_profile","loft","sweep"}:
        p.setdefault("position", [0.0,0.0,0.0])
    if feature.op == "cylinder":
        p.setdefault("axis", "Z")
    if feature.op == "circular_pattern":
        p.setdefault("angle", 360.0)
    if feature.op == "transform":
        if not supplied:
            _fail("变换至少需要 translation 或 rotation", feature, "params")
        p.setdefault("translation", [0.0,0.0,0.0])
        p.setdefault("rotation", [0.0,0.0,0.0])
    if feature.op == "linear_pattern" and all(abs(x) < 1e-8 for x in p["step"]):
        _fail("直线阵列步长不能为零", feature, "step")
    if feature.op == "external_thread":
        if not 0.2 <= p["pitch"] <= p["diameter"] / 3:
            _fail("螺距需至少 0.2 mm，且不大于公称直径的三分之一", feature, "pitch")
        if not 1 <= p["length"] / p["pitch"] <= 64:
            _fail("真实螺纹支持 1–64 圈；请缩短螺纹长度或增大螺距", feature, "length")
    return p


class GenericFeature(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z][A-Za-z0-9_\-]*$")
    op: Literal["box","cylinder","polygon_extrude","loft","sweep","offset","revolve_profile","union","cut","intersect","transform","fillet","chamfer","shell","linear_pattern","circular_pattern","external_thread"]
    label: str = Field(default="", max_length=160)
    inputs: list[str] = Field(default_factory=list, max_length=64)
    params: dict[str, Any] = Field(default_factory=dict)
    suppressed: bool = Field(default=False, strict=True)

    @field_validator("inputs")
    @classmethod
    def unique_inputs(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)):
            raise ValueError("输入不可重复")
        return values


class GenericDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schemaVersion: Literal["2.0"] = "2.0"
    documentId: UUID = Field(default_factory=uuid4)
    name: str = Field(default="自动生成零件", min_length=1, max_length=160)
    units: Literal["mm"] = "mm"
    coordinateSystem: Literal["RH_Z_UP"] = "RH_Z_UP"
    tolerance: float = Field(default=.01, ge=.001, le=1, allow_inf_nan=False)
    parameters: dict[str, float] = Field(default_factory=dict, max_length=128)
    parameterExpressions: dict[str, Any] = Field(default_factory=dict, max_length=64)
    readOnlyParameters: list[str] = Field(default_factory=list, max_length=128)
    features: list[GenericFeature] = Field(min_length=1, max_length=64)
    outputId: str

    @field_validator("parameters", mode="before")
    @classmethod
    def finite_parameters(cls, values: Any) -> Any:
        if not isinstance(values, dict):
            raise ValueError("parameters 必须是对象")
        for key, value in values.items():
            if not isinstance(key,str) or not IDENTIFIER.fullmatch(key):
                raise ValueError("参数名称必须为简短标识符")
            _number(value, key, {})
        return values

    @field_validator("tolerance", mode="before")
    @classmethod
    def finite_tolerance(cls, value: Any) -> Any:
        return _number(value, "tolerance", {})

    @model_validator(mode="after")
    def validate_graph(self) -> "GenericDocument":
        resolved_parameters=resolve_document_parameters(self)
        if len(self.readOnlyParameters)!=len(set(self.readOnlyParameters)) or any(name not in self.parameters for name in self.readOnlyParameters):
            _fail("readOnlyParameters 必须是存在且不重复的源参数名称",field="readOnlyParameters")
        nodes = {f.id:f for f in self.features}
        if len(nodes) != len(self.features):
            _fail("特征 ID 必须唯一")
        if self.outputId not in nodes:
            _fail("outputId 引用未知特征", field="outputId")
        if nodes[self.outputId].suppressed:
            _fail("输出特征不能被抑制", nodes[self.outputId], "outputId")
        for feature in self.features:
            resolve_params(feature, resolved_parameters)
            for parent in feature.inputs:
                if parent not in nodes:
                    _fail(f"未知输入 {parent}", feature, "inputs")
                if nodes[parent].suppressed and not feature.suppressed:
                    _fail("活动特征不能引用被抑制特征", feature, "inputs")
        ordered = topological_features(self)
        ancestors: set[str] = set()
        def collect(fid: str) -> None:
            if fid not in ancestors:
                ancestors.add(fid)
                for parent in nodes[fid].inputs:
                    collect(parent)
        collect(self.outputId)
        for feature in self.features:
            if not feature.suppressed and feature.id not in ancestors:
                _fail("活动特征必须连接到最终输出；孤立特征应删除或抑制", feature)
        work, total_work = {}, 0
        bounds: dict[str, tuple[list[float],list[float]]] = {}
        for feature in ordered:
            if feature.suppressed:
                continue
            p = resolve_params(feature, resolved_parameters)
            if not feature.inputs:
                complexity, cost = 1, 1
            elif feature.op in {"linear_pattern","circular_pattern"}:
                complexity = work[feature.inputs[0]]*p["count"]
                cost = work[feature.inputs[0]]*(p["count"]-1)
            elif feature.op == "external_thread":
                complexity, cost = work[feature.inputs[0]], math.ceil(p["length"] / p["pitch"])
            else:
                complexity, cost = sum(work[i] for i in feature.inputs), 0
            work[feature.id] = complexity
            total_work += cost
            if total_work > MAX_WORK or complexity > MAX_WORK:
                _fail("累计实体/阵列工作量超过 128", feature)
            b = _feature_bounds(feature, p, [bounds[i] for i in feature.inputs])
            if any(b[1][i]-b[0][i] > MAX_EXTENT+1e-8 or abs(b[0][i]) > MAX_EXTENT+1e-8 or abs(b[1][i]) > MAX_EXTENT+1e-8 for i in range(3)):
                _fail("特征包络超过 2000 mm 或坐标超出 ±2000 mm；整件请按比例缩放到该范围（整车常用 1:10）并在 assumptions 注明比例", feature)
            if feature.op == "shell" and (2*p["thickness"] >= min(b[1][0]-b[0][0],b[1][1]-b[0][1]) or p["thickness"] >= b[1][2]-b[0][2]):
                _fail("抽壳厚度超过实体横向包络的一半或实体高度", feature, "thickness")
            if feature.op == "external_thread":
                parent = nodes[feature.inputs[0]]
                pp = resolve_params(parent, resolved_parameters)
                if parent.op != "cylinder" or pp["axis"] != "Z" or any(abs(v) > 1e-8 for v in pp["position"]):
                    _fail("外螺纹当前只支持位于原点、沿 Z 轴的圆柱螺杆", feature, "inputs")
                if abs(p["diameter"] - pp["diameter"]) > 1e-7 or p["length"] > pp["height"] + 1e-7:
                    _fail("螺纹直径须等于螺杆直径，螺纹长度不能超过杆长", feature, "length")
            bounds[feature.id] = b
        return self

    def resolved_parameters(self) -> dict[str,float]:
        return resolve_document_parameters(self)


def topological_features(document: GenericDocument) -> list[GenericFeature]:
    nodes, visits, ordered = {f.id:f for f in document.features}, {}, []
    def visit(fid: str) -> None:
        if visits.get(fid) == 1:
            _fail("特征图包含循环依赖", nodes[fid], "inputs")
        if visits.get(fid) == 2:
            return
        visits[fid] = 1
        for parent in nodes[fid].inputs:
            visit(parent)
        visits[fid] = 2
        ordered.append(nodes[fid])
    for feature in document.features:
        visit(feature.id)
    return ordered


def _rotation(point: list[float], angles: list[float]) -> list[float]:
    x,y,z = point
    for axis, degrees in enumerate(angles):
        c,s = math.cos(math.radians(degrees)),math.sin(math.radians(degrees))
        if axis == 0: y,z = c*y-s*z,s*y+c*z
        elif axis == 1: x,z = c*x+s*z,-s*x+c*z
        else: x,y = c*x-s*y,s*x+c*y
    return [x,y,z]


def _feature_bounds(feature: GenericFeature, p: dict[str,Any], parents: list[tuple[list[float],list[float]]]) -> tuple[list[float],list[float]]:
    op = feature.op
    def envelope(points: list[list[float]]) -> tuple[list[float],list[float]]:
        return [min(v[i] for v in points) for i in range(3)],[max(v[i] for v in points) for i in range(3)]
    if op == "box":
        lo,hi = [-p["width"]/2,-p["depth"]/2,0],[p["width"]/2,p["depth"]/2,p["height"]]
    elif op == "cylinder":
        axis = "XYZ".index(p["axis"]); r = p["diameter"]/2
        lo,hi = [-r]*3,[r]*3; lo[axis],hi[axis] = 0,p["height"]
    elif op == "polygon_extrude":
        lo = [min(pt[i] for pt in p["points"]) for i in range(2)]+[0]
        hi = [max(pt[i] for pt in p["points"]) for i in range(2)]+[p["height"]]
    elif op == "loft":
        xs = [pt[0] for section in p["sections"] for pt in section]
        ys = [pt[1] for section in p["sections"] for pt in section]
        lo = [min(xs), min(ys), p["levels"][0]]
        hi = [max(xs), max(ys), p["levels"][-1]]
    elif op == "revolve_profile":
        radius = max(pt[0] for pt in p["points"])
        lo,hi = [-radius,-radius,min(pt[1] for pt in p["points"])],[radius,radius,max(pt[1] for pt in p["points"])]
    elif op == "sweep":
        # Conservative: the swept solid stays inside the path box grown by the
        # largest section extent, which is what the 2000 mm guard needs.
        pad = max(max(abs(x), abs(y)) for x, y in p["profile"])
        lo = [min(pt[i] for pt in p["path"]) - pad for i in range(3)]
        hi = [max(pt[i] for pt in p["path"]) + pad for i in range(3)]
    else:
        if op == "union": return envelope([v for b in parents for v in b])
        if op == "intersect":
            lo,hi = [max(b[0][i] for b in parents) for i in range(3)],[min(b[1][i] for b in parents) for i in range(3)]
            if any(lo[i] >= hi[i] for i in range(3)): _fail("相交输入的包络不存在体积交集", feature)
            return lo,hi
        if op == "offset":
            # Offsetting can only grow or shrink the parent; grow is the safe
            # upper bound for the extent guard.
            grow = abs(p["distance"])
            return ([parents[0][0][i]-grow for i in range(3)],
                    [parents[0][1][i]+grow for i in range(3)])
        lo,hi = parents[0]
        corners = [[x,y,z] for x in (lo[0],hi[0]) for y in (lo[1],hi[1]) for z in (lo[2],hi[2])]
        if op == "transform": return envelope([[v[i]+p["translation"][i] for i in range(3)] for v in [_rotation(pt,p["rotation"]) for pt in corners]])
        if op == "linear_pattern": return envelope(corners+[[pt[i]+p["step"][i]*(p["count"]-1) for i in range(3)] for pt in corners])
        if op == "circular_pattern":
            points = []; axis = "XYZ".index(p["axis"])
            increment = p["angle"]/(p["count"] if p["angle"] == 360 else p["count"]-1)
            for n in range(p["count"]):
                angles = [0,0,0]; angles[axis] = increment*n
                for pt in corners:
                    rotated = _rotation([pt[i]-p["center"][i] for i in range(3)],angles)
                    points.append([rotated[i]+p["center"][i] for i in range(3)])
            return envelope(points)
        return list(lo),list(hi)
    return [lo[i]+p["position"][i] for i in range(3)],[hi[i]+p["position"][i] for i in range(3)]


def validate_generic_document(value: Mapping[str,Any] | GenericDocument) -> GenericDocument:
    # Revalidate mutable model instances so post-construction edits cannot bypass limits.
    return GenericDocument.model_validate(value.model_dump(mode="json") if isinstance(value,GenericDocument) else value)


def canonical_json(document: Mapping[str,Any] | GenericDocument) -> str:
    doc = validate_generic_document(document)
    return json.dumps(doc.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",",":"), allow_nan=False)


def design_hash(document: Mapping[str,Any] | GenericDocument) -> str:
    return hashlib.sha256(canonical_json(document).encode("utf-8")).hexdigest()


def operation_contract() -> dict[str,Any]:
    return {
        "schemaVersion":"2.0", "units":"mm", "coordinateSystem":"RH_Z_UP",
        "numericLeaves":"finite number or $parameterName; code/expression strings forbidden",
        "parameterExpressions":{"location":"document.parameterExpressions[name]","leaf":"finite number or $name (source or derived)","node":"exactly {op,args}; args list", "operations":{op:{"argsMin":low,"argsMax":high} for op,(low,high) in EXPRESSION_OPS.items()},"maxDerived":64,"maxDepth":MAX_EXPRESSION_DEPTH,"maxNodes":MAX_EXPRESSION_NODES,"rules":"derived names cannot collide with source parameters; all references exist; acyclic; finite result; division by zero rejected; recalculate each build"},
        "readOnlyParameters":"unique existing source parameter names; UI advisory for values derived from sampled geometry; not an API authorization restriction",
        "limits":{"nodes":64,"patternCount":32,"work":128,"extentMm":2000,"coordinateAbsMm":2000,"profilePoints":512},
        "operations":{op:{"requiredParams":sorted(r),"optionalParams":sorted(o),"inputsMin":low,"inputsMax":high} for op,(r,o,low,high) in OPS.items()},
        "semantics":{
            "box":"XY centered; Z starts at position.z; position default [0,0,0]",
            "cylinder":"positive X/Y/Z from position; axis defaults Z; position defaults [0,0,0]",
            "polygon_extrude":"simple closed XY polygon without repeating first point, positive Z extrusion",
            "loft":"2-16 simple closed XY polygons at strictly increasing levels; sections may have different point counts (each is resampled along its perimeter to a common count), same winding required; smooth transition between sections; use for tapered, blended or concept bodies that primitives cannot express",
            "sweep":"profile = simple closed XY polygon (3-512 points, no repeated first point), swept along a 2-64 point 3D polyline starting at the profile plane; isFrenet framing; use for pipes, rails, handles, cable ducts, bezels",
            "offset":"grow (positive distance) or shrink (negative distance) one solid input by a distance in mm; use for clearances, wall/rib thickness and print tolerances; offset that would self-intersect fails and must be reduced",
            "revolve_profile":"simple closed [radius,z] polygon, nonnegative radii, revolve 360 degrees about Z",
            "external_thread":"single-start external metric 60-degree thread; subtract helical truncated V profile from origin Z cylinder; starts at tip Z=0, length<=cylinder height; pitch>=0.2 and <=diameter/3; 1-64 turns; right or left; no fit class or lead-in certification",
            "transform":"rotate X then Y then Z about world origin in degrees, then translate",
            "selector":"legacy whitelist vertical | all | top | bottom; interactive edits may use stable edgeKey signatures",
            "edgeKey":"stable edge:sha256 geometric signature returned in mesh.edges; resolved against the current B-Rep before execution",
            "shell":"positive thickness offsets inward; openFace top | bottom",
            "linear_pattern":"union source with count-1 copies spaced by step",
            "circular_pattern":"axis X | Y | Z, center XYZ, angle default 360; full circle excludes duplicate endpoint; partial includes endpoint",
            "booleans":"union any 2+ inputs; cut first minus second; intersect two inputs; params={}",
            "graph":"arbitrary acyclic dependencies; every active node must lead to output; suppressed nodes cannot feed active nodes",
        },
    }
