import copy
import json
from threading import Event, Thread

import pytest

from backend.parametric import new_id, validate_document
from backend.parametric.model import document_hash
from backend.parametric.transactions import TransactionManager
from backend.parametric.diagnostics import ParametricError
from backend.parametric.execution import execute_compilation
from backend.generative_engine import clear_generated_cache


def edit(manager,command):
    tid=manager.begin(); manager.apply(tid,command); return manager.commit(tid)


def test_delete_undo_redo_restores_identity_and_geometry(plate_document):
    manager=TransactionManager(plate_document)
    base,moved=manager.document.features
    oldhash=document_hash(manager.document)
    tid=manager.begin()
    manager.apply(tid,{"kind":"set_output","targetId":base.id})
    manager.apply(tid,{"kind":"delete_feature","targetId":moved.id})
    after=manager.commit(tid)
    assert moved.id in after.retiredIds
    assert len(after.features)==1
    undo=manager.undo()
    assert undo.features[-1].id==moved.id
    assert moved.id not in undo.retiredIds and document_hash(undo)==oldhash
    assert manager.result.stats["cadBoundsMm"]["min"][0]==pytest.approx(-18)
    redo=manager.redo(); assert len(redo.features)==1 and moved.id in redo.retiredIds
    bad=manager.begin()
    manager.apply(bad,{"kind":"add_feature","feature":{**moved.model_dump(mode="json"),"suppressed":True}})
    with pytest.raises(ParametricError) as exc: manager.commit(bad)
    assert exc.value.diagnostic.code=="ID_REUSED"


def test_copy_generates_new_id_and_undo_redo_preserve_copy_id(plate_document):
    manager=TransactionManager(plate_document)
    original=manager.document.features[0]
    tid=manager.begin()
    command=manager.apply(tid,{"kind":"copy_feature","targetId":original.id})
    copied=command["createdId"]
    assert copied!=original.id
    manager.apply(tid,{"kind":"set_suppressed","targetId":copied,"value":True})
    doc=manager.commit(tid)
    assert doc.features[-1].copiedFrom==original.id and doc.features[-1].id==copied
    manager.undo(); assert all(f.id!=copied for f in manager.document.features)
    manager.redo(); assert manager.document.features[-1].id==copied
    saved=validate_document(json.loads(manager.document.model_dump_json()))
    assert saved.history[0].commands[0].createdId==copied


def test_successful_new_edit_clears_redo_but_failed_edit_does_not(plate_document):
    manager=TransactionManager(plate_document)
    edit(manager,{"kind":"set_parameter","parameter":"width","value":50})
    manager.undo(); assert manager.can_redo
    failed=manager.begin(); manager.apply(failed,{"kind":"set_parameter","parameter":"width","value":-1})
    with pytest.raises(ParametricError): manager.commit(failed)
    assert manager.can_redo
    edit(manager,{"kind":"set_parameter","parameter":"width","value":60})
    assert not manager.can_redo
    with pytest.raises(ParametricError) as exc: manager.redo()
    assert exc.value.diagnostic.code=="HISTORY_EMPTY"


def test_kernel_failure_keeps_document_geometry_and_audit(branch_document):
    manager=TransactionManager(branch_document)
    cutter=next(f for f in manager.document.features if f.legacyNodeId=="cutter")
    raw=manager.document.model_dump(mode="json"); stats=manager.result.stats
    tid=manager.begin(); params=copy.deepcopy(cutter.params); params["position"]=[100,0,-1]
    manager.apply(tid,{"kind":"update_feature","targetId":cutter.id,"value":{"params":params}})
    with pytest.raises(ParametricError) as exc: manager.commit(tid)
    assert exc.value.diagnostic.code=="CUT_NO_EFFECT"
    assert exc.value.diagnostic.featureId==next(f.id for f in manager.document.features if f.legacyNodeId=="cut")
    assert manager.document.model_dump(mode="json")==raw and manager.result.stats==stats
    assert manager.inspect(tid)["state"]=="failed" and not manager.can_undo


def test_unknown_exception_does_not_leak_prompt_image_or_key(plate_document):
    class Executor:
        fail=False
        def __call__(self,*args):
            if self.fail: raise RuntimeError("sk-private data:image/png;base64,SECRET prompt whole response")
            return execute_compilation(*args)
    executor=Executor(); manager=TransactionManager(plate_document,executor=executor); executor.fail=True
    before=manager.document.model_dump(mode="json")
    tid=manager.begin(); manager.apply(tid,{"kind":"set_parameter","parameter":"width","value":50})
    with pytest.raises(ParametricError) as exc: manager.commit(tid)
    public=json.dumps(manager.inspect(tid)["diagnostics"])
    assert all(secret not in public for secret in ["sk-private","base64","SECRET","whole response"])
    assert exc.value.diagnostic.code=="TRANSACTION_FAILED" and manager.document.model_dump(mode="json")==before


def test_rollback_changes_nothing_and_blocks_future_commit(plate_document):
    manager=TransactionManager(plate_document); before=manager.document.model_dump(mode="json")
    tid=manager.begin(); manager.apply(tid,{"kind":"set_parameter","parameter":"width","value":50}); manager.validate(tid)
    manager.rollback(tid)
    assert manager.document.model_dump(mode="json")==before and not manager.can_undo
    with pytest.raises(ParametricError) as exc: manager.commit(tid)
    assert exc.value.diagnostic.code=="TRANSACTION_STATE"


def test_two_edits_conflict_at_revision_boundary(plate_document):
    manager=TransactionManager(plate_document)
    one,two=manager.begin(),manager.begin()
    manager.apply(one,{"kind":"set_parameter","parameter":"width","value":50})
    manager.apply(two,{"kind":"set_parameter","parameter":"width","value":60})
    manager.commit(one)
    with pytest.raises(ParametricError) as exc: manager.commit(two)
    assert exc.value.diagnostic.code=="TRANSACTION_CONFLICT"
    assert manager.document.parameters["width"]==50


@pytest.mark.parametrize("action",["commit_other","rollback"])
def test_late_execution_cannot_overwrite_newer_state(plate_document,action):
    entered,released=Event(),Event()
    class Executor:
        block=False
        def __call__(self,*args):
            if self.block:
                self.block=False; entered.set(); assert released.wait(10)
            return execute_compilation(*args)
    executor=Executor(); manager=TransactionManager(plate_document,executor=executor)
    old=manager.begin(); manager.apply(old,{"kind":"set_parameter","parameter":"width","value":50})
    executor.block=True; errors=[]
    def run():
        try: manager.commit(old)
        except ParametricError as exc: errors.append(exc.diagnostic.code)
    worker=Thread(target=run); worker.start(); assert entered.wait(10)
    try:
        with pytest.raises(ParametricError): manager.apply(old,{"kind":"set_parameter","parameter":"width","value":99})
        if action=="commit_other":
            edit(manager,{"kind":"set_parameter","parameter":"width","value":60})
        else:
            manager.rollback(old)
    finally:
        released.set(); worker.join(10)
    assert not worker.is_alive() and errors==["TRANSACTION_CONFLICT"]
    assert manager.document.parameters["width"]==(60 if action=="commit_other" else 40)
    assert manager.inspect(old)["state"]==("failed" if action=="commit_other" else "rolled_back")


def test_unrelated_kernel_cache_hit_and_full_build_equivalence(branch_document):
    clear_generated_cache(); manager=TransactionManager(branch_document)
    edit(manager,{"kind":"set_parameter","parameter":"width","value":50})
    snapshot=manager.result
    named={f.legacyNodeId:f.id for f in manager.document.features}
    states={s["featureId"]:s for s in snapshot.featureStates}
    assert states[named["cutter"]]["cacheHit"] is True
    assert states[named["plate"]]["cacheHit"] is False
    clear_generated_cache()
    full=TransactionManager(manager.document).result
    assert snapshot.stats["volumeMm3"]==pytest.approx(full.stats["volumeMm3"],rel=1e-9)
    assert snapshot.stats["cadBoundsMm"]==full.stats["cadBoundsMm"]
    assert all(not s["cacheHit"] for s in full.featureStates)


def test_history_is_monotonic_and_reopen_is_valid(plate_document):
    manager=TransactionManager(plate_document)
    before=document_hash(manager.document)
    edit(manager,{"kind":"rename_feature","targetId":manager.document.features[0].id,"value":"新名称"})
    after=document_hash(manager.document)
    assert after!=before
    manager.undo(); assert document_hash(manager.document)==before
    manager.redo(); assert document_hash(manager.document)==after
    saved=validate_document(json.loads(manager.document.model_dump_json()))
    assert [h.event for h in saved.history]==["commit","undo","redo"]
    assert [h.revision for h in saved.history]==[1,2,3]
    reopened=TransactionManager(saved)
    assert not reopened.can_undo and not reopened.can_redo
    assert reopened.result.stats["volumeMm3"]==pytest.approx(manager.result.stats["volumeMm3"])


def test_returned_document_and_result_are_isolated(plate_document):
    manager=TransactionManager(plate_document)
    manager.document.parameters["width"]=-1
    snapshot=manager.result; snapshot.stats["volumeMm3"]=-1; snapshot.featureStates[0]["cacheHit"]=False
    assert manager.document.parameters["width"]==40 and manager.result.stats["volumeMm3"]==pytest.approx(8000)


def test_feature_id_not_editable_through_update(plate_document):
    manager=TransactionManager(plate_document); tid=manager.begin()
    with pytest.raises(ParametricError):
        manager.apply(tid,{"kind":"update_feature","targetId":manager.document.features[0].id,"value":{"id":new_id()}})
    assert manager.inspect(tid)["candidate"]==manager.document.model_dump(mode="json")
