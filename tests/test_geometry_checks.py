"""Dimension and topology acceptance checks (text-to-cad inspection discipline)."""
import copy
from uuid import uuid4

import pytest

from backend.generative_engine import execute_graph
from backend.generative_schema import GenericDocument
from backend.geometry_checks import free_edge_count, summarize, verify

pytestmark = pytest.mark.unit


def node(fid, op, params=None, inputs=None):
    return {"id": fid, "op": op, "label": fid, "params": params or {}, "inputs": inputs or []}


def doc(features, output=None, parameters=None):
    return {
        "schemaVersion": "2.0",
        "documentId": str(uuid4()),
        "name": "geometry-checks-test",
        "parameters": parameters or {},
        "features": features,
        "outputId": output or features[-1]["id"],
    }


def build(document):
    return execute_graph(GenericDocument.model_validate(document))[0]


PLATE = [
    node("plate", "box", {"width": 100, "depth": 70, "height": 12}),
    node("hole", "cylinder", {"diameter": 6, "height": 16, "position": [-35, -25, -2]}),
    node("row", "linear_pattern", {"count": 2, "step": [70, 0, 0]}, ["hole"]),
    node("grid", "linear_pattern", {"count": 2, "step": [0, 50, 0]}, ["row"]),
    node("holes", "cut", {}, ["plate", "grid"]),
]

SHELL = [
    node("outer", "box", {"width": 60, "depth": 40, "height": 30}),
    node("cavity", "shell", {"thickness": 3, "openFace": "top"}, ["outer"]),
]


def by_id(report):
    return {check["id"]: check for check in report["checks"]}


def test_requested_part_passes_all_measured_checks():
    report = verify(doc(PLATE), build(doc(PLATE)))
    checks = by_id(report)
    assert report["status"] == "pass"
    assert checks["solid"]["status"] == "pass"
    assert checks["envelope"]["status"] == "pass"
    assert checks["holes"]["status"] == "pass"
    assert checks["topology"]["status"] == "pass"
    assert checks["holes"]["measured"] == {"Ø6 mm": 8}
    assert report["measurements"]["solidCount"] == 1
    assert "通过" in summarize(report)


def test_hole_diameter_mismatch_is_reported_not_ignored():
    tampered = copy.deepcopy(doc(PLATE))
    tampered["features"][1]["params"]["diameter"] = 8
    report = verify(tampered, build(doc(PLATE)))
    holes = by_id(report)["holes"]
    assert report["status"] == "issues"
    assert holes["status"] == "fail"
    assert "Ø8" in holes["detail"]


def test_hole_positions_are_matched_against_requested_coordinates():
    report = verify(doc(PLATE), build(doc(PLATE)))
    positions = by_id(report)["holePositions"]
    assert positions["status"] == "pass"
    assert report["measurements"]["holePositions"] == {"expected": 4, "matched": 4}


def test_misplaced_hole_is_reported_with_its_coordinates():
    tampered = copy.deepcopy(doc(PLATE))
    tampered["features"][1]["params"]["position"] = [-35, -25, -2]
    tampered["features"][2]["params"]["step"] = [40, 0, 0]
    report = verify(tampered, build(doc(PLATE)))
    positions = by_id(report)["holePositions"]
    assert report["status"] == "issues"
    assert positions["status"] == "fail"
    assert "孔位不符" in positions["detail"]


def test_cylinders_that_only_trim_the_outline_are_not_judged_as_holes():
    # A trim that opens to the side leaves no circular edge of that diameter, so
    # the position check must stay unverified instead of inventing a mismatch.
    solid_plate = doc([node("plate", "box", {"width": 100, "depth": 70, "height": 12})])
    report = verify(doc(PLATE), build(solid_plate))
    positions = by_id(report)["holePositions"]
    assert positions["status"] == "unverified"
    assert "孔位未测" in positions["detail"]


NOTCH = [
    node("plate", "box", {"width": 100, "depth": 70, "height": 12}),
    node("notch", "cylinder", {"diameter": 20, "height": 16, "position": [50, 0, -2]}),
    node("cut", "cut", {}, ["plate", "notch"]),
]

BORE = [
    node("plate", "box", {"width": 100, "depth": 70, "height": 12}),
    node("bore", "cylinder", {"diameter": 20, "height": 16, "position": [0, 0, -2]}),
    node("cut", "cut", {}, ["plate", "bore"]),
]


def test_a_cylinder_that_opens_the_outline_is_not_passed_off_as_a_hole():
    report = verify(doc(NOTCH), build(doc(NOTCH)))
    checks = by_id(report)
    assert checks["holes"]["status"] == "unverified"
    assert checks["holePositions"]["status"] == "unverified"
    assert report["measurements"]["openCircularArcs"] == 2
    assert "缺口/切边而非孔" in checks["holes"]["detail"]


def test_an_internal_through_bore_is_still_a_measured_hole():
    report = verify(doc(BORE), build(doc(BORE)))
    checks = by_id(report)
    assert checks["holes"]["status"] == "pass"
    assert checks["holePositions"]["status"] == "pass"
    assert report["measurements"]["circleRadii"] == {"10.000": 2}


def test_material_outside_requested_envelope_fails():
    smaller = doc([node("plate", "box", {"width": 60, "depth": 40, "height": 12})])
    report = verify(smaller, build(doc(PLATE)))
    envelope = by_id(report)["envelope"]
    assert envelope["status"] == "fail"
    assert "x" in envelope["detail"] and "y" in envelope["detail"]


def test_declared_wall_thickness_is_measured():
    report = verify(doc(SHELL), build(doc(SHELL)))
    wall = by_id(report)["wall"]
    assert wall["status"] == "pass"
    assert wall["measured"] == pytest.approx(3.0, abs=1e-6)


def test_thinner_than_declared_wall_fails():
    thicker_claim = copy.deepcopy(doc(SHELL))
    thicker_claim["features"][1]["params"]["thickness"] = 8
    report = verify(thicker_claim, build(doc(SHELL)))
    wall = by_id(report)["wall"]
    assert wall["status"] == "fail"
    assert "小于声明壁厚" in wall["detail"]


def test_wall_check_stays_unverified_without_a_declared_thickness():
    report = verify(doc(PLATE), build(doc(PLATE)))
    wall = by_id(report)["wall"]
    assert wall["status"] == "unverified"
    assert "未声明壁厚" in wall["detail"]


def test_open_shell_reports_free_edges():
    from backend.kernel.cadquery_occt import cq

    face = cq.Workplane("XY").box(10, 10, 10).faces(">Z").val()
    assert free_edge_count(face) == 4
    report = verify(doc([node("plate", "box", {"width": 10, "depth": 10, "height": 10})]), face)
    assert by_id(report)["topology"]["status"] == "fail"
