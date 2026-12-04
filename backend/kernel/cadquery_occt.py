"""CadQuery/OpenCascade implementation of the Aegis kernel contract."""

from __future__ import annotations

import math
import logging
import platform
import time
import uuid
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

from .base import KernelAdapter, KernelError, KernelResult

log = logging.getLogger(__name__)

try:  # CadQuery is an optional installation for lightweight UI work.
    import cadquery as cq  # type: ignore
except Exception:  # pragma: no cover - exercised in environments without OCCT
    cq = None  # type: ignore[assignment]


class _BuildContext:
    """Map actual template stages back to document feature identifiers."""

    def __init__(self, template: str, actions: Iterable[Any] | None) -> None:
        self.template = template
        self.actions: dict[str, Any] = {}
        self.states: list[dict[str, Any]] = []
        self.order: list[str] = []
        supported = {
            "box": {"create_box"},
            "bracket": {"create_sketch", "extrude", "extrude_wall", "rib", "fillet", "hole_wizard"},
            "flange": {"revolve", "flange", "hole_wizard", "keyway"},
            "gearbox": {"create_sketch", "extrude", "shell", "boss", "fillet"},
        }.get(template, set())
        for action in actions or ():
            op = str(CadQueryOCCTAdapter._action_value(action, "op", "unknown"))
            fid = CadQueryOCCTAdapter._action_value(action, "id")
            if op not in supported:
                raise KernelError("UNSUPPORTED_OPERATION", f"模板 {template} 尚未支持操作 {op}", featureId=fid, operation=op, suggestion="使用当前模板的受支持操作")
            if CadQueryOCCTAdapter._action_value(action, "suppressed", False) or CadQueryOCCTAdapter._action_value(action, "state") == "suppressed":
                raise KernelError("SUPPRESSION_UNSUPPORTED", "当前模板执行器尚未支持特征抑制", featureId=fid, operation=op, suggestion="恢复特征后重试")
            if op in self.actions:
                raise KernelError("DUPLICATE_OPERATION", "模板执行器不支持重复操作", featureId=fid, operation=op)
            self.actions[op] = action
            self.order.append(op)

    def feature_id(self, op: str) -> str:
        identifier = CadQueryOCCTAdapter._action_value(self.actions.get(op), "id")
        return str(identifier or uuid.uuid5(uuid.NAMESPACE_URL, f"aegis:{self.template}:{op}"))

    def failure_states(self, failed_op: str | None) -> list[dict[str, Any]]:
        completed = {item["op"]: item for item in self.states}
        return [completed.get(op) or {
            "id": self.feature_id(op), "op": op,
            "state": "failed" if op == failed_op else "pending",
            "kind": "metadata" if op == "create_sketch" else "geometry",
            "kernelExecution": "template-stage",
        } for op in self.order]

    def run(self, op: str, callback: Any, *, metadata: bool = False) -> Any:
        started = time.perf_counter()
        try:
            result = callback()
            if not metadata and result is not None:
                raw = result.val() if hasattr(result, "val") else result
                if not raw.isValid() or len(raw.Solids()) != 1:
                    raise KernelError("INVALID_SOLID", "建模步骤未生成有效单实体", operation=op)
        except KernelError as exc:
            if exc.featureId is None:
                exc.featureId = self.feature_id(op)
            if exc.operation is None:
                exc.operation = op
            log.info("stage template=%s featureId=%s op=%s state=failed elapsedMs=%.3f", self.template, self.feature_id(op), op, (time.perf_counter()-started)*1000)
            raise
        except Exception as exc:
            log.info("stage template=%s featureId=%s op=%s state=failed elapsedMs=%.3f", self.template, self.feature_id(op), op, (time.perf_counter()-started)*1000)
            raise KernelError("OPERATION_FAILED", f"建模步骤 {op} 失败: {exc}", featureId=self.feature_id(op), operation=op, suggestion="检查该特征的尺寸和连接关系") from exc
        elapsed = round((time.perf_counter()-started)*1000, 3)
        self.states.append({"id": self.feature_id(op), "op": op, "state": "succeeded", "kind": "metadata" if metadata else "geometry", "kernelExecution": "template-stage", "elapsedMs": elapsed})
        log.info("stage template=%s featureId=%s op=%s state=succeeded elapsedMs=%.3f", self.template, self.feature_id(op), op, elapsed)
        return result


class CadQueryOCCTAdapter(KernelAdapter):
    """Build the supported Aegis templates with a CadQuery OCCT B-Rep."""

    linear_tolerance = 0.1
    angular_tolerance = 0.2

    @property
    def available(self) -> bool:
        return cq is not None

    @property
    def versions(self) -> dict[str, str | None]:
        if cq is None:
            return {"cadquery": None, "occt": None, "python": platform.python_version()}
        try:
            import OCP  # type: ignore

            occt_version = getattr(OCP, "__version__", None)
        except Exception:  # pragma: no cover - defensive metadata only
            occt_version = None
        return {
            "cadquery": str(getattr(cq, "__version__", None)),
            "occt": str(occt_version) if occt_version else None,
            "python": platform.python_version(),
        }

    @staticmethod
    def _shape(shape: Any) -> Any:
        if shape is None:
            raise KernelError("EMPTY_SHAPE", "几何内核没有返回实体", operation="validate")
        if hasattr(shape, "val") and callable(shape.val):
            return shape.val()
        return shape

    @staticmethod
    def _action_value(action: Any, name: str, default: Any = None) -> Any:
        if isinstance(action, dict):
            return action.get(name, default)
        return getattr(action, name, default)

    def _require(self) -> None:
        if not self.available:
            raise KernelError(
                "KERNEL_UNAVAILABLE",
                "CadQuery/OpenCascade 未安装，无法生成商用 B-Rep",
                operation="build",
                suggestion="安装项目锁定的 CadQuery 运行时后重试",
            )

    @staticmethod
    def _num(model: dict[str, Any], key: str, default: float) -> float:
        try:
            value = float(model.get(key, default))
        except (TypeError, ValueError) as exc:
            raise KernelError("INVALID_PARAMETER", f"参数 {key} 不是数字", operation="parameter") from exc
        if not math.isfinite(value) or value <= 0:
            raise KernelError(
                "INVALID_PARAMETER",
                f"参数 {key} 必须是大于 0 的有限数值",
                operation="parameter",
                suggestion="检查尺寸和单位",
            )
        return value

    def build(
        self,
        template: str,
        model: dict[str, Any],
        actions: Iterable[Any] | None = None,
    ) -> KernelResult:
        self._require()
        resolved = str(template or "").lower().strip()
        context = _BuildContext(resolved, actions)
        builders = {"box": self._build_box, "bracket": self._build_bracket, "flange": self._build_flange, "gearbox": self._build_gearbox}
        if resolved not in builders:
            raise KernelError(
                "UNSUPPORTED_TEMPLATE",
                f"不支持的零件模板: {template}",
                operation="build",
                suggestion="选择 bracket、flange、gearbox 或 box",
            )
        try:
            shape = builders[resolved](model, context)
        except KernelError as exc:
            if exc.featureId is None and exc.operation:
                exc.featureId = context.feature_id(exc.operation)
            exc.featureStates = context.failure_states(exc.operation)
            raise
        except Exception as exc:
            raise KernelError("BUILD_FAILED", f"{resolved} 实体构建失败: {exc}", operation="build", suggestion="检查模板参数", featureStates=context.failure_states(None)) from exc
        info = self.validate(shape)
        if not info["valid"] or info["solidCount"] != 1:
            raise KernelError(
                "INVALID_SOLID",
                "模板生成的实体无效或包含多个独立实体",
                operation="build",
                suggestion="检查尺寸、圆角和加强筋连接关系",
                featureStates=context.failure_states(None),
            )
        return KernelResult(shape=shape, featureStates=context.states, diagnostics=[{
            "code": "TEMPLATE_STAGE_EXECUTION", "severity": "info", "featureId": None,
            "operation": "build", "message": "当前按固定模板执行真实几何阶段，actions 用于特征上下文；尚未支持任意操作图执行", "suggestion": "使用受支持模板；任意特征图执行将在后续版本实现",
        }])

    def _build_box(self, model: dict[str, Any], context: _BuildContext) -> Any:
        w, d, h = (self._num(model, key, default) for key, default in (("width", 120), ("depth", 80), ("height", 40)))
        return context.run("create_box", lambda: cq.Workplane("XY").box(w, d, h, centered=(True, True, False))).val()

    def _build_bracket(self, model: dict[str, Any], context: _BuildContext) -> Any:
        w, d, t = (self._num(model, key, default) for key, default in (("width", 120), ("depth", 80), ("height", 8)))
        wall_t = self._num(model, "wallThickness", 8)
        wall_h = self._num(model, "wallHeight", 90)
        if wall_t >= w or wall_t >= d:
            raise KernelError("WALL_TOO_THICK", "立板厚度必须小于底板尺寸", operation="extrude_wall", suggestion="减小 wallThickness")
        context.run("create_sketch", lambda: None, metadata=True)
        shape = context.run("extrude", lambda: cq.Workplane("XY").box(w, d, t, centered=(True, True, False)))
        wall = cq.Workplane("XY").box(wall_t, d, wall_h, centered=(True, True, False)).translate((-w / 2 + wall_t / 2, 0, t))
        shape = context.run("extrude_wall", lambda: shape.union(wall))

        # A triangular prism crosses the base/wall seam.  The overlap is
        # intentional so each rib is part of the same solid after union.
        ribs = int(float(model.get("ribCount", 2)))
        if ribs < 0 or ribs > 100:
            raise KernelError("INVALID_PARAMETER", "ribCount 必须在 0 到 100 之间", operation="rib")
        rib_span = min(d * 0.12, 8.0)
        rib_run = min(wall_h * 0.34, (w - wall_t) * 0.45)
        def add_ribs() -> Any:
            current = shape
            for index in range(ribs):
                x = -w / 2 + wall_t - 0.1
                y = -d / 2 + d * (index + 1) / (ribs + 1)
                rib = (cq.Workplane("XZ").polyline([(x, t - 0.1), (x + rib_run, t - 0.1), (x, t + wall_h * 0.58)]).close().extrude(rib_span / 2, both=True).translate((0, y, 0)))
                current = current.union(rib)
            return current
        shape = context.run("rib", add_ribs)

        radius = float(model.get("radius", 6) or 0)
        if radius < 0:
            raise KernelError("INVALID_PARAMETER", "圆角半径不能为负数", operation="fillet")
        # Select only the internal seam edges.  If a requested fillet cannot
        # be constructed, expose the exact operation instead of clamping or
        # silently returning an unfilleted part.
        def fillet_bracket() -> Any:
            if not radius:
                return shape
            try:
                seam_x = -w / 2 + wall_t
                edges = [edge for edge in shape.val().Edges() if abs(edge.Center().x - seam_x) < 1e-5 and abs(edge.Center().z - t) < 1e-5]
                if not edges:
                    raise ValueError("内角连接边不存在")
                return cq.Workplane(obj=shape.val().fillet(radius, edges))
            except Exception as exc:
                raise KernelError("FILLET_FAILED", "支架内侧圆角无法生成", operation="fillet", suggestion="减小 radius 或检查板厚") from exc
        shape = context.run("fillet", fillet_bracket)

        hole_d = self._num(model, "holeDiameter", 10)
        count = int(float(model.get("holeCount", 4)))
        if count not in (0, 1, 2, 4):
            raise KernelError("INVALID_PARAMETER", "支架 holeCount 只能是 0、1、2 或 4", operation="hole_wizard")
        sx, sy = float(model.get("spacingX", 80)), float(model.get("spacingY", 40))
        if sx + hole_d >= w or sy + hole_d >= d:
            raise KernelError("HOLE_OUT_OF_BOUNDS", "底板孔阵列超出边界", operation="hole_wizard", suggestion="减小孔距或孔径")
        points = [(-sx / 2, -sy / 2), (sx / 2, -sy / 2), (-sx / 2, sy / 2), (sx / 2, sy / 2)]
        def cut_holes() -> Any:
            current = shape
            for px, py in points[:count]:
                cutter = cq.Workplane("XY").center(px, py).circle(hole_d / 2).extrude(t + 2)
                current = current.cut(cutter)
            return current
        shape = context.run("hole_wizard", cut_holes)
        return shape.val()

    def _build_flange(self, model: dict[str, Any], context: _BuildContext) -> Any:
        length = self._num(model, "shaftLength", 180)
        shaft_d = self._num(model, "shaftDiameter", 30)
        flange_d = self._num(model, "flangeDiameter", 60)
        thick = self._num(model, "flangeThickness", 12)
        if 2 * thick >= length:
            raise KernelError("FLANGE_TOO_THICK", "法兰厚度必须小于轴长的一半", operation="flange")
        shaft_r, flange_r = shaft_d / 2, flange_d / 2
        hole_d = self._num(model, "holeDiameter", 8)
        count = int(float(model.get("holeCount", 6)))
        if count < 0 or count > 16:
            raise KernelError("INVALID_PARAMETER", "法兰孔数量必须在 0 到 16 之间", operation="hole_wizard", featureId=context.feature_id("hole_wizard"))
        pitch_r = self._num(model, "pitchDiameter", 45) / 2
        if count and (pitch_r - hole_d / 2 <= shaft_r or pitch_r + hole_d / 2 >= flange_r):
            raise KernelError("FLANGE_HOLE_CONFLICT", "法兰孔会切入主轴或超出法兰边缘", operation="hole_wizard", featureId=context.feature_id("hole_wizard"), suggestion="增大法兰直径或调整孔径与节圆直径")
        if count > 1 and 2 * pitch_r * math.sin(math.pi / count) <= hole_d:
            raise KernelError("HOLE_OVERLAP", "法兰圆周阵列孔相互重叠", operation="hole_wizard", featureId=context.feature_id("hole_wizard"), suggestion="减小孔数量或孔径")
        shape = context.run("revolve", lambda: cq.Workplane("XY").circle(shaft_r).extrude(length))
        def create_flanges() -> Any:
            current = shape.union(cq.Workplane("XY").circle(flange_r).extrude(thick))
            return current.union(cq.Workplane("XY").circle(flange_r).extrude(thick).translate((0, 0, length - thick)))
        shape = context.run("flange", create_flanges)
        def cut_flange_holes() -> Any:
            current = shape
            for z in (0, length - thick):
                for index in range(count):
                    angle = math.tau * index / count
                    cutter = cq.Workplane("XY").center(math.cos(angle) * pitch_r, math.sin(angle) * pitch_r).circle(hole_d / 2).extrude(thick + 2).translate((0, 0, z - 1))
                    current = current.cut(cutter)
            return current
        shape = context.run("hole_wizard", cut_flange_holes)
        key_w = float(model.get("keyWidth", 8) or 0)
        key_d = float(model.get("keyDepth", 4) or 0)
        key_l = float(model.get("keyLength", 50) or 0)
        def cut_keyway() -> Any:
            if key_w <= 0 or key_d <= 0 or key_l <= 0:
                raise KernelError("KEYWAY_INVALID", "键槽尺寸必须大于零", operation="keyway")
            if key_l >= length or key_d >= shaft_d:
                raise KernelError("KEYWAY_INVALID", "键槽尺寸超过轴体", operation="keyway", suggestion="减小键槽长度或深度")
            key = cq.Workplane("XY").box(key_w, key_d, key_l, centered=(True, True, False)).translate((0, shaft_r - key_d / 2, (length - key_l) / 2))
            return shape.cut(key)
        shape = context.run("keyway", cut_keyway)
        return shape.val()

    def _build_gearbox(self, model: dict[str, Any], context: _BuildContext) -> Any:
        w, d, h = (self._num(model, key, default) for key, default in (("width", 160), ("depth", 120), ("height", 80)))
        wall = self._num(model, "wallThicknessBox", 6)
        radius = float(model.get("radius", 3) or 0)
        if 2 * wall >= min(w, d) or wall >= h:
            raise KernelError("WALL_TOO_THICK", "壳体壁厚无法形成内腔", operation="shell", suggestion="减小 wallThicknessBox")
        context.run("create_sketch", lambda: None, metadata=True)
        outer = context.run("extrude", lambda: cq.Workplane("XY").box(w, d, h, centered=(True, True, False)))
        inner = cq.Workplane("XY").box(w - 2 * wall, d - 2 * wall, h - wall, centered=(True, True, False)).translate((0, 0, wall))
        shape = context.run("shell", lambda: outer.cut(inner))
        hole_d = self._num(model, "holeDiameter", 10)
        ear_r = max(8.0, hole_d * 1.5)
        def add_bosses() -> Any:
            current = shape
            for x in (-w / 2 + ear_r, w / 2 - ear_r):
                for y in (-d / 2 + ear_r, d / 2 - ear_r):
                    boss = cq.Workplane("XY").center(x, y).circle(ear_r).extrude(wall * 1.5)
                    current = current.union(boss)
                    cutter = cq.Workplane("XY").center(x, y).circle(hole_d / 2).extrude(wall * 1.5 + 2).translate((0, 0, -1))
                    current = current.cut(cutter)
            return current
        shape = context.run("boss", add_bosses)
        def fillet_box() -> Any:
            if not radius:
                return shape
            try:
                return shape.edges("|Z").fillet(radius)
            except Exception as exc:
                raise KernelError("FILLET_FAILED", "壳体边缘圆角无法生成", operation="fillet", suggestion="减小圆角半径；若调整壁厚，先设 radius=0 验证内腔和安装座，再重新设置圆角") from exc
        shape = context.run("fillet", fillet_box)
        return shape.val()

    def validate(self, shape: Any) -> dict[str, Any]:
        self._require()
        shape = self._shape(shape)
        try:
            solids = shape.Solids()
            # Read bounds from analytic B-Rep geometry.  CadQuery's default
            # box can use attached triangulation and grow by mesh deflection,
            # which would make quality properties change after tessellation.
            from OCP.BRepBndLib import BRepBndLib  # type: ignore
            from OCP.Bnd import Bnd_Box  # type: ignore

            bounds = Bnd_Box()
            BRepBndLib.AddOptimal_s(shape.wrapped, bounds, False, False)
            xmin, ymin, zmin, xmax, ymax, zmax = bounds.Get()
            volume = float(shape.Volume())
            area = float(shape.Area())
            center = shape.Center()
            valid = bool(shape.isValid())
        except Exception as exc:
            raise KernelError("VALIDATION_FAILED", "无法读取 OCCT 实体属性", operation="validate") from exc
        return {
            "valid": valid,
            "solidCount": len(solids),
            "volumeMm3": volume,
            "outerEnvelopeVolumeMm3": float((xmax-xmin)*(ymax-ymin)*(zmax-zmin)),
            "areaMm2": area,
            "bboxMm": {"x": float(xmax-xmin), "y": float(ymax-ymin), "z": float(zmax-zmin)},
            "viewportBBoxMm": {"x": float(xmax-xmin), "y": float(zmax-zmin), "z": float(ymax-ymin)},
            "centerOfMassMm": {"x": float(center.x), "y": float(center.y), "z": float(center.z)},
            "cadBoundsMm": {"min": [float(xmin), float(ymin), float(zmin)], "max": [float(xmax), float(ymax), float(zmax)]},
            "units": "mm",
        }

    def tessellate(self, shape: Any) -> dict[str, Any]:
        self._require()
        shape = self._shape(shape)
        try:
            points, triangles = shape.tessellate(self.linear_tolerance, self.angular_tolerance)
        except Exception as exc:
            raise KernelError("TESSELLATION_FAILED", "无法从 B-Rep 生成视口网格", operation="tessellate") from exc
        vertices: list[list[float]] = []
        for point in points:
            # CAD is X/Y/Z; the viewport uses X/Z/-Y so its vertical axis is
            # CAD Z while preserving a right-handed visual coordinate frame.
            vertices.append([float(point.x), float(point.z), float(-point.y)])
        faces = [[int(a), int(b), int(c)] for a, b, c in triangles]
        normals: list[list[float]] = []
        for a, b, c in faces:
            p, q, r = (vertices[a], vertices[b], vertices[c])
            ux, uy, uz = q[0] - p[0], q[1] - p[1], q[2] - p[2]
            vx, vy, vz = r[0] - p[0], r[1] - p[1], r[2] - p[2]
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            length = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            normals.append([nx / length, ny / length, nz / length])
        edges: list[dict[str, Any]] = []
        for edge in shape.Edges():
            start, end, center = edge.startPoint(), edge.endPoint(), edge.Center()
            endpoints = sorted(tuple(round(float(getattr(point, axis)), 6) for axis in ("x", "y", "z")) for point in (start, end))
            payload = {"curve": str(edge.geomType()), "endpoints": endpoints, "length": round(float(edge.Length()), 6)}
            key = "edge:" + hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            edges.append({"key": key, "curve": str(edge.geomType()).lower(),
                          "start": [float(start.x), float(start.z), float(-start.y)],
                          "end": [float(end.x), float(end.z), float(-end.y)],
                          "midpoint": [float(center.x), float(center.z), float(-center.y)],
                          "lengthMm": float(edge.Length())})
        return {"vertices": vertices, "faces": faces, "normals": normals, "edges": edges,
                "units": "mm", "coordinateSystem": "viewport-x,z,-y"}

    def export(self, shape: Any, path: str | Path, format: str) -> Path:
        self._require()
        shape = self._shape(shape)
        target = Path(path)
        fmt = str(format).lower().lstrip(".")
        if fmt not in {"step", "stl"}:
            raise KernelError("UNSUPPORTED_EXPORT", f"不支持导出格式: {format}", operation="export", suggestion="使用 step 或 stl")
        info = self.validate(shape)
        if not info["valid"] or info["solidCount"] != 1:
            raise KernelError("INVALID_SOLID", "无效实体不能导出", operation="export")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.stem}-{uuid.uuid4().hex[:8]}.tmp{target.suffix}")
        try:
            if fmt == "step":
                status = shape.exportStep(str(temporary), unit="MM", outputUnit="MM")
                if int(status) != 1:
                    raise ValueError("STEP writer did not complete")
            else:
                written = shape.exportStl(str(temporary), tolerance=self.linear_tolerance, angularTolerance=self.angular_tolerance, ascii=False)
                if not written:
                    raise ValueError("STL writer did not complete")
            if not temporary.exists() or temporary.stat().st_size == 0:
                raise ValueError("export file is empty")
            temporary.replace(target)
        except Exception as exc:
            temporary.unlink(missing_ok=True)
            raise KernelError("EXPORT_FAILED", f"{fmt.upper()} 导出失败", operation="export") from exc
        if not target.exists() or target.stat().st_size == 0:
            raise KernelError("EXPORT_EMPTY", f"{fmt.upper()} 导出文件为空", operation="export")
        return target
