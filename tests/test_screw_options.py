"""Selectable thread controls must change real, exportable geometry."""
import copy
import math

import cadquery as cq
import pytest

from backend.generative_engine import build_generated
from backend.generative_schema import validate_generic_document
from backend.screw_options import ScrewPlanRequest, plan_screw_options


def plan(**options):
    return plan_screw_options(ScrewPlanRequest(prompt="生成一个六角头螺丝", options={"diameter": 8, "length": 12, **options}))


def test_real_full_thread_is_parameterized_and_retains_feature_ids():
    result = plan()
    doc = result["document"]
    assert doc["parameters"]["threadPitch"] == 1.25
    assert doc["parameterExpressions"]["threadLength"]["args"] == ["$screwLength", 1]
    assert [f["id"] for f in doc["features"]] == ["screw_shaft", "screw_thread", "screw_head", "screw_union"]
    assert "无真实螺纹" not in " ".join(result["warnings"])
    doc["parameters"]["screwLength"] = 20
    assert validate_generic_document(doc).resolved_parameters()["threadLength"] == 20


def test_simple_and_real_choices_change_volume_and_surface_topology(tmp_path):
    simple = build_generated(plan(mode="simplified")["document"], ("mesh",))
    real = build_generated(plan()["document"], ("mesh",))
    assert real["status"] == "ok", real
    assert real["stats"]["valid"] and real["stats"]["solidCount"] == 1
    assert real["stats"]["volumeMm3"] < simple["stats"]["volumeMm3"] - 50
    assert any(edge["curve"] == "bspline" for edge in real["mesh"]["edges"])
    assert real["stats"]["bboxMm"]["z"] == pytest.approx(simple["stats"]["bboxMm"]["z"])


@pytest.mark.parametrize("hand", ["right", "left"])
def test_partial_thread_leaves_exact_shank_and_has_valid_step_export(tmp_path, hand):
    result = plan(threadExtent="partial", threadLength=5, handedness=hand)
    built = build_generated(result["document"], ("step",))
    assert built["status"] == "ok", built["diagnostics"]
    from backend.engine import EXPORT_DIR
    source = EXPORT_DIR / f"{built['id']}.step"
    try:
        shape = cq.importers.importStep(str(source)).val()
        assert shape.isValid() and len(shape.Solids()) == 1
        # Between z=6 and z=10 the remaining shank must be an uncut cylinder.
        clip = cq.Solid.makeCylinder(4.1, 4, cq.Vector(0, 0, 6))
        assert shape.intersect(clip).Volume() == pytest.approx(math.pi * 4**2 * 4, rel=1e-6)
        # Threaded tip must have an actual removal, even after STEP roundtrip.
        tip = cq.Solid.makeCylinder(4.1, 5)
        assert shape.intersect(tip).Volume() < math.pi * 4**2 * 5 - 20
    finally:
        source.unlink(missing_ok=True)


def test_left_and_right_are_mirrored_threads_not_just_a_label():
    from backend.generative_engine import execute_graph
    from backend.engine import _kernel_lock
    right = validate_generic_document(plan()["document"])
    left = validate_generic_document(plan(handedness="left")["document"])
    with _kernel_lock:
        r, _ = execute_graph(right)
        l, _ = execute_graph(left)
        assert r.Volume() == pytest.approx(l.Volume(), rel=1e-6)
        # Reflection reverses the helix handedness while retaining the hex head.
        assert r.cut(l.mirror("XZ")).Volume() < 0.01
        assert r.cut(l).Volume() > 10


@pytest.mark.parametrize("options", [
    {"threadExtent": "partial"}, {"threadExtent": "partial", "threadLength": 13},
    {"pitch": 4}, {"pitch": 0.2, "length": 40}, {"diameter": 7},
])
def test_invalid_choices_are_rejected_instead_of_simplified(options):
    with pytest.raises(ValueError):
        plan(**options)


def test_edit_keeps_document_and_feature_identity_and_hints_override_text():
    previous = plan()["document"]
    result = plan_screw_options(ScrewPlanRequest(prompt="生成 M8x40 螺丝", documentId=previous["documentId"], options={"diameter": 10, "length": 20, "mode": "simplified"}))
    assert result["document"]["documentId"] == previous["documentId"]
    assert result["document"]["parameters"]["screwDiameter"] == 10
    assert result["document"]["parameters"]["screwLength"] == 20
    assert result["document"]["features"][-1]["id"] == "screw_union"


@pytest.mark.parametrize("prompt", ["内六角螺丝", "螺丝增加一个孔", "螺丝加键槽", "安装板四个螺栓孔", "螺丝 M8x40 两个"])
def test_option_path_never_drops_unrepresented_geometry(prompt):
    with pytest.raises(ValueError):
        plan_screw_options(ScrewPlanRequest(prompt=prompt, options={}))


def test_thread_feature_revalidates_length_on_parameter_edit():
    doc = plan(threadExtent="partial", threadLength=8)["document"]
    doc["parameters"]["screwLength"] = 4
    with pytest.raises(ValueError, match="螺纹长度"):
        validate_generic_document(doc)


def test_thread_cache_reuses_shaft_and_head_when_pitch_changes():
    from backend.generative_engine import clear_generated_cache
    doc = plan()["document"]
    clear_generated_cache()
    assert build_generated(doc)["status"] == "ok"
    changed = copy.deepcopy(doc)
    changed["parameters"]["threadPitch"] = 1
    built = build_generated(changed)
    assert built["status"] == "ok", built
    states = {f["id"]: f for f in built["featureStates"]}
    assert states["screw_shaft"]["cacheHit"] and states["screw_head"]["cacheHit"]
    assert not states["screw_thread"]["cacheHit"]


def test_options_api_works_without_cloud_and_returns_validation_errors(client):
    response = client.post("/api/screws/plan", json={"prompt": "生成一个螺丝", "options": {"mode": "real"}})
    assert response.status_code == 200
    assert response.json()["document"]["features"][1]["op"] == "external_thread"
    response = client.post("/api/screws/plan", json={"prompt": "螺丝", "options": {"threadExtent": "partial", "threadLength": 80}})
    assert response.status_code == 422


@pytest.mark.parametrize("diameter,length", [(3, 8), (6, 20), (10, 30)])
def test_common_metric_sizes_build_valid_full_threads(diameter, length):
    result = build_generated(plan(diameter=diameter, length=length)["document"], ("mesh",))
    assert result["status"] == "ok", result["diagnostics"]
    assert result["stats"]["solidCount"] == 1 and result["stats"]["valid"]
