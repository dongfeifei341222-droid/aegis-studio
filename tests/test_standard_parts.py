"""Catalog provenance, constrained choices, actual CAD and editing regressions."""
import copy
import hashlib
import json
import math

import pytest

from backend.standard_parts import DATA, LibraryPartRequest, catalog, plan_library_part, add_library_thread
from backend.generative_schema import validate_generic_document
from backend.generative_engine import execute_graph, build_generated
from backend.engine import _kernel_lock, EXPORT_DIR


def choice(family, size=None, **kwargs):
    f = next(f for f in catalog()["families"] if f["id"] == family)
    s = next(s for s in f["sizes"] if s["id"] == size) if size else next((s for s in f["sizes"] if s["diameter"] == 8), f["sizes"][0])
    if f["hasLength"]:
        kwargs.setdefault("length", 20 if 20 in s["lengths"] else s["lengths"][0])
    return LibraryPartRequest(family=family, size=s["id"], **kwargs)


def test_vendored_tables_are_identical_to_pinned_manifest():
    manifest = json.loads((DATA / "SOURCE.json").read_text(encoding="utf-8"))
    assert manifest["commit"] == catalog()["source"]["commit"]
    assert manifest["license"] == "Apache-2.0"
    assert len(manifest["files"]) == len(list(DATA.glob("*.csv"))) == 19
    for f in manifest["files"]:
        assert not f["modified"]
        assert hashlib.sha256((DATA / f["path"]).read_bytes()).hexdigest() == f["sha256"]


def test_every_advertised_variant_produces_valid_editable_graph():
    identifiers = set()
    for f in catalog()["families"]:
        for s in f["sizes"]:
            for length in s.get("lengths", [None]):
                plan = plan_library_part(LibraryPartRequest(family=f["id"], size=s["id"], length=length))
                doc = validate_generic_document(plan["document"])
                assert doc.documentId not in identifiers
                identifiers.add(doc.documentId)
                assert plan["libraryPart"]["sourceFile"] == f["sourceFile"]
    assert len(identifiers) == catalog()["variantCount"]


def test_upstream_dimensions_are_used_and_suspect_countersink_rows_excluded():
    bolt = plan_library_part(choice("iso4017"))["document"]
    assert bolt["parameters"]["acrossFlats"] == 13
    assert bolt["parameters"]["headHeight"] == 5.54
    washer = plan_library_part(choice("iso7089"))["document"]
    assert washer["parameters"] == {"outerDiameter": 16, "innerDiameter": 8.4, "thickness": 1.8}
    assert all(s["dimensions"]["a"] == 90 for s in catalog()["families"][2]["sizes"])


@pytest.mark.parametrize("family", [f["id"] for f in catalog()["families"]])
@pytest.mark.parametrize("selection", ["smallest", "m8", "largest"])
def test_catalog_families_build_valid_solids_with_correct_envelopes(family, selection):
    f = next(f for f in catalog()["families"] if f["id"] == family)
    s = f["sizes"][0 if selection == "smallest" else -1] if selection != "m8" else next((s for s in f["sizes"] if s["diameter"] == 8), f["sizes"][len(f["sizes"]) // 2])
    plan = plan_library_part(choice(family, s["id"]))
    doc = validate_generic_document(plan["document"])
    with _kernel_lock:
        shape, _ = execute_graph(doc)
    assert shape.isValid() and len(shape.Solids()) == 1 and shape.Volume() > 0
    dims, box = s["dimensions"], shape.BoundingBox()
    height = plan["libraryPart"]["length"]
    if f["hasLength"]:
        assert box.zlen == pytest.approx(height + (0 if f["kind"] in {"countersunk", "set_screw"} else dims["k"]), abs=1e-5)
        if f["kind"] in {"socket", "countersunk", "button", "collar_button", "slotted", "set_screw"}:
            # The drive socket really removes material at the top center.
            assert not shape.isInside((0, 0, box.zmax - dims["t"] / 2))
    else:
        assert not shape.isInside((0, 0, box.zlen / 2))
        assert box.zlen == pytest.approx(dims.get("m", dims.get("h", dims.get("B", dims.get("T")))), abs=1e-5)
    if f["kind"] == "washer":
        assert shape.Volume() == pytest.approx(math.pi / 4 * (dims["d2"]**2 - dims["d1"]**2) * dims["h"], rel=1e-7)


@pytest.mark.parametrize("family", ["iso4017", "iso4762", "iso10642", "din1662", "din1665", "iso7380_1", "iso7380_2", "iso1207", "iso1580", "iso4026"])
def test_real_threads_are_geometry_and_step_roundtrip_keeps_them(family):
    import cadquery as cq
    request = choice(family, length=16, thread="real")
    plan = plan_library_part(request)
    built = build_generated(plan["document"], ("step",))
    assert built["status"] == "ok", built.get("diagnostics")
    step = EXPORT_DIR / (built["id"] + ".step")
    try:
        shape = cq.importers.importStep(str(step)).val()
        assert shape.isValid() and len(shape.Solids()) == 1
        simple = validate_generic_document(plan_library_part(request.model_copy(update={"thread": "simplified"}))["document"])
        with _kernel_lock:
            smooth, _ = execute_graph(simple)
        assert smooth.Volume() - shape.Volume() > 30
    finally:
        step.unlink(missing_ok=True)


def test_parameter_edit_recomputes_hex_geometry_and_preserves_feature_ids():
    doc = plan_library_part(choice("iso4017"))["document"]
    changed = copy.deepcopy(doc)
    changed["parameters"]["acrossFlats"] = 15
    with _kernel_lock:
        old, _ = execute_graph(validate_generic_document(doc))
        new, states = execute_graph(validate_generic_document(changed))
    assert new.BoundingBox().ylen == pytest.approx(15)
    assert new.Volume() > old.Volume()
    assert {s["id"] for s in states} == {f["id"] for f in doc["features"]}


@pytest.mark.parametrize("payload", [
    {"family": "unknown", "size": "M8-1.25"},
    {"family": "iso4017", "size": "M8-1.25", "length": 19},
    {"family": "iso4017", "size": "M8-1.25", "length": 500},
    {"family": "iso4017", "size": "M99-1", "length": 20},
    {"family": "iso7089", "size": "M8", "length": 20},
    {"family": "iso4032", "size": "M8-1.25", "thread": "real"},
    {"family": "iso10642", "size": "M22-2.5", "length": 50},
])
def test_invalid_choices_fail_without_silent_substitution(client, payload):
    response = client.post("/api/library/plan", json=payload)
    assert response.status_code == 422


def test_catalog_api_and_real_thread_limit_are_offline(client):
    response = client.get("/api/library/catalog")
    assert response.status_code == 200 and response.json()["familyCount"] == 24
    response = client.post("/api/library/plan", json=choice("iso4762").model_dump())
    assert response.status_code == 200
    assert response.json()["planningRoute"] == "offline-standard-library"
    response = client.post("/api/library/plan", json=choice("iso4017", length=80, thread="real").model_dump())
    assert response.status_code == 200  # M8: 64 turns is supported.
    response = client.post("/api/library/plan", json=choice("iso4017", "M10-1.5", length=100, thread="real").model_dump())
    assert response.status_code == 422


@pytest.mark.parametrize("family", ["iso4017", "iso4762", "iso10642", "iso4026"])
def test_add_thread_to_existing_part_retains_edits_identity_and_step_geometry(client, family):
    import cadquery as cq
    original = plan_library_part(choice(family, length=16))["document"]
    field = "headHeight" if "headHeight" in original["parameters"] else "socketDepth"
    original["parameters"][field] += 0.2
    before = copy.deepcopy(original)
    response = client.post("/api/library/thread", json={"document": original})
    assert response.status_code == 200, response.text
    changed = response.json()["document"]
    assert original == before
    assert changed["documentId"] == original["documentId"]
    assert changed["parameters"] == original["parameters"]
    assert {f["id"] for f in original["features"]} < {f["id"] for f in changed["features"]}
    assert changed["outputId"] == original["outputId"]
    assert "真实牙" in changed["name"]
    built = build_generated(changed, ("step",))
    assert built["status"] == "ok", built.get("diagnostics")
    step = EXPORT_DIR / (built["id"] + ".step")
    try:
        threaded = cq.importers.importStep(str(step)).val()
        with _kernel_lock:
            smooth, _ = execute_graph(validate_generic_document(original))
        assert threaded.isValid() and len(threaded.Solids()) == 1
        assert smooth.Volume() - threaded.Volume() > 30
    finally:
        step.unlink(missing_ok=True)
    assert client.post("/api/library/thread", json={"document": changed}).status_code == 422


def test_add_thread_rejects_excessive_turns_and_non_screws_without_mutation(client):
    original = plan_library_part(choice("iso4017", "M10-1.5", length=100))["document"]
    before = copy.deepcopy(original)
    response = client.post("/api/library/thread", json={"document": original})
    assert response.status_code == 422 and "64" in response.json()["detail"]
    assert before == original
    for family in ("iso4032", "iso7089"):
        original = plan_library_part(choice(family))["document"]
        assert client.post("/api/library/thread", json={"document": original}).status_code == 422
