"""Acceptance checks for the authoritative OCCT kernel adapter."""

from uuid import UUID

import pytest

from backend.kernel import CadQueryOCCTAdapter, KernelError


@pytest.fixture(scope="module")
def adapter():
    kernel = CadQueryOCCTAdapter()
    if not kernel.available:
        pytest.skip("CadQuery/OpenCascade is not installed")
    return kernel


@pytest.fixture(scope="module")
def built(adapter):
    return {name: adapter.build(name, {}) for name in ("bracket", "flange", "gearbox", "box")}


def test_kernel_versions_match_available_runtime(adapter):
    assert adapter.available is True
    assert adapter.versions["cadquery"]
    assert adapter.versions["occt"]
    assert adapter.versions["python"]


@pytest.mark.parametrize("template", ["bracket", "flange", "gearbox", "box"])
def test_default_templates_are_one_valid_solid(adapter, built, template):
    stats = adapter.validate(built[template].shape)
    assert stats["valid"] is True
    assert stats["solidCount"] == 1
    assert stats["volumeMm3"] > 0
    assert stats["areaMm2"] > 0
    assert all(value > 0 for value in stats["bboxMm"].values())
    assert stats["units"] == "mm"


@pytest.mark.parametrize("template", ["bracket", "flange", "gearbox", "box"])
def test_viewport_mesh_is_tessellated_from_same_shape(adapter, built, template):
    shape = built[template].shape
    mesh = adapter.tessellate(shape)
    stats = adapter.validate(shape)
    assert mesh["vertices"] and mesh["faces"]
    assert len(mesh["normals"]) == len(mesh["faces"])
    assert mesh["coordinateSystem"] == "viewport-x,z,-y"
    assert all(0 <= index < len(mesh["vertices"]) for face in mesh["faces"] for index in face)
    assert all(len(set(face)) == 3 for face in mesh["faces"])
    for index, axis in enumerate(("x", "y", "z")):
        extent = max(point[index] for point in mesh["vertices"]) - min(point[index] for point in mesh["vertices"])
        assert extent == pytest.approx(stats["viewportBBoxMm"][axis], abs=0.1)


@pytest.mark.parametrize("template", ["bracket", "flange", "gearbox", "box"])
def test_step_round_trip_keeps_solid_bounds_and_volume(adapter, built, template, tmp_path):
    import cadquery as cq

    shape = built[template].shape
    path = adapter.export(shape, tmp_path / f"{template}.step", "step")
    assert path.stat().st_size > 100
    read_back = cq.importers.importStep(str(path)).val()
    before, after = adapter.validate(shape), adapter.validate(read_back)
    assert after["valid"] is True
    assert after["solidCount"] == 1
    assert after["volumeMm3"] == pytest.approx(before["volumeMm3"], rel=1e-7)
    for axis in ("x", "y", "z"):
        assert after["bboxMm"][axis] == pytest.approx(before["bboxMm"][axis], abs=0.01)


def test_stl_export_uses_the_same_valid_shape(adapter, built, tmp_path):
    path = adapter.export(built["bracket"].shape, tmp_path / "bracket.stl", "stl")
    assert path.stat().st_size > 100
    assert not list(tmp_path.glob("*.tmp*"))


def test_tessellation_does_not_change_analytic_bounds(adapter):
    shape = adapter.build("flange", {}).shape
    before = adapter.validate(shape)
    adapter.tessellate(shape)
    after = adapter.validate(shape)
    assert after["bboxMm"] == pytest.approx(before["bboxMm"], abs=1e-8)


def test_bracket_ribs_remain_connected_after_count_change(adapter):
    for count in (0, 1, 2, 3):
        shape = adapter.build("bracket", {"ribCount": count, "radius": 6}).shape
        assert adapter.validate(shape)["solidCount"] == 1
        assert adapter.validate(shape)["valid"] is True


def test_inner_fillet_changes_geometry_without_clamping(adapter):
    unfilleted = adapter.build("bracket", {"radius": 0}).shape
    filleted = adapter.build("bracket", {"radius": 6}).shape
    assert adapter.validate(filleted)["volumeMm3"] > adapter.validate(unfilleted)["volumeMm3"]


def test_unbuildable_fillet_reports_feature_and_never_falls_back(adapter):
    action = {"id": "inside-fillet", "op": "fillet", "params": {"radius": 1000}}
    with pytest.raises(KernelError) as caught:
        adapter.build("bracket", {"radius": 1000}, [action])
    assert caught.value.code == "FILLET_FAILED"
    assert caught.value.featureId == "inside-fillet"
    assert caught.value.operation == "fillet"
    assert caught.value.suggestion


def test_flange_holes_leave_shaft_clear(adapter):
    import cadquery as cq

    shape = adapter.build("flange", {"keyDepth": 4}).shape
    # A cylinder slightly below shaft radius intersects only shaft material.
    # Hole bores live wholly outside this radius, including at the end faces.
    probe = cq.Workplane("XY").circle(14.9).extrude(10).val()
    assert shape.intersect(probe).Volume() == pytest.approx(probe.Volume(), rel=1e-7)


def test_impossible_flange_hole_does_not_cut_into_shaft(adapter):
    with pytest.raises(KernelError) as caught:
        adapter.build("flange", {"flangeDiameter": 45, "holeDiameter": 8})
    assert caught.value.code == "FLANGE_HOLE_CONFLICT"
    assert caught.value.operation == "hole_wizard"


@pytest.mark.parametrize("action,code", [
    ({"id": "bad-op", "op": "mirror"}, "UNSUPPORTED_OPERATION"),
    ({"id": "suppressed", "op": "rib", "suppressed": True}, "SUPPRESSION_UNSUPPORTED"),
])
def test_unsupported_plan_operations_are_not_marked_success(adapter, action, code):
    with pytest.raises(KernelError) as caught:
        adapter.build("bracket", {}, [action])
    assert caught.value.code == code
    assert caught.value.featureId == action["id"]


def test_feature_states_only_report_actual_template_stages(adapter):
    result = adapter.build("bracket", {}, [{"id": "base", "op": "extrude"}])
    states = {state["op"]: state for state in result.featureStates}
    assert states["extrude"]["id"] == "base"
    assert states["create_sketch"]["kind"] == "metadata"
    assert all(state["kernelExecution"] == "template-stage" for state in states.values())
    assert "mirror" not in states and "linear_pattern" not in states
    assert result.diagnostics[0]["code"] == "TEMPLATE_STAGE_EXECUTION"


def test_standalone_build_has_stable_uuid_feature_ids(adapter):
    first = adapter.build("box", {}, [{"id": None, "op": "create_box"}])
    second = adapter.build("box", {})
    assert first.featureStates[0]["id"] == second.featureStates[0]["id"]
    assert UUID(first.featureStates[0]["id"])


def test_export_format_whitelist_does_not_write_file(adapter, built, tmp_path):
    with pytest.raises(KernelError) as caught:
        adapter.export(built["box"].shape, tmp_path / "illegal.exe", "exe")
    assert caught.value.code == "UNSUPPORTED_EXPORT"
    assert not list(tmp_path.iterdir())


def test_unavailable_kernel_is_an_explicit_failure(monkeypatch):
    import backend.kernel.cadquery_occt as module

    monkeypatch.setattr(module, "cq", None)
    kernel = CadQueryOCCTAdapter()
    assert kernel.available is False
    with pytest.raises(KernelError) as caught:
        kernel.build("box", {})
    assert caught.value.code == "KERNEL_UNAVAILABLE"
