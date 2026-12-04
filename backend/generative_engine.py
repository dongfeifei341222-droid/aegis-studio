"""Execute a validated generated feature DAG against real OCCT B-Reps.

No model-generated Python or selectors reach the kernel.  Whitelisted
operations build shapes, and all view/export/property outputs share one shape.
"""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import logging
import math
from pathlib import Path
import time
from typing import Any, Iterable, Mapping
import uuid

from .engine import EXPORT_DIR, _kernel_lock, adapter
from .geometry_checks import hole_instances
from .geometry_checks import verify as verify_dimensions
from .mesh_export import write_3mf, write_glb
from .repair import heal_shape
from .views import render_three_views
from .generative_schema import GenericDocument, GenericFeature, design_hash, resolve_document_parameters, resolve_params, topological_features, validate_generic_document
from .kernel import KernelError
from .kernel.cadquery_occt import cq
from OCP.BRepOffset import BRepOffset_Skin
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffsetShape
from OCP.GeomAbs import GeomAbs_Arc

log = logging.getLogger("aegis.generated")
CACHE_LIMIT = 128
_shape_cache: OrderedDict[str, Any] = OrderedDict()
_cache_hits = 0
_cache_misses = 0


def _edge_key(edge: Any) -> str:
    """Stable enough topology signature for the current design revision.

    It deliberately uses geometric evidence rather than an OCCT array index.
    The key is regenerated after a topology change and can therefore be
    resolved (or rejected as ambiguous) before an edit is committed.
    """
    points = [edge.startPoint(), edge.endPoint()]
    endpoints = sorted(tuple(round(float(getattr(point, axis)), 6) for axis in ("x", "y", "z")) for point in points)
    payload = {"curve": str(edge.geomType()), "endpoints": endpoints, "length": round(float(edge.Length()), 6)}
    return "edge:" + hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def topology_edges(shape: Any) -> list[dict[str, Any]]:
    """Expose selectable B-Rep edges alongside the viewport mesh."""
    result: list[dict[str, Any]] = []
    for edge in shape.Edges():
        key = _edge_key(edge)
        start, end, center = edge.startPoint(), edge.endPoint(), edge.Center()
        result.append({"key": key, "curve": str(edge.geomType()).lower(),
                       "start": [float(start.x), float(start.z), float(-start.y)],
                       "end": [float(end.x), float(end.z), float(-end.y)],
                       "midpoint": [float(center.x), float(center.z), float(-center.y)],
                       "lengthMm": float(edge.Length())})
    return result


def clear_generated_cache() -> None:
    global _cache_hits, _cache_misses
    with _kernel_lock:
        _shape_cache.clear()
        _cache_hits = 0
        _cache_misses = 0


def generated_cache_info() -> dict[str,Any]:
    with _kernel_lock:
        lookups = _cache_hits + _cache_misses
        return {"entries":len(_shape_cache),"maxEntries":CACHE_LIMIT,"hits":_cache_hits,"misses":_cache_misses,"lookups":lookups,"hitRate":round(_cache_hits/lookups,4) if lookups else 0.0}


def _hash(op: str, params: dict[str,Any], parent_hashes: list[str]) -> str:
    payload = {"op":op,"params":params,"parents":parent_hashes,"kernel":adapter.versions,"executorVersion":2}
    return hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def _selected(workplane: Any, selector: str) -> Any:
    if selector == "all": return workplane.edges()
    if selector == "vertical": return workplane.edges("|Z")
    return workplane.faces(">Z" if selector == "top" else "<Z").edges()


def _selected_edge(shape: Any, key: str, feature: GenericFeature, op: str) -> Any:
    matches = [edge for edge in shape.Edges() if _edge_key(edge) == key]
    if not matches:
        raise KernelError("REFERENCE_LOST", "目标边在当前模型版本中不存在", featureId=feature.id, operation=op,
                          suggestion="重新在模型上选择目标边")
    if len(matches) > 1:
        raise KernelError("REFERENCE_AMBIGUOUS", "目标边对应多个几何候选", featureId=feature.id, operation=op,
                          suggestion="重新选择目标边，或增加相邻面约束")
    return matches[0]


def _resample_closed(section: list[list[float]], count: int) -> list[tuple[float, float]]:
    """Resample a closed polygon to ``count`` points, keeping its corners.

    A plain arc-length resample would cut the corners of a rectangle, so when
    there are enough samples the points are distributed per edge (at least one
    per edge) which preserves every original vertex; below that density the
    polygon is sampled uniformly along its perimeter instead.
    """

    points = [(float(x), float(y)) for x, y in section]
    if len(points) == count:
        return points

    lengths: list[float] = []
    for index, (x, y) in enumerate(points):
        nx, ny = points[(index + 1) % len(points)]
        lengths.append(math.hypot(nx - x, ny - y))
    perimeter = sum(lengths)
    if perimeter <= 1e-12:
        raise KernelError("LOFT_FAILED", "放样截面退化为一点", operation="loft",
                          suggestion="给截面足够大的尺寸，或检查坐标是否全部相同")

    def point_on_edge(index: int, ratio: float) -> tuple[float, float]:
        x0, y0 = points[index]
        x1, y1 = points[(index + 1) % len(points)]
        return (x0 + (x1 - x0) * ratio, y0 + (y1 - y0) * ratio)

    if count < len(points):
        step = perimeter / count
        result: list[tuple[float, float]] = []
        target = 0.0
        index = 0
        travelled = 0.0
        for _ in range(count):
            while travelled + lengths[index] < target and index < len(points) - 1:
                travelled += lengths[index]
                index += 1
            segment = lengths[index]
            ratio = 0.0 if segment <= 1e-12 else min(max((target - travelled) / segment, 0.0), 1.0)
            result.append(point_on_edge(index, ratio))
            target += step
        return result

    # Enough samples: every edge keeps its start vertex, remainder samples fill
    # the longest edges first, which keeps spacing close to uniform.
    quotas = [max(1, int(round(count * length / perimeter))) for length in lengths]
    while sum(quotas) > count:
        index = max(range(len(quotas)), key=lambda i: (quotas[i], lengths[i]))
        quotas[index] -= 1
    while sum(quotas) < count:
        index = max(range(len(quotas)), key=lambda i: lengths[i] / quotas[i])
        quotas[index] += 1

    result = []
    for index, quota in enumerate(quotas):
        for step in range(quota):
            result.append(point_on_edge(index, step / quota))
    return result


def _operation(feature: GenericFeature, p: dict[str,Any], parents: list[Any]) -> Any:
    op = feature.op
    if op == "box":
        return cq.Workplane("XY").box(p["width"],p["depth"],p["height"],centered=(True,True,False)).val().translate(p["position"])
    if op == "cylinder":
        vectors = {"X":(1,0,0),"Y":(0,1,0),"Z":(0,0,1)}
        return cq.Solid.makeCylinder(p["diameter"]/2,p["height"],cq.Vector(*p["position"]),cq.Vector(*vectors[p["axis"]]))
    if op == "polygon_extrude":
        return cq.Workplane("XY").polyline([tuple(pt) for pt in p["points"]]).close().extrude(p["height"]).val().translate(p["position"])
    if op == "loft":
        # Closed polygons at increasing Z; the loft blends them, which is what
        # tapered or organic concept bodies (housings, fairings, car shells)
        # need and what single primitives cannot express.
        #
        # Sections may have different point counts (a 48-gon circle fading into
        # a 4-point rectangle is the normal concept-modelling case), so every
        # section is resampled along its own perimeter to a common count. That
        # keeps the wire topology identical, which is what makeLoft needs.
        sections = p["sections"]
        target = max(len(section) for section in sections)
        target = min(max(target, 12), 128)
        resampled = [_resample_closed(section, target) for section in sections]
        wires = [
            cq.Wire.makePolygon(
                [cq.Vector(float(x), float(y), float(z)) for x, y in section],
                close=True,
            )
            for section, z in zip(resampled, p["levels"])
        ]
        try:
            lofted = cq.Solid.makeLoft(wires, ruled=False)
        except Exception as exc:
            raise KernelError("LOFT_FAILED", "放样未生成有效实体", featureId=feature.id, operation=op,
                              suggestion="检查截面绕向与自交、截面是否随高度急剧偏移；差异过大时补中间截面") from exc
        if lofted is None or lofted.isNull() or not lofted.isValid() or len(lofted.Solids()) != 1:
            raise KernelError("LOFT_FAILED", "放样未生成有效的单一实体", featureId=feature.id, operation=op,
                              suggestion="检查各截面是否同向闭合、相邻截面是否过大偏移；必要时把截面拆成两段 loft")
        return lofted.translate(p["position"])
    if op == "sweep":
        # A closed section carried along a polyline: pipes, rails, handles,
        # cable ducts and bezels, which neither extrude nor loft expresses.
        profile = cq.Workplane("XY").polyline([tuple(pt) for pt in p["profile"]]).close().wire().val()
        path = cq.Wire.makePolygon(
            [cq.Vector(float(x), float(y), float(z)) for x, y, z in p["path"]], close=False
        )
        try:
            # Mitered ("right") corners keep a polyline sweep valid at sharp
            # bends; Frenet framing leaves an invalid B-Rep at right angles.
            swept = cq.Solid.sweep(profile, [], path, makeSolid=True, isFrenet=False,
                                   transitionMode="right")
        except Exception as exc:
            raise KernelError("SWEEP_FAILED", "扫掠未生成有效实体", featureId=feature.id, operation=op,
                              suggestion="检查截面是否垂直于路径起点、路径是否自交或急转弯；也可改用 loft 分层描述") from exc
        if swept is None or swept.isNull() or not swept.isValid() or len(swept.Solids()) != 1:
            raise KernelError("SWEEP_FAILED", "扫掠未生成有效的单一实体", featureId=feature.id, operation=op,
                              suggestion="缩小截面、去掉路径上的重合点，或让路径起点在截面平面上")
        return swept.translate(p["position"])
    if op == "offset":
        maker = BRepOffsetAPI_MakeOffsetShape()
        try:
            maker.PerformByJoin(parents[0].wrapped, float(p["distance"]), 1e-5,
                                BRepOffset_Skin, False, False, GeomAbs_Arc)
            done = maker.IsDone()
            offset_shape = cq.Shape.cast(maker.Shape()) if done else None
        except Exception as exc:
            raise KernelError("OFFSET_FAILED", "偏置运算未完成", featureId=feature.id, operation=op,
                              suggestion="减小偏置距离；向内偏置过大时实体会消失") from exc
        if offset_shape is None or offset_shape.isNull() or not offset_shape.isValid() \
                or len(offset_shape.Solids()) != 1 or offset_shape.Volume() <= 0:
            raise KernelError("OFFSET_FAILED", "偏置未生成有效的单一实体", featureId=feature.id, operation=op,
                              suggestion="减小偏置距离，或改用 shell 生成等壁厚结构")
        return offset_shape
    if op == "revolve_profile":
        return cq.Workplane("XZ").polyline([tuple(pt) for pt in p["points"]]).close().revolve(360,(0,0),(0,1)).val().translate(p["position"])
    if op == "union": return parents[0].fuse(*parents[1:]).clean()
    if op == "external_thread":
        pitch, length, radius = p["pitch"], p["length"], p["diameter"] / 2
        depth, overshoot = 0.613434661 * pitch, 0.08 * pitch
        # A truncated 60-degree V groove, swept for one extra turn at each
        # end, then clipped to the exact user-selected threaded length.
        z = -pitch
        path = cq.Wire.makeHelix(pitch, length + 2 * pitch, radius,
                                 center=cq.Vector(0, 0, z), lefthand=p["handedness"] == "left")
        half_width = pitch / 12 + (depth + overshoot) / math.sqrt(3)
        profile = cq.Workplane("XZ").polyline([
            (radius + overshoot, z - half_width), (radius - depth, z - pitch / 12),
            (radius - depth, z + pitch / 12), (radius + overshoot, z + half_width),
        ]).close()
        # Offset the helix phase away from the cylinder seam/end-plane
        # coincidence. OCCT can otherwise return an empty or unchanged cut.
        phase = 17 if p["handedness"] == "right" else -17
        tool = profile.sweep(path, isFrenet=True).val().rotate((0, 0, 0), (0, 0, 1), phase)
        clip = cq.Workplane("XY").box(p["diameter"] + 2 * pitch, p["diameter"] + 2 * pitch,
                                       length, centered=(True, True, False)).val()
        # Three bounded seam placements use the identical diameter/pitch/length
        # and tooth profile. Never replace a failed thread by a smooth shank.
        expected_removal = math.pi * radius * depth * length
        for phase_offset in (0.25, 0.618, 0.137):
            try:
                cutter = tool.translate((0, 0, pitch * phase_offset)).intersect(clip)
                shape = parents[0].cut(cutter, tol=1e-6).clean()
                removed = parents[0].Volume() - shape.Volume()
                if len(shape.Solids()) == 1 and shape.isValid() and 0.4 * expected_removal < removed < 1.5 * expected_removal:
                    return shape
            except Exception:
                continue
        raise KernelError("THREAD_FAILED", "螺纹切除未生成有效的单一实体", featureId=feature.id, operation=op,
                          suggestion="检查螺距和螺纹长度，减少圈数后重试；未替换为光杆")
    if op == "cut":
        base_volume=float(parents[0].Volume())
        shape=parents[0].cut(parents[1]).clean()
        removed_volume=base_volume-float(shape.Volume())
        if removed_volume<=max(1e-7,base_volume*1e-10):
            raise KernelError("CUT_NO_EFFECT","切除工具没有从输入零件移除材料",featureId=feature.id,operation=op,suggestion="检查刀具坐标、轴向和深度；通孔刀具必须穿过对应实体，不能只与外表面相切")
        return shape
    if op == "intersect": return parents[0].intersect(parents[1]).clean()
    if op == "transform":
        shape = parents[0]
        for i,axis in enumerate(((1,0,0),(0,1,0),(0,0,1))):
            if p["rotation"][i]: shape = shape.rotate((0,0,0),axis,p["rotation"][i])
        return shape.translate(p["translation"])
    if op in {"fillet","chamfer","shell"}:
        if len(parents[0].Solids()) != 1:
            raise KernelError("MULTI_SOLID_OPERATION", "圆角、倒角及抽壳需作用于单实体",featureId=feature.id,operation=op)
        plane = cq.Workplane(obj=parents[0])
        if op == "shell": return plane.faces(">Z" if p["openFace"] == "top" else "<Z").shell(-p["thickness"],kind="intersection").val()
        selected = cq.Workplane(obj=parents[0]).newObject([_selected_edge(parents[0], p["edgeKey"], feature, op)]) if "edgeKey" in p else _selected(plane,p["selector"])
        if not selected.vals(): raise KernelError("SELECTOR_EMPTY", "所选方向没有可用边",featureId=feature.id,operation=op,suggestion="更换边选择条件或检查输入实体")
        return (selected.fillet(p["radius"]) if op == "fillet" else selected.chamfer(p["distance"])).val()
    if op == "linear_pattern":
        copies = [parents[0].translate(tuple(n*s for s in p["step"])) for n in range(1,p["count"])]
        return parents[0].fuse(*copies).clean()
    if op == "circular_pattern":
        center = p["center"]; axis = "XYZ".index(p["axis"])
        endpoint = list(center); endpoint[axis] += 1
        increment = p["angle"]/(p["count"] if p["angle"] == 360 else p["count"]-1)
        copies = [parents[0].rotate(tuple(center),tuple(endpoint),n*increment) for n in range(1,p["count"])]
        return parents[0].fuse(*copies).clean()
    raise KernelError("UNSUPPORTED_OPERATION",f"不支持操作 {op}",featureId=feature.id,operation=op)


def _state(feature: GenericFeature, state: str = "pending", **values: Any) -> dict[str,Any]:
    return {"id":feature.id,"op":feature.op,"state":state,"kind":"geometry","kernelExecution":"feature-graph","cacheHit":False,"elapsedMs":0.0,**values}


def execute_graph(document: GenericDocument, *, cache_context: Mapping[str,str] | None = None) -> tuple[Any,list[dict[str,Any]]]:
    """Return the final shape and per-node states; callers hold kernel lock."""
    global _cache_hits, _cache_misses
    adapter._require()
    resolved_parameters=resolve_document_parameters(document)
    shapes: dict[str,Any] = {}; hashes: dict[str,str] = {}
    states = {f.id:_state(f,"suppressed" if f.suppressed else "pending") for f in document.features}
    for feature in topological_features(document):
        if feature.suppressed: continue
        start = time.perf_counter()
        try:
            params = resolve_params(feature,resolved_parameters)
            key = _hash(feature.op,params,[hashes[i] for i in feature.inputs])
            if cache_context is not None:
                # Parametric compiler/solver/reference versions form an additional
                # namespace; legacy v2.0 callers retain their existing cache keys.
                key = hashlib.sha256(json.dumps({"geometry":key,"designContext":cache_context[feature.id]},sort_keys=True).encode()).hexdigest()
            cached = key in _shape_cache
            if cached:
                _cache_hits += 1
                shape = _shape_cache[key].copy()
                _shape_cache.move_to_end(key)
            else:
                _cache_misses += 1
                shape = _operation(feature,params,[shapes[i] for i in feature.inputs])
                info = adapter.validate(shape)
                if not info["valid"] or info["solidCount"] < 1 or info["volumeMm3"] <= 0:
                    raise KernelError({"fillet":"FILLET_FAILED","chamfer":"CHAMFER_FAILED","shell":"SHELL_FAILED","external_thread":"THREAD_FAILED"}.get(feature.op,"INVALID_SOLID"),"该操作没有生成有效的非空实体",featureId=feature.id,operation=feature.op,suggestion="检查切除是否删空、交集或轮廓的闭合关系")
                bounds = info["cadBoundsMm"]
                if any(info["bboxMm"][axis] > 2000+1e-6 for axis in "xyz") or any(abs(v)>2000+1e-6 for xyz in bounds.values() for v in xyz):
                    raise KernelError("EXTENT_LIMIT","实际实体超出 2000 mm 工程范围",featureId=feature.id,operation=feature.op)
                _shape_cache[key] = shape.copy()
                while len(_shape_cache)>CACHE_LIMIT: _shape_cache.popitem(last=False)
            shapes[feature.id],hashes[feature.id] = shape,key
            states[feature.id] = _state(feature,"succeeded",cacheHit=cached,elapsedMs=round((time.perf_counter()-start)*1000,3),shapeHash=key,solidCount=len(shape.Solids()))
        except Exception as exc:
            states[feature.id] = _state(feature,"failed",elapsedMs=round((time.perf_counter()-start)*1000,3))
            error = exc if isinstance(exc,KernelError) else KernelError({"fillet":"FILLET_FAILED","chamfer":"CHAMFER_FAILED","shell":"SHELL_FAILED","external_thread":"THREAD_FAILED"}.get(feature.op,"OPERATION_FAILED"),f"特征 {feature.label or feature.id} 的 {feature.op} 操作失败",featureId=feature.id,operation=feature.op,suggestion="减小半径/壁厚，检查相交或输入轮廓；失败不会替换为简化模型")
            error.featureId = error.featureId or feature.id
            error.operation = error.operation or feature.op
            error.featureStates = [states[f.id] for f in document.features]
            log.info("generated failure featureId=%s operation=%s cause=%s",feature.id,feature.op,exc)
            raise error from exc
    return shapes[document.outputId],[states[f.id] for f in document.features]


def _disconnected_summary(shape: Any) -> str:
    """Describe up to four separate solids by size and position."""

    try:
        solids = list(shape.Solids())
    except Exception:  # pragma: no cover - defensive
        return ""
    if len(solids) < 2:
        return ""
    parts = []
    for solid in solids[:4]:
        try:
            box = solid.BoundingBox()
            parts.append(
                f"({box.xlen:.1f}×{box.ylen:.1f}×{box.zlen:.1f} @ "
                f"{box.xmin:.1f},{box.ymin:.1f},{box.zmin:.1f})"
            )
        except Exception:  # pragma: no cover - defensive
            continue
    if len(solids) > 4:
        parts.append(f"…另 {len(solids) - 4} 个")
    return "独立实体尺寸/位置：" + "、".join(parts) if parts else ""


def _export_multi_body(shape: Any, target: Path, fmt: str) -> None:
    """Write a multi-solid result as one compound file (kernel export is single-solid)."""

    compound = cq.Compound.makeCompound(list(shape.Solids()))
    temporary = target.with_name(f".{target.stem}-{uuid.uuid4().hex[:8]}.tmp{target.suffix}")
    try:
        if fmt == "step":
            status = compound.exportStep(str(temporary), unit="MM", outputUnit="MM")
            if int(status) != 1:
                raise ValueError("STEP writer did not complete")
        else:
            written = compound.exportStl(
                str(temporary),
                tolerance=adapter.linear_tolerance,
                angularTolerance=adapter.angular_tolerance,
                ascii=False,
            )
            if not written:
                raise ValueError("STL writer did not complete")
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise ValueError("export file is empty")
        temporary.replace(target)
    except Exception as exc:  # pragma: no cover - surfaces as a kernel error
        temporary.unlink(missing_ok=True)
        raise KernelError("EXPORT_FAILED", f"{fmt.upper()} 多实体导出失败", operation="export") from exc


def build_generated(document: GenericDocument | Mapping[str,Any], exports: Iterable[str] = ("mesh",), *, multi_body: bool = False) -> dict[str,Any]:
    document = validate_generic_document(document)
    if isinstance(exports,str): raise ValueError("exports 必须是格式列表")
    formats = list(dict.fromkeys(exports))
    if any(fmt not in {"mesh","step","stl","glb","3mf","svg"} for fmt in formats): raise ValueError("非法导出格式")
    start, build_id = time.perf_counter(),uuid.uuid4().hex[:12]
    mesh: dict[str,Any] = {"vertices":[],"faces":[],"normals":[],"units":"mm"}
    parts: list[dict[str,Any]] = []
    warnings: list[str] = []
    stats: dict[str,Any] = {"valid":False,"solidCount":0,"volumeMm3":None,"bboxMm":None,"viewportBBoxMm":None,"units":"mm"}
    feature_states = [_state(f,"suppressed" if f.suppressed else "pending") for f in document.features]
    files: dict[str,str] = {}; diagnostics: list[dict[str,Any]] = []
    dimension_checks: dict[str,Any] | None = None
    written: list[Path] = []; pending: list[Path] = []; status = "error"
    timings = {"featureGraphMs":0.0,"validationMs":0.0,"dimensionCheckMs":0.0,"meshMs":0.0,"exportMs":0.0}
    try:
        with _kernel_lock:
            stage_start = time.perf_counter()
            shape, feature_states = execute_graph(document)
            timings["featureGraphMs"] = round((time.perf_counter()-stage_start)*1000,3)
            stage_start = time.perf_counter()
            final_info = adapter.validate(shape)
            if not final_info["valid"] or final_info["solidCount"] < 1 or final_info["volumeMm3"] <= 0:
                raise KernelError("INVALID_SOLID", "构建没有生成有效的非空实体", featureId=document.outputId, operation="validate", suggestion="检查切除是否删空、轮廓是否闭合")
            if final_info["solidCount"] != 1 and not multi_body:
                # Name what is actually disconnected so a repair has something to act on.
                detail = _disconnected_summary(shape)
                raise KernelError("FINAL_MULTI_SOLID", f"最终输出必须是一个有效的连通实体（当前 {final_info['solidCount']} 个实体）" + ("；" + detail if detail else ""), featureId=document.outputId, operation="validate", suggestion="把分离部分 union 到主体上，或补连接筋/加搭接；也可作为装配体（/api/assembly/build）分别建模，或用 multi_body=true 按多实体返回")
            stats.update(final_info)
            timings["validationMs"] = round((time.perf_counter()-stage_start)*1000,3)
            stage_start = time.perf_counter()
            healed = heal_shape(shape)
            healing: dict[str, Any] = {key: value for key, value in healed.items() if key != "shape"}
            if healed["changed"]:
                shape = healed["shape"]
                final_info = adapter.validate(shape)
                stats.update(final_info)
                warnings.append(
                    f"已自动闭合 {healed['freeEdgesBefore']} 条自由边（体积变化 {healed['volumeRatioChange'] * 100:.3f}%），导出的仍是这一个实体"
                )
            elif healed["attempted"]:
                warnings.append(f"拓扑修补未采用：{healed['reason']}；验收会如实报告自由边数量")
            stats["healing"] = healing
            try:
                dimension_checks = verify_dimensions(document.model_dump(mode="json"), shape, known_valid=bool(final_info["valid"]), multi_body=multi_body)
            except Exception:
                log.exception("dimension check failure buildId=%s",build_id)
                dimension_checks = {"status":"error","passed":0,"failed":0,"unverified":0,"checks":[],"measurements":{}}
            timings["dimensionCheckMs"] = round((time.perf_counter()-stage_start)*1000,3)
            stage_start = time.perf_counter()
            mesh = adapter.tessellate(shape)
            mesh["edges"] = topology_edges(shape)
            if multi_body and len(shape.Solids()) > 1:
                parts = []
                for index, solid in enumerate(shape.Solids(), start=1):
                    try:
                        part_mesh = adapter.tessellate(solid)
                    except KernelError:  # pragma: no cover - a part that cannot mesh
                        continue
                    parts.append({"id": f"part{index}", "mesh": part_mesh})
            timings["meshMs"] = round((time.perf_counter()-stage_start)*1000,3)
            stage_start = time.perf_counter()
            for fmt in formats:
                if fmt == "mesh": continue
                target = EXPORT_DIR/f"{build_id}.{fmt}"
                temporary = EXPORT_DIR/f"{build_id}.partial.{fmt}"
                pending.append(temporary)
                if fmt in {"glb", "3mf"}:
                    if fmt == "glb":
                        write_glb(mesh, temporary)
                    else:
                        write_3mf(mesh, temporary, name=document.name)
                elif fmt == "svg":
                    temporary.write_text(
                        render_three_views(shape, title=document.name, holes=hole_instances(document.model_dump(mode="json"))), encoding="utf-8"
                    )
                elif multi_body and len(shape.Solids()) > 1:
                    _export_multi_body(shape, temporary, fmt)
                else:
                    adapter.export(shape,temporary,fmt)
                temporary.replace(target)
                written.append(target)
                files[fmt] = f"/api/export/{build_id}?format={fmt}"
            timings["exportMs"] = round((time.perf_counter()-stage_start)*1000,3)
            status = "ok"
    except KernelError as error:
        if error.featureStates: feature_states = error.featureStates
        elif error.featureId: feature_states = [{**s,"state":"failed" if s["id"]==error.featureId else s["state"]} for s in feature_states]
        diagnostics.append({**error.as_dict(),"severity":"error"})
    except Exception:
        log.exception("generated build failure buildId=%s",build_id)
        diagnostics.append({"code":"BUILD_FAILED","severity":"error","featureId":None,"operation":"build","message":"生成式建模未完成","suggestion":"保存文档并检查服务日志"})
    finally:
        for path in pending: path.unlink(missing_ok=True)
        if status != "ok":
            for path in written: path.unlink(missing_ok=True)
            files = {}; mesh = {"vertices":[],"faces":[],"normals":[],"units":"mm"}
            stats = {"valid":False,"solidCount":0,"volumeMm3":None,"bboxMm":None,"viewportBBoxMm":None,"units":"mm"}
    stats.update(buildMs=round((time.perf_counter()-start)*1000,3),vertices=len(mesh["vertices"]),triangles=len(mesh["faces"]),tolerance=document.tolerance,designHash=design_hash(document),meshLinearToleranceMm=adapter.linear_tolerance,meshAngularToleranceRad=adapter.angular_tolerance,cacheHits=sum(bool(s["cacheHit"]) for s in feature_states),cacheEntries=len(_shape_cache))
    stats["timings"] = timings
    state_by_id = {s["id"]:s["state"] for s in feature_states}
    features = [{**f.model_dump(mode="json"),"state":state_by_id[f.id]} for f in document.features]
    return {"id":build_id,"template":"generated","engine":"cadquery-occt" if adapter.available else "unavailable","status":status,"mesh":mesh,"parts":parts,"features":features,"featureStates":feature_states,"warnings":warnings,"diagnostics":diagnostics,"dimensionChecks":dimension_checks,"files":files,"stats":stats,"resolvedParameters":resolve_document_parameters(document),"document":document.model_dump(mode="json")}
