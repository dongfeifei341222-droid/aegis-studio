"""Non-template solids, strict DAG validation, and incremental OCCT reuse."""
import copy
import math
from uuid import uuid4

import cadquery as cq
import pytest
from pydantic import ValidationError

from backend.engine import EXPORT_DIR
from backend.generative_engine import build_generated, clear_generated_cache, generated_cache_info
from backend.generative_schema import GenericDocument, design_hash, validate_generic_document


def node(fid, op, params=None, inputs=None, **kwargs):
    return {"id":fid,"op":op,"label":fid,"params":params or {},"inputs":inputs or [],**kwargs}


def doc(features, output=None, parameters=None):
    return {"schemaVersion":"2.0","documentId":str(uuid4()),"name":"non-template-test","parameters":parameters or {},"features":features,"outputId":output or features[-1]["id"]}


def assert_build(document, expected_volume, exports=("mesh",), rel=1e-7):
    result = build_generated(document,exports)
    assert result["status"] == "ok",result["diagnostics"]
    assert result["template"] == "generated"
    assert result["stats"]["valid"] and result["stats"]["solidCount"] == 1
    assert result["stats"]["volumeMm3"] == pytest.approx(expected_volume,rel=rel)
    assert result["mesh"]["faces"]
    assert all(s["state"] in {"succeeded","suppressed"} and s["elapsedMs"] >= 0 for s in result["featureStates"])
    return result


@pytest.mark.parametrize("diameters,lengths", [([20,35,26],[30,15,22]),([10,18,30,14],[12,8,10,25]),([48,60,42],[50,20,40])])
def test_arbitrary_stepped_shaft(diameters,lengths):
    features=[]; z=0
    for i,(diameter,height) in enumerate(zip(diameters,lengths)):
        features.append(node(f"stage{i}","cylinder",{"diameter":diameter,"height":height,"position":[0,0,z]})); z+=height
    features.append(node("joined","union",{},[f["id"] for f in features]))
    assert_build(doc(features),sum(math.pi*(d/2)**2*h for d,h in zip(diameters,lengths)))


def test_pocketed_mounting_plate_with_four_patterned_holes_step_roundtrip():
    features=[node("plate","box",{"width":100,"depth":70,"height":12}),
              node("pocket","box",{"width":40,"depth":30,"height":8,"position":[0,0,6]}),
              node("recessed","cut",{},["plate","pocket"]),
              node("hole","cylinder",{"diameter":6,"height":16,"position":[-35,-25,-2]}),
              node("row","linear_pattern",{"count":2,"step":[70,0,0]},["hole"]),
              node("holes","linear_pattern",{"count":2,"step":[0,50,0]},["row"]),
              node("finished","cut",{},["recessed","holes"])]
    expected=100*70*12-40*30*6-4*math.pi*3**2*12
    r=assert_build(doc(features),expected,["mesh","step","stl"])
    try:
        step=EXPORT_DIR/f"{r['id']}.step"; stl=EXPORT_DIR/f"{r['id']}.stl"
        imported=cq.importers.importStep(str(step)).val()
        assert imported.isValid() and len(imported.Solids())==1
        assert imported.Volume()==pytest.approx(expected,rel=1e-8)
        assert stl.stat().st_size > 84
    finally:
        for fmt in ("step","stl"): (EXPORT_DIR/f"{r['id']}.{fmt}").unlink(missing_ok=True)


def test_asymmetric_concave_profile_and_rotated_rib():
    # Polygon extrusion plus a transformed triangular web, with intentional overlap.
    features=[node("profile","polygon_extrude",{"points":[[0,0],[40,0],[40,10],[15,10],[15,35],[0,35]],"height":8}),
              node("upright","box",{"width":5,"depth":35,"height":40,"position":[2.5,17.5,0]}),
              node("joined","union",{},["profile","upright"])]
    # L-shaped footprint=400+375; vertical plate adds height above the first8mm.
    assert_build(doc(features),(400+375)*8+5*35*32)


def test_revolved_ring_and_transformed_coordinates():
    features=[node("ring","revolve_profile",{"points":[[15,0],[25,0],[25,8],[15,8]]}),
              node("tilted","transform",{"rotation":[90,0,0],"translation":[20,10,30]},["ring"])]
    r=assert_build(doc(features),math.pi*(25**2-15**2)*8)
    assert r["stats"]["bboxMm"]==pytest.approx({"x":50,"y":8,"z":50})
    assert r["stats"]["cadBoundsMm"]["min"]==pytest.approx([-5,2,5])


def test_circular_pattern_creates_bolt_circle_cutters():
    features=[node("disc","cylinder",{"diameter":80,"height":10}),
              node("hole","cylinder",{"diameter":8,"height":12,"position":[28,0,-1]}),
              node("holes","circular_pattern",{"count":6,"axis":"Z","center":[0,0,0]},["hole"]),
              node("finished","cut",{},["disc","holes"])]
    assert_build(doc(features),math.pi*(40**2-6*4**2)*10)


@pytest.mark.parametrize("axis",["X","Y","Z"])
def test_cylinder_positive_axis(axis):
    r=assert_build(doc([node("shaft","cylinder",{"diameter":10,"height":25,"position":[4,6,8],"axis":axis})]),math.pi*25*25)
    assert r["stats"]["bboxMm"][axis.lower()]==pytest.approx(25)


def test_intersection():
    assert_build(doc([node("a","box",{"width":20,"depth":20,"height":20}),node("b","box",{"width":20,"depth":20,"height":20,"position":[10,0,10]}),node("c","intersect",{},["a","b"])]),2000)


@pytest.mark.parametrize("op,params",[("fillet",{"radius":1,"selector":"vertical"}),("chamfer",{"distance":1,"selector":"top"}),("shell",{"thickness":2,"openFace":"top"}),("shell",{"thickness":2,"openFace":"bottom"})])
def test_finish_operations_are_real(op,params):
    r=build_generated(doc([node("base","box",{"width":30,"depth":20,"height":15}),node("finish",op,params,["base"])]))
    assert r["status"]=="ok",r["diagnostics"]
    assert 0 < r["stats"]["volumeMm3"] < 9000
    if op=="shell": assert r["stats"]["volumeMm3"]==pytest.approx(9000-26*16*13)


def test_cache_reuses_only_unchanged_dependencies_and_preserves_parameters():
    clear_generated_cache()
    document=doc([node("plate","box",{"width":"$width","depth":40,"height":8}),node("hole","cylinder",{"diameter":"$hole","height":10,"position":[0,0,-1]}),node("cut","cut",{},["plate","hole"])],parameters={"width":60,"hole":8})
    first=build_generated(document); assert first["status"]=="ok" and first["stats"]["cacheHits"]==0
    second=build_generated(document); assert second["stats"]["cacheHits"]==3
    assert second["stats"]["volumeMm3"]==first["stats"]["volumeMm3"]
    changed=copy.deepcopy(document); changed["parameters"]["width"]=70
    third=build_generated(changed)
    hits={s["id"]:s["cacheHit"] for s in third["featureStates"]}
    assert hits=={"plate":False,"hole":True,"cut":False}
    assert third["stats"]["volumeMm3"]-first["stats"]["volumeMm3"]==pytest.approx(10*40*8)
    assert third["document"]["documentId"]==document["documentId"]
    assert design_hash(document)!=design_hash(changed)


def test_graph_execution_is_topological_and_unreferenced_suppression():
    features=[node("cut","cut",{},["base","tool"]),node("tool","cylinder",{"diameter":4,"height":12}),node("unused","box",{"width":3,"depth":3,"height":3},suppressed=True),node("base","box",{"width":20,"depth":20,"height":10})]
    r=assert_build(doc(features,"cut"),4000-math.pi*4*10)
    assert next(s for s in r["featureStates"] if s["id"]=="unused")["state"]=="suppressed"


def test_geometric_failure_keeps_completed_prefix_no_exports():
    r=build_generated(doc([node("base","box",{"width":10,"depth":10,"height":10}),node("bad","fillet",{"radius":9,"selector":"all"},["base"]),node("after","transform",{"translation":[1,0,0]},["bad"])]),["mesh","step","stl"])
    assert r["status"]=="error" and r["files"]=={} and r["mesh"]["faces"]==[]
    assert [(s["id"],s["state"]) for s in r["featureStates"]]==[("base","succeeded"),("bad","failed"),("after","pending")]
    assert r["diagnostics"][0]["code"]=="FILLET_FAILED"
    assert r["diagnostics"][0]["featureId"]=="bad" and r["diagnostics"][0]["operation"]=="fillet"
    assert r["stats"]["volumeMm3"] is None
    assert not list(EXPORT_DIR.glob(f"{r['id']}*"))


def test_disconnected_final_is_error_even_when_cutters_can_be_compounds():
    r=build_generated(doc([node("one","box",{"width":5,"depth":5,"height":5}),node("copies","linear_pattern",{"count":2,"step":[10,0,0]},["one"])]))
    assert r["status"]=="error" and r["diagnostics"][0]["featureId"]=="copies"


@pytest.mark.parametrize("position",[[100,0,-1],[0,0,10]])
def test_nonintersecting_or_tangent_hole_cutter_is_not_a_success(position):
    r=build_generated(doc([node("plate","box",{"width":40,"depth":30,"height":10}),
                           node("hole","cylinder",{"diameter":6,"height":12,"position":position}),
                           node("cut_hole","cut",{},["plate","hole"]),
                           node("after","transform",{"translation":[5,0,0]},["cut_hole"])]),["mesh","step","stl"])
    assert r["status"]=="error" and r["files"]=={} and r["mesh"]["faces"]==[]
    diagnostic=r["diagnostics"][0]
    assert diagnostic["code"]=="CUT_NO_EFFECT" and diagnostic["featureId"]=="cut_hole" and diagnostic["operation"]=="cut"
    states={item["id"]:item["state"] for item in r["featureStates"]}
    assert states=={"plate":"succeeded","hole":"succeeded","cut_hole":"failed","after":"pending"}
    assert not list(EXPORT_DIR.glob(f"{r['id']}*"))


def test_through_hole_removes_material_and_exists_in_cold_and_cached_mesh():
    clear_generated_cache()
    raw=doc([node("plate","box",{"width":40,"depth":30,"height":10}),
             node("hole","cylinder",{"diameter":6,"height":12,"position":[0,0,-1]}),
             node("cut_hole","cut",{},["plate","hole"])])
    for expected_hits in (0,3):
        r=assert_build(raw,40*30*10-math.pi*9*10)
        assert r["stats"]["cacheHits"]==expected_hits
        # A cylindrical through wall must exist: its vertices are at radius3
        # from CAD's axis, which maps to viewport X/Z horizontal coordinates.
        hole_wall=[point for point in r["mesh"]["vertices"] if math.hypot(point[0],point[2])==pytest.approx(3,abs=1e-6)]
        assert len(hole_wall)>20
        assert {round(point[1],6) for point in hole_wall}=={0,10}


def base_doc(): return doc([node("base","box",{"width":20,"depth":10,"height":6})])


def test_revalidates_mutated_model_instance():
    document=validate_generic_document(base_doc()); document.features[0].params["width"]=float("nan")
    with pytest.raises((ValueError,ValidationError)): build_generated(document)


@pytest.mark.parametrize("mutation",[
    lambda d:d["features"][0]["params"].update(width=True),
    lambda d:d["features"][0]["params"].update(width=float("inf")),
    lambda d:d["features"][0]["params"].update(width="__import__('os')"),
    lambda d:d["features"][0]["params"].update(width="$missing"),
    lambda d:d["features"][0]["params"].update(extra=1),
    lambda d:d["features"][0]["params"].pop("height"),
    lambda d:d["features"][0].update(op="exec"),
    lambda d:d["features"][0].update(id="../file"),
    lambda d:d["features"][0].update(suppressed=True),
    lambda d:d["features"][0].update(inputs=["missing"]),
    lambda d:d["features"][0]["params"].update(position=[2000,0,0]),
    lambda d:d["features"].append(node("orphan","box",{"width":5,"depth":5,"height":5})),
    lambda d:d["features"].append(copy.deepcopy(d["features"][0])),
    lambda d:d.update(outputId="missing"),
    lambda d:d.update(tolerance=True),
    lambda d:d.update(parameters={"x":True}),
    lambda d:d.update(parameters={"x":float("nan")}),
])
def test_pre_kernel_rejects_invalid_program(mutation):
    d=base_doc(); mutation(d)
    with pytest.raises((ValueError,ValidationError)): validate_generic_document(d)


def test_cycles():
    d=doc([node("a","transform",{"translation":[0,0,0]},["b"]),node("b","transform",{"translation":[0,0,0]},["a"])])
    with pytest.raises((ValueError,ValidationError),match="循环"): validate_generic_document(d)


def test_suppressed_consumer():
    d=doc([node("a","box",{"width":2,"depth":2,"height":2},suppressed=True),node("b","transform",{"translation":[1,0,0]},["a"])])
    with pytest.raises((ValueError,ValidationError),match="抑制"): validate_generic_document(d)


@pytest.mark.parametrize("points",[[[0,0],[10,10],[0,10],[10,0]],[[0,0],[10,0],[20,0]],[[0,0],[10,0],[10,10],[0,0]]])
def test_invalid_profiles(points):
    with pytest.raises((ValueError,ValidationError)): validate_generic_document(doc([node("poly","polygon_extrude",{"points":points,"height":5})]))


@pytest.mark.parametrize("params",[{"count":1,"step":[3,0,0]},{"count":33,"step":[3,0,0]},{"count":3.5,"step":[3,0,0]},{"count":3,"step":[0,0,0]}])
def test_pattern_limits(params):
    with pytest.raises((ValueError,ValidationError)): validate_generic_document(doc([node("a","box",{"width":2,"depth":2,"height":2}),node("p","linear_pattern",params,["a"])]))


def test_nested_pattern_work_budget():
    with pytest.raises((ValueError,ValidationError),match="128"):
        validate_generic_document(doc([node("a","box",{"width":2,"depth":2,"height":2}),node("p","linear_pattern",{"count":16,"step":[3,0,0]},["a"]),node("p2","linear_pattern",{"count":16,"step":[0,3,0]},["p"])]))


def test_node_cap():
    features=[node("base","box",{"width":10,"depth":10,"height":10})]
    for i in range(64): features.append(node(f"t{i}","transform",{"translation":[0,0,0]},[features[-1]["id"]]))
    with pytest.raises((ValueError,ValidationError)): validate_generic_document(doc(features))


def test_cache_bounded_and_metadata_does_not_rebuild():
    clear_generated_cache()
    d=base_doc(); build_generated(d); d["name"]="renamed"; d["features"][0]["label"]="custom label"
    r=build_generated(d); assert r["stats"]["cacheHits"]==1
    assert generated_cache_info()["maxEntries"]==128
    assert generated_cache_info()["entries"]==1
