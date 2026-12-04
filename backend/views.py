"""Orthographic wireframe views (front / top / left) as a standalone SVG sheet.

Line drawing, not a drafting engine: every B-Rep edge is sampled and projected,
so hidden lines are shown (no HLR). Dimensions are real dimension lines for the
overall extents, and the top view carries hole callouts (diameter + X/Y from the
part origin) when the document declares cylindrical cuts. Anything that cannot
be measured is simply left off the sheet instead of being estimated.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GCPnts import GCPnts_QuasiUniformAbscissa

PAGE_WIDTH = 1180
PAGE_HEIGHT = 460
PANEL_WIDTH = 380
PANEL_HEIGHT = 360
MARGIN = 20
DIM_GAP = 18.0
HOLE_LIMIT = 8
CURVE_SAMPLES = 24


def _edge_points(edge: Any) -> list[tuple[float, float, float]]:
    kind = str(edge.geomType()).upper()
    count = 2 if kind == "LINE" else CURVE_SAMPLES
    adaptor = BRepAdaptor_Curve(edge.wrapped)
    try:
        sampler = GCPnts_QuasiUniformAbscissa(adaptor, count)
        if not sampler.IsDone():
            raise ValueError("sampler not done")
        params = [sampler.Parameter(index) for index in range(1, sampler.NbPoints() + 1)]
    except Exception:  # pragma: no cover - degenerate edge fallback
        start, end = edge.startPoint(), edge.endPoint()
        return [(start.x, start.y, start.z), (end.x, end.y, end.z)]
    points = []
    for parameter in params:
        point = adaptor.Value(parameter)
        points.append((float(point.X()), float(point.Y()), float(point.Z())))
    return points


def _project(points: Iterable[tuple[float, float, float]], plane: str) -> list[tuple[float, float]]:
    if plane == "top":  # looking down -Z: x right, y up
        return [(x, y) for x, y, _ in points]
    if plane == "front":  # looking along +Y: x right, z up
        return [(x, z) for x, _, z in points]
    return [(y, z) for _, y, z in points]  # left view


def _lines(shape: Any, plane: str) -> list[list[tuple[float, float]]]:
    lines = []
    for edge in shape.Edges():
        try:
            projected = _project(_edge_points(edge), plane)
        except Exception:  # pragma: no cover - skip unreadable edge
            continue
        if len(projected) >= 2:
            lines.append(projected)
    return lines


def _fmt(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".")


def _arrow_tick(x: float, y: float, dx: float, dy: float) -> str:
    return f'<path d="M{x:.2f},{y:.2f} l{dx:.2f},{dy:.2f}" stroke="#1b2733" stroke-width="0.9"/>'


def _dimension_line(
    start: tuple[float, float],
    end: tuple[float, float],
    label: str,
    *,
    vertical: bool,
    text_side: int = 1,
) -> str:
    """Dimension line with ticks at both ends and the value beside it."""

    (x1, y1), (x2, y2) = start, end
    if vertical:
        middle = ((x1 + x2) / 2, (y1 + y2) / 2)
        text = (
            f'<text x="{middle[0] + 4 * text_side:.2f}" y="{middle[1]:.2f}" class="dim" '
            f'text-anchor="{"start" if text_side > 0 else "end"}">{label}</text>'
        )
        ticks = _arrow_tick(x1, y1, 4, 4) + _arrow_tick(x1, y1, -4, 4) + _arrow_tick(x2, y2, 4, -4) + _arrow_tick(x2, y2, -4, -4)
    else:
        middle = ((x1 + x2) / 2, (y1 + y2) / 2)
        text = (
            f'<text x="{middle[0]:.2f}" y="{middle[1] - 4 * text_side:.2f}" class="dim" '
            f'text-anchor="middle">{label}</text>'
        )
        ticks = _arrow_tick(x1, y1, 4, 4) + _arrow_tick(x1, y1, 4, -4) + _arrow_tick(x2, y2, -4, 4) + _arrow_tick(x2, y2, -4, -4)
    return (
        f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="#1b2733" stroke-width="0.7"/>'
        + ticks
        + text
    )


def _panel(
    lines: list[list[tuple[float, float]]],
    box: tuple[float, float, float, float],
    title: str,
    extents: tuple[float, float],
    *,
    holes: Sequence[Mapping[str, Any]] = (),
) -> str:
    min_x, min_y, max_x, max_y = box
    span_x = max(max_x - min_x, 1e-6)
    span_y = max(max_y - min_y, 1e-6)
    scale = min((PANEL_WIDTH - 2 * MARGIN) / span_x, (PANEL_HEIGHT - 2 * MARGIN) / span_y)
    offset_x = MARGIN + ((PANEL_WIDTH - 2 * MARGIN) - span_x * scale) / 2
    offset_y = MARGIN + ((PANEL_HEIGHT - 2 * MARGIN) - span_y * scale) / 2

    def to_page(point: tuple[float, float]) -> tuple[float, float]:
        # SVG y grows downward, so flip the vertical axis of the model.
        return (
            offset_x + (point[0] - min_x) * scale,
            offset_y + (max_y - point[1]) * scale,
        )

    paths = []
    for line in lines:
        coords = " ".join(f"{x:.2f},{y:.2f}" for x, y in (to_page(point) for point in line))
        paths.append(f'<polyline points="{coords}" fill="none" stroke="#1b2733" stroke-width="0.7"/>')

    body: list[str] = []
    if holes:
        dim_y = max_y - DIM_GAP / scale  # dimension chain just below the bottom edge
        dim_x = min_x + DIM_GAP / scale  # and to the right of the left edge
        for index, hole in enumerate(holes):
            centre = (float(hole["x"]), float(hole["y"]))
            diameter = float(hole["diameterMm"])
            page_x, page_y = to_page(centre)
            body.append(
                f'<line x1="{page_x - 4:.2f}" y1="{page_y:.2f}" x2="{page_x + 4:.2f}" y2="{page_y:.2f}" stroke="#b23a48" stroke-width="0.8"/>'
                f'<line x1="{page_x:.2f}" y1="{page_y - 4:.2f}" x2="{page_x:.2f}" y2="{page_y + 4:.2f}" stroke="#b23a48" stroke-width="0.8"/>'
                f'<text x="{page_x + 5:.2f}" y="{page_y - 5:.2f}" class="hole">Ø{_fmt(diameter)}</text>'
            )
            chain = to_page((centre[0], dim_y))
            body.append(
                f'<line x1="{page_x:.2f}" y1="{page_y + 5:.2f}" x2="{chain[0]:.2f}" y2="{chain[1]:.2f}" '
                'stroke="#9aa7b4" stroke-width="0.5" stroke-dasharray="5 4"/>'
            )
            body.append(_dimension_line((page_x, chain[1]), (to_page((min_x, dim_y))[0], chain[1]), _fmt(centre[0] - min_x), vertical=False, text_side=-1))
            chain_side = to_page((dim_x, centre[1]))
            body.append(
                f'<line x1="{page_x - 5:.2f}" y1="{page_y:.2f}" x2="{chain_side[0]:.2f}" y2="{chain_side[1]:.2f}" '
                'stroke="#9aa7b4" stroke-width="0.5" stroke-dasharray="5 4"/>'
            )
            body.append(_dimension_line((chain_side[0], chain_side[1]), (chain_side[0], to_page((dim_x, min_y))[1]), _fmt(centre[1] - min_y), vertical=True, text_side=-1))
            if index + 1 >= HOLE_LIMIT:
                body.append(
                    f'<text x="{PANEL_WIDTH / 2:.2f}" y="{PANEL_HEIGHT - 26:.2f}" text-anchor="middle" class="note">'
                    f"孔位标注仅显示前 {HOLE_LIMIT} 处</text>"
                )
                break

    width_label, height_label = (_fmt(extents[0]), _fmt(extents[1]))
    bottom = PANEL_HEIGHT - 12
    right = PANEL_WIDTH - 12
    body.append(
        _dimension_line(
            (to_page((min_x, min_y))[0], bottom),
            (to_page((max_x, max_y))[0], bottom),
            width_label,
            vertical=False,
        )
    )
    body.append(
        _dimension_line(
            (right, to_page((min_x, min_y))[1]),
            (right, to_page((max_x, max_y))[1]),
            height_label,
            vertical=True,
        )
    )
    return (
        f'<g class="view-{title_key(title)}">'
        f'<rect x="1" y="1" width="{PANEL_WIDTH - 2}" height="{PANEL_HEIGHT - 2}" fill="#ffffff" stroke="#c9d3dd"/>'
        f'<text x="{PANEL_WIDTH / 2}" y="20" text-anchor="middle" class="view-title">{title}</text>'
        + "".join(paths)
        + "".join(body)
        + "</g>"
    )


def title_key(title: str) -> str:
    return {"主视图": "front", "俯视图": "top", "左视图": "side"}.get(title, "other")


def render_three_views(
    shape: Any,
    *,
    title: str = "",
    scale_note: str = "",
    units: str = "mm",
    holes: Sequence[Mapping[str, Any]] | None = None,
) -> str:
    """Return one SVG document with three orthographic wireframe views.

    ``holes`` carries measured hole positions (``{"diameterMm", "x", "y"}``) so the
    top view can show callouts and coordinates; omit it and the sheet stays a
    plain wireframe with overall dimensions only.
    """

    box = shape.BoundingBox()
    extents = (box.xlen, box.ylen, box.zlen)

    top_lines = _lines(shape, "top")
    front_lines = _lines(shape, "front")
    side_lines = _lines(shape, "side")

    top_box = (box.xmin, box.ymin, box.xmax, box.ymax)
    front_box = (box.xmin, box.zmin, box.xmax, box.zmax)
    side_box = (box.ymin, box.zmin, box.ymax, box.zmax)

    hole_marks = list(holes or [])
    panels = [
        _panel(front_lines, front_box, "主视图", (extents[0], extents[2])),
        _panel(top_lines, top_box, "俯视图", (extents[0], extents[1]), holes=hole_marks),
        _panel(side_lines, side_box, "左视图", (extents[1], extents[2])),
    ]
    header = f"{title} · 三视图（{units}）" if title else f"三视图（{units}）"
    note = scale_note or (
        "正交投影线框；未做隐藏线消除。尺寸为整体包络，孔位为文档声明的圆柱切除（相对最小角点）"
        if hole_marks
        else "正交投影线框；未做隐藏线消除，尺寸为整体包络"
    )
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{PAGE_WIDTH}" height="{PAGE_HEIGHT}" viewBox="0 0 {PAGE_WIDTH} {PAGE_HEIGHT}">
<style>
  text {{ font-family: "Segoe UI", "Microsoft YaHei", sans-serif; fill:#1b2733; }}
  .sheet-title {{ font-size: 15px; font-weight: 600; }}
  .view-title {{ font-size: 12px; font-weight: 600; }}
  .dim {{ font-size: 10.5px; fill:#44576b; }}
  .hole {{ font-size: 10px; fill:#b23a48; }}
  .note {{ font-size: 10.5px; fill:#6b7c8f; }}
</style>
<rect width="{PAGE_WIDTH}" height="{PAGE_HEIGHT}" fill="#f6f8fa"/>
<text x="{MARGIN}" y="26" class="sheet-title">{header}</text>
<text x="{MARGIN}" y="{PAGE_HEIGHT - 10}" class="note">{note}</text>
<g transform="translate({MARGIN},{40})">
  <g transform="translate(0,0)">{panels[0]}</g>
  <g transform="translate({PANEL_WIDTH + 10},0)">{panels[1]}</g>
  <g transform="translate({2 * (PANEL_WIDTH + 10)},0)">{panels[2]}</g>
</g>
</svg>"""
