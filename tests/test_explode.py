"""Tests for the exploded assembly view (view-only, never changes checks)."""
from uuid import uuid4

import pytest

from backend.assembly import build_assembly
from backend.views import render_three_views

pytestmark = pytest.mark.unit


def plate(width=120, depth=80, height=10):
    return {
        "schemaVersion": "2.0",
        "documentId": str(uuid4()),
        "name": f"plate {width}x{depth}x{height}",
        "parameters": {},
        "features": [
            {"id": "b", "op": "box", "label": "b",
             "params": {"width": width, "depth": depth, "height": height}, "inputs": []},
        ],
        "outputId": "b",
    }


def body(body_id, document, translation=None):
    return {
        "id": body_id,
        "name": body_id,
        "document": document,
        "placement": {"translation": translation or [0.0, 0.0, 0.0], "rotation": [0.0, 0.0, 0.0]},
    }


def two_parts():
    # Stacked along Z so radial explosion has a clean, predictable direction.
    return [
        body("lower", plate(100, 60, 10)),
        body("upper", plate(60, 40, 10), [0.0, 0.0, 10.0]),
    ]


def test_explosion_pulls_bodies_apart_without_touching_the_checks():
    assembled = build_assembly(two_parts(), exports=("mesh",))
    exploded = build_assembly(two_parts(), exports=("mesh",), explode=25.0)

    assert exploded["status"] == "ok"
    assert exploded["explodeMm"] == 25.0
    assert exploded["explodeMode"] == "radial"
    lower = exploded["explodeVectors"]["lower"]
    upper = exploded["explodeVectors"]["upper"]
    assert lower[2] < 0 < upper[2]
    assert pytest.approx(upper[2] - lower[2], abs=1e-6) == 50.0
    # The assembled result is unchanged: explosion is a view state only.
    assert assembled["interferences"] == exploded["interferences"]
    assert assembled["acceptance"] == exploded["acceptance"]
    assert assembled["assemblyBBoxMm"] == exploded["assemblyBBoxMm"]


def test_axis_mode_and_svg_render_as_the_three_view_drawing():
    result = build_assembly(two_parts(), exports=("svg",), explode=30.0, explode_mode="z")
    assert result["status"] == "ok"
    assert result["explodeMode"] == "z"
    vector = result["explodeVectors"]["upper"]
    assert vector[0] == 0.0 and vector[1] == 0.0
    assert abs(vector[2]) == 30.0
    assert "svg" in result["files"]

    path = result["files"]["svg"]
    build_id = path.rsplit("/", 1)[-1].split("?")[0]
    from backend.engine import EXPORT_DIR

    svg = (EXPORT_DIR / f"{build_id}.svg").read_text(encoding="utf-8")
    assert svg.startswith("<svg")
    assert "爆炸视图" in svg
    assert "爆炸距离 30 mm" in svg


def test_no_explode_key_means_empty_vectors():
    result = build_assembly(two_parts(), exports=("mesh",))
    assert result["explodeMm"] is None
    assert result["explodeMode"] is None
    assert result["explodeVectors"] == {}


def test_negative_explosion_is_rejected():
    with pytest.raises(ValueError):
        build_assembly(two_parts(), exports=("mesh",), explode=-5.0)


def test_three_view_helper_still_renders_a_compound():
    from backend.kernel.cadquery_occt import cq

    compound = cq.Compound.makeCompound(
        [cq.Workplane("XY").box(20, 20, 10).val(), cq.Workplane("XY").box(10, 10, 30).val()]
    )
    svg = render_three_views(compound, title="compound")
    assert svg.count("<polyline") > 10
    assert "主视图" in svg


def test_workbench_exposes_explosion_controls():
    from pathlib import Path

    page = Path(__file__).resolve().parents[1] / "index.html"
    html = page.read_text(encoding="utf-8")
    assert 'id="explodeMm"' in html
    assert 'id="explodeMode"' in html
    assert 'value="radial"' in html
    # The run request must forward both fields and ask for the SVG drawing.
    assert "explode:(()=>{" in html
    assert "explodeMode:" in html
    assert "export:['mesh','step','svg']" in html
    assert "爆炸视图（SVG）" in html

