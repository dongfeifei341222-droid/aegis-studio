from uuid import uuid4
import copy
import pytest

from backend.parametric.compiler import compile_document
from backend.parametric.dependency import CacheVersions, DependencyGraph, plan_changes
from backend.parametric.diagnostics import ParametricError
from backend.parametric.migration import export_v2, migrate_v2
from backend.parametric.model import DesignDocument, document_hash, new_id, validate_document
from backend.parametric.transactions import TransactionManager


def v2(width=30):
    return {"schemaVersion":"2.0", "name":"A", "units":"mm", "parameters":{"w":width},
            "features":[{"id":"base","op":"box","label":"Base","params":{"width":"$w","depth":20,"height":10}}], "outputId":"base"}


def test_migration_stable_ids_and_provenance():
    doc = migrate_v2(v2())
    fid = doc.features[0].id
    assert fid != "base" and doc.features[0].legacyNodeId == "base"
    compiled = compile_document(doc)
    node = compiled.document.features[0]
    assert compiled.sourceFeatureIds[node.id] == fid
    assert compiled.as_dict()["nodes"][0]["sourceFeatureId"] == fid
    assert export_v2(doc).features[0].id == "base"


def test_dependency_dirty_descendants_and_versioned_key():
    doc = migrate_v2({**v2(), "features":[
        {"id":"base","op":"box","params":{"width":"$w","depth":20,"height":10}},
        {"id":"moved","op":"transform","inputs":["base"],"params":{"translation":[2,0,0]}}
    ], "outputId":"moved"})
    graph = DependencyGraph(doc)
    dirty = graph.dirty_parameters({"w"})
    assert set(dirty) == {doc.features[0].id, doc.features[1].id}
    key_a = graph.cache_keys(CacheVersions(solver="s1"))
    key_b = graph.cache_keys(CacheVersions(solver="s2"))
    assert key_a[doc.features[0].id] != key_b[doc.features[0].id]


def test_transaction_failure_keeps_last_good_and_undo_redo():
    manager = TransactionManager(migrate_v2(v2()))
    before = manager.result.stats["volumeMm3"]
    tid = manager.begin()
    manager.apply(tid, {"kind":"set_parameter", "parameter":"w", "value":40})
    manager.commit(tid)
    after = manager.result.stats["volumeMm3"]
    assert after != before
    manager.undo(); assert manager.result.stats["volumeMm3"] == pytest.approx(before)
    manager.redo(); assert manager.result.stats["volumeMm3"] == pytest.approx(after)
    failed = manager.begin()
    manager.apply(failed, {"kind":"set_parameter", "parameter":"w", "value":-10})
    with pytest.raises(ParametricError) as error:
        manager.commit(failed)
    assert error.value.diagnostic.code in {"PARAMETER_INVALID", "TRANSACTION_FAILED"}
    assert manager.result.stats["volumeMm3"] == pytest.approx(after)


def test_duplicate_and_reused_ids_rejected_before_kernel():
    doc = migrate_v2(v2())
    raw = doc.model_dump(mode="json")
    raw["features"].append(copy.deepcopy(raw["features"][0]))
    with pytest.raises(ParametricError) as error:
        validate_document(raw)
    assert error.value.diagnostic.code == "DUPLICATE_ID"
    tid = TransactionManager(doc).begin()


def test_diagnostic_does_not_echo_untrusted_fields_or_secrets():
    from backend.parametric.diagnostics import diagnostic
    value = diagnostic("DOCUMENT_INVALID", field="bad key $SECRET API_KEY=xyz")
    assert "$SECRET" not in value.message and "xyz" not in value.model_dump_json()
