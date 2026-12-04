"""Loft operator: tapering concept bodies that primitives cannot express."""
from uuid import uuid4

import pytest

from backend.generative_engine import build_generated
from backend.generative_schema import GenericDocument, resolve_params, validate_generic_document

pytestmark = pytest.mark.unit


def node(fid, op, params=None, inputs=None):
    return {"id": fid, "op": op, "label": fid, "params": params or {}, "inputs": inputs or []}


def doc(features, output=None, parameters=None):
    return {
        "schemaVersion": "2.0",
        "documentId": str(uuid4()),
        "name": "loft-test",
        "parameters": parameters or {},
        "features": features,
        "outputId": output or features[-1]["id"],
    }


SQUARE = [[-50, -20], [50, -20], [50, 20], [-50, 20]]
SMALLER = [[-40, -15], [40, -15], [40, 15], [-40, 15]]


def test_loft_builds_a_single_valid_tapered_solid():
    result = build_generated(
        doc([node("body", "loft", {"sections": [SQUARE, SMALLER], "levels": [0, 60]})])
    )
    assert result["status"] == "ok", result["diagnostics"]
    stats = result["stats"]
    assert stats["valid"] and stats["solidCount"] == 1
    assert stats["bboxMm"] == pytest.approx({"x": 100.0, "y": 40.0, "z": 60.0}, abs=1e-6)
    # Linear blend between 4000 mm鲁 and 2400 mm鲁 cross-sections over 60 mm.
    assert 2400 * 60 < stats["volumeMm3"] < 4000 * 60


def circle(radius, count=24, z_scale=1.0):
    import math

    return [
        [round(radius * math.cos(2 * math.pi * i / count), 4), round(radius * math.sin(2 * math.pi * i / count), 4)]
        for i in range(count)
    ]


def test_loft_sections_can_have_different_point_counts():
    # A round section fading into a rectangular one: the classic "circle to
    # rounded-rect" concept body. Points are resampled along each perimeter.
    sections = [circle(30.0, 24), SQUARE, SMALLER]
    result = build_generated(
        doc([node("body", "loft", {"sections": sections, "levels": [0, 30, 60]})])
    )
    assert result["status"] == "ok", result["diagnostics"]
    stats = result["stats"]
    assert stats["valid"] and stats["solidCount"] == 1
    # Smooth loft through sharp corners overshoots slightly (~1 mm here), which
    # is why the acceptance layer reports a loft envelope as unverified.
    assert 100.0 <= stats["bboxMm"]["x"] <= 103.0
    assert 60.0 <= stats["bboxMm"]["y"] <= 63.0
    assert stats["bboxMm"]["z"] == pytest.approx(60.0, abs=1e-6)
    assert 0 < stats["volumeMm3"] < 100 * 60 * 60


def test_resample_keeps_the_perimeter_and_closes_the_loop():
    from backend.generative_engine import _resample_closed

    square = _resample_closed(SQUARE, 16)
    assert len(square) == 16
    assert square[0] == pytest.approx(tuple(SQUARE[0]))

    def distance_to_square(point):
        x, y = point
        edges = [((-50, -20), (50, -20)), ((50, -20), (50, 20)), ((50, 20), (-50, 20)), ((-50, 20), (-50, -20))]
        best = float("inf")
        for (x0, y0), (x1, y1) in edges:
            dx, dy = x1 - x0, y1 - y0
            t = ((x - x0) * dx + (y - y0) * dy) / (dx * dx + dy * dy)
            t = min(max(t, 0.0), 1.0)
            best = min(best, ((x - x0 - t * dx) ** 2 + (y - y0 - t * dy) ** 2) ** 0.5)
        return best

    assert all(distance_to_square(point) < 1e-6 for point in square)
    perimeter = sum(
        ((square[(i + 1) % 16][0] - square[i][0]) ** 2 + (square[(i + 1) % 16][1] - square[i][1]) ** 2) ** 0.5
        for i in range(16)
    )
    assert perimeter == pytest.approx(2 * (100 + 40), abs=1.0)


def test_degenerate_section_is_rejected_before_it_reaches_the_kernel():
    flat = [[0, 0], [0, 0], [0, 0]]
    with pytest.raises(Exception) as error:
        build_generated(doc([node("body", "loft", {"sections": [flat, SQUARE], "levels": [0, 20]})]))
    message = str(error.value)
    assert "轮廓" in message or "重复点" in message or "放样" in message


def test_loft_levels_must_increase():
    with pytest.raises(Exception):
        validate_generic_document(doc([node("body", "loft", {"sections": [SQUARE, SMALLER], "levels": [60, 0]})]))


def test_loft_params_accept_parameter_references():
    document = validate_generic_document(
        doc(
            [
                node(
                    "body",
                    "loft",
                    {"sections": [SQUARE, SMALLER], "levels": [0, "$height"]},
                )
            ],
            parameters={"height": 45},
        )
    )
    feature = document.features[0]
    resolved = resolve_params(feature, {"height": 45.0})
    assert resolved["levels"] == [0.0, 45.0]


def test_loft_is_checked_by_the_dimension_layer():
    from backend.generative_engine import execute_graph
    from backend.geometry_checks import verify

    document = doc([node("body", "loft", {"sections": [SQUARE, SMALLER], "levels": [0, 60]})])
    model = validate_generic_document(document)
    shape = execute_graph(model)[0]
    report = verify(document, shape)
    ids = {check["id"]: check for check in report["checks"]}
    assert ids["envelope"]["status"] == "pass"
    assert ids["envelope"]["measured"]["min"][2] == pytest.approx(0.0, abs=1e-6)
    assert ids["envelope"]["measured"]["max"][2] == pytest.approx(60.0, abs=1e-6)


def test_loft_can_be_cut_like_any_other_body():
    result = build_generated(
        doc(
            [
                node("body", "loft", {"sections": [SQUARE, SMALLER], "levels": [0, 60]}),
                node("bore", "cylinder", {"diameter": 20, "height": 80, "position": [0, 0, -5]}),
                node("hollow", "cut", {}, ["body", "bore"]),
            ]
        )
    )
    assert result["status"] == "ok", result["diagnostics"]
    assert result["stats"]["solidCount"] == 1
    assert 144000 < result["stats"]["volumeMm3"] < 4000 * 60

