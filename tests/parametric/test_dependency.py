import copy
from dataclasses import replace

import pytest

from backend.parametric import validate_document, new_id
from backend.parametric.dependency import DependencyGraph, CacheVersions, plan_changes
from backend.parametric.diagnostics import ParametricError
from backend.parametric.registry import DEFAULT_REGISTRY, FeatureRegistry, FeatureSpec


def ids(doc):
    return {f.legacyNodeId:f.id for f in doc.features}


def test_width_dirty_only_plate_and_descendants(branch_document):
    doc=validate_document(branch_document); named=ids(doc)
    graph=DependencyGraph(doc)
    dirty=graph.dirty_parameters({"width"})
    assert set(dirty)=={named["plate"],named["cut"],named["finish"]}
    assert dirty[named["plate"]]==["parameter:width"]
    assert "upstream:"+named["plate"] in dirty[named["cut"]]
    assert graph.dirty_parameters({"unused"})=={}
    assert graph.parameterDependencies[named["cutter"]]=={"diameter","through","thickness"}
    assert set(graph.dirty_parameters({"thickness"}))==set(named.values())


def test_incremental_plan_preserves_unrelated_branch_key(branch_document):
    before=validate_document(branch_document); after=before.model_copy(deep=True)
    named=ids(before); after.parameters["width"]+=10
    plan=plan_changes(before,after,CacheVersions())
    assert plan.reusable==[named["cutter"]]
    assert plan.cacheKeys[named["cutter"]]==DependencyGraph(before).cache_keys(CacheVersions())[named["cutter"]]
    assert DependencyGraph(before).cache_keys(CacheVersions())[named["plate"]]!=plan.cacheKeys[named["plate"]]


@pytest.mark.parametrize("version", ["solver","kernel","referenceResolver","compiler"])
def test_each_version_invalidates_cache(branch_document,version):
    doc=validate_document(branch_document)
    v1=CacheVersions(); v2=replace(v1,**{version:{"OCCT":"changed"} if version=="kernel" else "changed"})
    graph=DependencyGraph(doc)
    assert all(graph.cache_keys(v1)[f.id]!=graph.cache_keys(v2)[f.id] for f in doc.features)
    plan=plan_changes(doc,doc,v2,previousVersions=v1)
    assert set(plan.dirty)=={f.id for f in doc.features} and not plan.reusable


def test_name_display_order_and_revision_do_not_invalidate_geometry(branch_document):
    before=validate_document(branch_document); after=before.model_copy(deep=True)
    after.features.reverse(); after.features[0].name="显示名"; after.name="文档名"; after.revision+=1
    plan=plan_changes(before,after,CacheVersions())
    assert plan.dirty=={} and set(plan.reusable)=={f.id for f in before.features}


def test_ordered_boolean_inputs_have_distinct_hashes(branch_document):
    before=validate_document(branch_document); after=before.model_copy(deep=True)
    target=next(f for f in after.features if f.legacyNodeId=="cut"); target.inputFeatureIds.reverse()
    plan=plan_changes(before,after,CacheVersions())
    assert target.id in plan.dirty


def test_tolerance_changes_keys(branch_document):
    before=validate_document(branch_document); after=before.model_copy(deep=True); after.tolerance=.02
    assert len(plan_changes(before,after,CacheVersions()).dirty)==len(before.features)


def test_feature_compiler_version_changes_keys(plate_document):
    doc=validate_document(plate_document); registry=FeatureRegistry()
    for ftype in DEFAULT_REGISTRY.contract():
        f=next((f for f in doc.features if f.type==ftype),None)
        if f: registry.register(replace(DEFAULT_REGISTRY.get(f),compilerVersion="v2"))
    assert DependencyGraph(doc).cache_keys(CacheVersions())!=DependencyGraph(doc).cache_keys(CacheVersions(),registry)


def test_reference_edges_propagate_dirty_even_without_direct_feature_input(branch_document):
    doc=validate_document(branch_document); named=ids(doc)
    rid=new_id()
    raw=doc.model_dump(mode="json")
    raw["references"]=[{"id":rid,"ownerFeatureId":named["cutter"],"sourceFeatureId":named["plate"],"kind":"edge"}]
    raw["features"][1]["inputReferenceIds"]=[rid]
    refdoc=validate_document(raw)
    assert set(DependencyGraph(refdoc).dirty_parameters({"width"}))==set(named.values())
    changed=refdoc.model_copy(deep=True); changed.references[0].persistentKey="changed"
    plan=plan_changes(refdoc,changed,CacheVersions())
    assert set(plan.dirty)=={named["cutter"],named["cut"],named["finish"]}


@pytest.mark.parametrize("cause",["direct","reference"])
def test_cycle_rejected_before_compile(branch_document,cause):
    named=ids(validate_document(branch_document))
    if cause=="direct":
        branch_document["features"][0].update(type="legacy.transform",params={"translation":[0,0,1]},inputFeatureIds=[named["finish"]])
    else:
        rid=new_id(); branch_document["references"]=[{"id":rid,"ownerFeatureId":named["plate"],"sourceFeatureId":named["finish"],"kind":"face"}]
        branch_document["features"][0]["inputReferenceIds"]=[rid]
    with pytest.raises(ParametricError) as exc: validate_document(branch_document)
    assert exc.value.diagnostic.code=="DEPENDENCY_CYCLE" and exc.value.diagnostic.featureId


def test_suppressed_dependency_and_output_blocked(plate_document):
    plate_document["features"][0]["suppressed"]=True
    with pytest.raises(ParametricError) as exc: validate_document(plate_document)
    assert exc.value.diagnostic.code=="SUPPRESSED_DEPENDENCY"
    plate_document["features"][0]["suppressed"]=False
    plate_document["features"][-1]["suppressed"]=True
    with pytest.raises(ParametricError) as exc: validate_document(plate_document)
    assert exc.value.diagnostic.code=="OUTPUT_INVALID"


def test_unknown_binding_in_unused_sketch_rejected(plate_document):
    plate_document["sketches"]=[{"id":new_id(),"units":"mm","entities":[{"id":new_id(),"kind":"circle","geometry":{"center":[0,0],"radius":"$missing"}}]}]
    with pytest.raises(ParametricError) as exc: validate_document(plate_document)
    assert exc.value.diagnostic.code=="PARAMETER_INVALID"
