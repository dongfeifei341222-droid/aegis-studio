"""Three-view sheet rendering and its wiring into build exports."""
import xml.etree.ElementTree as ET
from uuid import uuid4

import pytest

from backend.generative_engine import build_generated
from backend.repair import heal_shape
from backend.views import render_three_views

pytestmark = pytest.mark.unit
SVG = "{http://www.w3.org/2000/svg}"


def node(fid, op, params=None, inputs=None):
    return {"id": fid, "op": op, "label": fid, "params": params or {}, "inputs": inputs or []}


def doc(features, output=None):
    return {
        "schemaVersion": "2.0",
        "documentId": str(uuid4()),
        "name": "视图测试板",
        "parameters": {},
        "features": features,
        "outputId": output or features[-1]["id"],
    }


PLATE = doc([
    node("plate", "box", {"width": 120, "depth": 80, "height": 10}),
    node("hole", "cylinder", {"diameter": 6.6, "height": 14, "position": [-45, -30, -2]}),
    node("row", "linear_pattern", {"count": 2, "step": [90, 0, 0]}, ["hole"]),
    node("grid", "linear_pattern", {"count": 2, "step": [0, 60, 0]}, ["row"]),
    node("holes", "cut", {}, ["plate", "grid"]),
])


def build_plate():
    from backend.generative_engine import execute_graph
    from backend.generative_schema import GenericDocument

    return execute_graph(GenericDocument.model_validate(PLATE))[0]


def texts(svg):
    root = ET.fromstring(svg)
    return " ".join(element.text or "" for element in root.iter(SVG + "text"))


def test_sheet_has_three_named_views_with_dimension_lines():
    svg = render_three_views(build_plate(), title="安装板")
    root = ET.fromstring(svg)
    classes = [g.get("class") for g in root.iter(SVG + "g") if g.get("class", "").startswith("view-")]
    assert classes == ["view-front", "view-top", "view-side"]
    body = texts(svg)
    assert "主视图" in body and "俯视图" in body and "左视图" in body
    assert "120" in body and "80" in body and "10" in body
    assert len(list(root.iter(SVG + "polyline"))) > 20


def test_top_view_annotates_declared_holes_with_diameter_and_coordinates():
    svg = render_three_views(
        build_plate(),
        holes=[{"diameterMm": 6.6, "x": -45.0, "y": -30.0}, {"diameterMm": 6.6, "x": 45.0, "y": 30.0}],
    )
    body = texts(svg)
    assert body.count("Ø6.6") == 2
    # Coordinates are measured from the part's minimum corner: (-45,-30) -> (15,10).
    assert "15" in body and "105" in body and "70" in body
    assert "孔位为文档声明的圆柱切除（相对最小角点）" in body


def test_hole_callouts_stop_at_the_limit_and_say_so():
    holes = [{"diameterMm": 5.0, "x": float(x), "y": 0.0} for x in range(12)]
    svg = render_three_views(build_plate(), holes=holes)
    assert texts(svg).count("Ø5") == 8
    assert "孔位标注仅显示前 8 处" in texts(svg)


def test_sheet_without_holes_stays_a_plain_wireframe():
    svg = render_three_views(build_plate())
    assert "Ø" not in texts(svg)
    assert "正交投影线框；未做隐藏线消除，尺寸为整体包络" in texts(svg)
    assert 'width="1180"' in svg


def test_build_can_export_the_sheet_as_svg_with_hole_annotations():
    result = build_generated(PLATE, exports=("mesh", "svg"))
    assert result["status"] == "ok", result["diagnostics"]
    assert result["files"]["svg"] == f"/api/export/{result['id']}?format=svg"
    from backend.engine import EXPORT_DIR

    path = EXPORT_DIR / f"{result['id']}.svg"
    try:
        text = path.read_text(encoding="utf-8")
        assert text.startswith("<svg")
        assert "俯视图" in text and "Ø6.6" in text
    finally:
        path.unlink(missing_ok=True)


def test_healing_leaves_a_closed_solid_alone():
    report = heal_shape(build_plate())
    assert report["attempted"] is False
    assert report["changed"] is False
    assert report["freeEdgesBefore"] == 0


def test_healing_refuses_to_claim_an_open_face_was_fixed():
    from backend.kernel.cadquery_occt import cq

    face = cq.Workplane("XY").box(10, 10, 10).faces(">Z").val()
    report = heal_shape(face)
    assert report["attempted"] is True
    assert report["changed"] is False
    assert report["freeEdgesAfter"] > 0
    assert "保留原实体" in report["reason"]
