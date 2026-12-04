"""Release evidence for the generated feature-graph engine (Day 24-30).

This script constructs 50 varied non-template documents, performs authoritative
OCCT builds, reads STEP/STL exports with the same OCCT family, measures cold
and warm runs, and fuzzes document validation without entering the kernel.
Run with ``--write-fixtures`` once to materialise the reviewed JSON corpus.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import random
import statistics
import struct
import sys
import tempfile
import threading
import time
from uuid import uuid4
from unittest.mock import patch

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.generative_engine import build_generated, clear_generated_cache, generated_cache_info
from backend.generative_schema import GenericValidationError, validate_generic_document
from backend.kernel.cadquery_occt import cq

FIXTURES = ROOT / "tests" / "golden_generated"
REPORT_JSON = ROOT / "reports" / "generated-release.json"
REPORT_MD = ROOT / "reports" / "generated-release.md"


def node(fid, op, params=None, inputs=None, label=None):
    return {"id": fid, "op": op, "label": label or fid, "params": params or {}, "inputs": inputs or [], "suppressed": False}


def document(name, features, output=None, parameters=None):
    return {"schemaVersion":"2.0", "documentId":str(uuid4()), "name":name,
            "units":"mm", "coordinateSystem":"RH_Z_UP", "tolerance":.01,
            "parameters":parameters or {}, "features":features, "outputId":output or features[-1]["id"]}


def cases():
    result=[]
    # 1. Primitive boxes: the most direct automatic generation result.
    for i,(w,d,h) in enumerate([(24,18,6),(40,25,10),(75,32,8),(120,80,4)]):
        result.append((f"box-{i+1:02d}",document("generated box",[node("body","box",{"width":w,"depth":d,"height":h})]),w*d*h))
    # 2. Cylinders on all supported axes.
    for i,(diam,height,axis) in enumerate([(12,30,"Z"),(24,18,"X"),(36,12,"Y")]):
        result.append((f"cylinder-{i+1:02d}",document("generated cylinder",[node("body","cylinder",{"diameter":diam,"height":height,"axis":axis,"position":[4,6,8]})]),math.pi*(diam/2)**2*height))
    # 3. Stepped shafts assembled as an arbitrary union DAG.
    stepped=[[(18,24),(30,12),(22,20)],[(12,10),(20,15),(32,8),(16,25)],[(40,35),(24,18)],[(8,18),(16,22),(28,14),(12,12)],[(50,12),(30,28),(18,14)],[ (14,20),(26,20),(38,20)],[(20,9),(34,9),(20,9),(12,9)]]
    for i,stages in enumerate(stepped):
        features=[]; z=0; volume=0
        for j,(diam,height) in enumerate(stages):
            features.append(node(f"s{j}","cylinder",{"diameter":diam,"height":height,"position":[0,0,z]})); z+=height; volume+=math.pi*(diam/2)**2*height
        features.append(node("joined","union",{},[f["id"] for f in features]))
        result.append((f"stepped-shaft-{i+1:02d}",document("generated stepped shaft",features),volume))
    # 4. Closed radial profiles (rings and turned shoulders) revolved about Z.
    profiles=[[[14,0],[22,0],[22,8],[14,8]],[[18,0],[28,0],[28,20],[24,20],[24,30],[18,30]],[[8,0],[26,0],[26,6],[20,6],[20,14],[8,14]],[[30,0],[40,0],[40,5],[34,5],[34,12],[30,12]],[[10,0],[15,0],[15,50],[10,50]]]
    for i,points in enumerate(profiles):
        area=abs(sum(points[j][0]*points[(j+1)%len(points)][1]-points[j][1]*points[(j+1)%len(points)][0] for j in range(len(points))))/2
        height=max(p[1] for p in points)-min(p[1] for p in points)
        # Exact Pappus volume for radial polygon around the Z axis via shells.
        # For the monotone profiles here, integrate pi*(r_outer^2-r_inner^2) dz.
        zs=sorted(set(p[1] for p in points)); volume=0
        for a,b in zip(zs,zs[1:]):
            mids=[]
            for k in range(len(points)):
                p,q=points[k],points[(k+1)%len(points)]
                if min(p[1],q[1])<= (a+b)/2 <= max(p[1],q[1]) and p[1]!=q[1]:
                    mids.append(p[0]+(q[0]-p[0])*(((a+b)/2-p[1])/(q[1]-p[1])))
            # profile is a single radial interval at each z in this corpus
            if len(mids)>=2: volume += math.pi*(max(mids)**2-min(mids)**2)*(b-a)
        result.append((f"revolve-profile-{i+1:02d}",document("generated turned profile",[node("body","revolve_profile",{"points":points})]),volume))
    # 5. Pocketed plates and booleans with actual overlap.
    pockets=[(60,40,8,20,12,4),(100,70,12,40,30,8),(80,50,10,30,20,5),(40,40,6,15,15,3),(120,45,6,80,25,4),(90,90,10,50,50,6)]
    for i,(w,d,h,pw,pd,ph) in enumerate(pockets):
        fs=[node("plate","box",{"width":w,"depth":d,"height":h}),node("pocket","box",{"width":pw,"depth":pd,"height":ph,"position":[0,0,h-ph]}),node("cut","cut",{},["plate","pocket"])]
        result.append((f"pocket-plate-{i+1:02d}",document("generated pocketed plate",fs),w*d*h-pw*pd*ph))
    # 6. Asymmetric concave mounting brackets, with a fused upright.
    polygons=[[[0,0],[50,0],[50,12],[18,12],[18,42],[0,42]],[[0,0],[70,0],[70,10],[35,10],[35,30],[10,30],[10,50],[0,50]],[[0,0],[36,0],[36,18],[22,18],[22,35],[0,35]],[[0,0],[80,0],[80,8],[12,8],[12,60],[0,60]],[[0,0],[55,0],[55,20],[30,20],[30,45],[0,45]]]
    for i,points in enumerate(polygons):
        maxx=max(p[0] for p in points); maxy=max(p[1] for p in points)
        area=abs(sum(points[j][0]*points[(j+1)%len(points)][1]-points[j][1]*points[(j+1)%len(points)][0] for j in range(len(points))))/2; t=6
        upright_w=5; upright_d=maxy*.55; upright_h=maxy*.85
        fs=[node("foot","polygon_extrude",{"points":points,"height":t}),node("upright","box",{"width":upright_w,"depth":upright_d,"height":upright_h,"position":[upright_w/2,maxy*.275,0]}),node("bracket","union",{},["foot","upright"])]
        result.append((f"asymmetric-bracket-{i+1:02d}",document("generated asymmetric bracket",fs),area*t+upright_w*upright_d*(upright_h-t)))
    # 7. Open shell enclosures.  The kernel creates the cavity, preserving a
    # finite wall and bottom; volume is exact box minus inner box.
    shells=[(50,40,30,3,"top"),(80,60,45,4,"bottom"),(100,50,32,2,"top"),(36,30,24,2.5,"top"),(120,80,40,5,"bottom")]
    for i,(w,d,h,t,face) in enumerate(shells):
        fs=[node("outer","box",{"width":w,"depth":d,"height":h}),node("shell","shell",{"thickness":t,"openFace":face},["outer"])]
        result.append((f"shell-enclosure-{i+1:02d}",document("generated open enclosure",fs),w*d*h-(w-2*t)*(d-2*t)*(h-t)))
    # 8. Transformed boolean assemblies (holes/subtractive webs).
    for i,(angle,tx,ty) in enumerate([(0,20,10),(25,15,12),(90,10,8),(135,24,6),(270,18,10)]):
        fs=[node("base","box",{"width":60,"depth":35,"height":10}),node("tool","cylinder",{"diameter":10,"height":14,"position":[0,0,-2]}),node("moved","transform",{"rotation":[0,0,angle],"translation":[tx,ty,0]},["tool"]),node("cut","cut",{},["base","moved"])]
        # transformed cylinder is fully or partly within the plate in these cases
        result.append((f"transformed-boolean-{i+1:02d}",document("generated transformed boolean",fs),60*35*10-math.pi*25*10))
    # 9. Linear/circular patterns, holes and positive bosses.
    for i,(count,step) in enumerate([(3,[18,0,0]),(4,[14,0,0]),(5,[11,0,0]),(2,[0,22,0]),(6,[9,0,0])]):
        fs=[node("plate","box",{"width":80,"depth":50,"height":10}),node("hole","cylinder",{"diameter":6,"height":14,"position":[-(count-1)*step[0]/2,-(count-1)*step[1]/2,-2]}),node("holes","linear_pattern",{"count":count,"step":step},["hole"]),node("finished","cut",{},["plate","holes"])]
        volume=80*50*10-count*math.pi*9*10
        result.append((f"linear-pattern-{i+1:02d}",document("generated patterned plate",fs),volume))
    # 10. Circular bolt circles complete the 50-case corpus.
    for i,(count,radius) in enumerate([(4,20),(6,24),(8,30),(5,18),(10,32)]):
        fs=[node("disc","cylinder",{"diameter":80,"height":10}),node("hole","cylinder",{"diameter":6,"height":14,"position":[radius,0,-2]}),node("holes","circular_pattern",{"count":count,"axis":"Z","center":[0,0,0]},["hole"]),node("finished","cut",{},["disc","holes"])]
        result.append((f"circular-pattern-{i+1:02d}",document("generated bolt circle",fs),math.pi*40**2*10-count*math.pi*9*10))
    if len(result)!=50: raise AssertionError(f"fixture generator produced {len(result)} cases")
    return result


def write_fixtures(corpus):
    FIXTURES.mkdir(parents=True,exist_ok=True)
    for identifier,doc,volume in corpus:
        payload={"id":identifier,"document":doc,"expected":{"volumeMm3":volume}}
        (FIXTURES/f"{identifier}.json").write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")


def load_fixtures(corpus):
    files=sorted(FIXTURES.glob("*.json"))
    if len(files)!=50:
        write_fixtures(corpus); files=sorted(FIXTURES.glob("*.json"))
    loaded=[json.loads(path.read_text(encoding="utf-8")) for path in files]
    return [(item["id"],item["document"],item["expected"]["volumeMm3"]) for item in loaded]


def percentile(values,p):
    return statistics.quantiles(values,n=100,method="inclusive")[p-1] if len(values)>=2 else values[0]


def bbox_delta(a,b):
    return max(abs(a[axis]-b[axis]) for axis in ("x","y","z"))


def check_case(identifier,doc,expected,workdir):
    clear_generated_cache()
    started=time.perf_counter(); result=build_generated(doc,["mesh","step","stl"]); elapsed=(time.perf_counter()-started)*1000
    if result["status"]!="ok": raise AssertionError(f"{identifier}: {result['diagnostics']}")
    volume=result["stats"]["volumeMm3"]
    if not math.isclose(volume,expected,rel_tol=1e-7,abs_tol=1e-6): raise AssertionError(f"{identifier}: volume {volume} != {expected}")
    build_id=result["id"]; step=workdir/f"{build_id}.step"; stl=workdir/f"{build_id}.stl"
    imported=cq.importers.importStep(str(step)).val()
    if not imported.isValid() or len(imported.Solids())!=1: raise AssertionError(f"{identifier}: STEP invalid")
    step_vol=float(imported.Volume()); step_bbox=shape_bbox(imported)
    mesh_bbox=mesh_bbox_from_viewport(result["mesh"])
    mesh_volume=mesh_volume_mm3(result["mesh"])
    # Binary STL triangle parse is deliberately independent of OCCT import.
    stl_info=parse_stl(stl)
    if stl_info["triangles"]<=0: raise AssertionError(f"{identifier}: STL has no triangles")
    if abs(step_vol-volume)/volume>1e-8: raise AssertionError(f"{identifier}: STEP volume drift")
    if bbox_delta(step_bbox,result["stats"]["bboxMm"])>.01: raise AssertionError(f"{identifier}: STEP bbox drift")
    if bbox_delta(mesh_bbox,{"x":result["stats"]["bboxMm"]["x"],"y":result["stats"]["bboxMm"]["z"],"z":result["stats"]["bboxMm"]["y"]})>.1: raise AssertionError(f"{identifier}: mesh bbox drift")
    if bbox_delta(stl_info["bboxMm"],result["stats"]["bboxMm"])>.1: raise AssertionError(f"{identifier}: STL bbox drift")
    if abs(stl_info["volumeMm3"]-volume)/volume>.005: raise AssertionError(f"{identifier}: STL mesh volume drift")
    if abs(mesh_volume-volume)/volume>.005: raise AssertionError(f"{identifier}: viewport mesh volume drift")
    # Warm run is immediately paired with this cold build, with identical
    # mesh+STEP+STL outputs.  A fresh worker job intentionally has a cold cache.
    began=time.perf_counter(); warm=build_generated(doc,["mesh","step","stl"]); warm_ms=(time.perf_counter()-began)*1000
    if warm["status"]!="ok" or not math.isclose(warm["stats"]["volumeMm3"],expected,rel_tol=1e-7): raise AssertionError(f"warm case {identifier} failed")
    if warm["stats"]["cacheHits"]!=sum(not f.get("suppressed",False) for f in doc["features"]): raise AssertionError(f"warm case {identifier} missed unchanged features")
    cold_mesh_hash=hashlib.sha256(json.dumps(result["mesh"],sort_keys=True,separators=(",",":")).encode()).hexdigest()
    warm_mesh_hash=hashlib.sha256(json.dumps(warm["mesh"],sort_keys=True,separators=(",",":")).encode()).hexdigest()
    if cold_mesh_hash!=warm_mesh_hash: raise AssertionError(f"warm case {identifier} changed deterministic mesh")
    warm_record={"id":identifier,"warmMs":warm_ms,"cacheHits":warm["stats"]["cacheHits"],"meshVertices":len(warm["mesh"]["vertices"]),"meshTriangles":len(warm["mesh"]["faces"]),"errorCount":len(warm.get("diagnostics",[]))}
    warm_record.update(meshHash=warm_mesh_hash,identicalColdMesh=True)
    cold_record={"id":identifier,"coldMs":elapsed,"volumeMm3":volume,"stepVolumeMm3":step_vol,"stepBBoxMm":step_bbox,"meshBBoxMm":mesh_bbox,"meshVolumeMm3":mesh_volume,"meshHash":cold_mesh_hash,"stl":stl_info,"meshVertices":len(result["mesh"]["vertices"]),"stats":result["stats"]}
    for suffix in ("step","stl"):
        (workdir/f"{result['id']}.{suffix}").unlink(); (workdir/f"{warm['id']}.{suffix}").unlink()
    return cold_record,warm_record


def shape_bbox(shape):
    bounds=shape.BoundingBox(); return {"x":float(bounds.xlen),"y":float(bounds.ylen),"z":float(bounds.zlen)}


def mesh_bbox_from_viewport(mesh):
    points=mesh["vertices"]
    return {"x":max(p[0] for p in points)-min(p[0] for p in points),"y":max(p[1] for p in points)-min(p[1] for p in points),"z":max(p[2] for p in points)-min(p[2] for p in points)}


def mesh_volume_mm3(mesh):
    volume=0
    for ia,ib,ic in mesh["faces"]:
        a,b,c=[mesh["vertices"][i] for i in (ia,ib,ic)]
        volume+=(a[0]*(b[1]*c[2]-b[2]*c[1])+a[1]*(b[2]*c[0]-b[0]*c[2])+a[2]*(b[0]*c[1]-b[1]*c[0]))/6
    return abs(volume)


def parse_stl(path):
    data=path.read_bytes()
    if len(data)<84: raise AssertionError("STL header missing")
    count=int.from_bytes(data[80:84],"little")
    if len(data)!=84+50*count: raise AssertionError("binary STL length mismatch")
    lo=[math.inf]*3; hi=[-math.inf]*3; volume=0
    for i in range(count):
        values=struct.unpack_from("<12fH",data,84+i*50)
        a,b,c=[values[j:j+3] for j in (3,6,9)]
        for p in (a,b,c):
            if not all(math.isfinite(v) for v in p): raise AssertionError("STL nonfinite vertex")
            for k in range(3): lo[k]=min(lo[k],p[k]); hi[k]=max(hi[k],p[k])
        volume+=(a[0]*(b[1]*c[2]-b[2]*c[1])+a[1]*(b[2]*c[0]-b[0]*c[2])+a[2]*(b[0]*c[1]-b[1]*c[0]))/6
    return {"triangles":count,"bboxMm":dict(zip("xyz",[hi[i]-lo[i] for i in range(3)])),"volumeMm3":abs(volume),"bytes":len(data)}


def fuzz_validation(corpus,iterations=10000):
    rng=random.Random(20261012); accepted=rejected=crashed=0; kernel_calls=0; counts={}
    base=next(doc for identifier,doc,_ in corpus if identifier.startswith("box-"))
    from backend import generative_engine
    def forbidden_kernel(*args,**kwargs):
        nonlocal kernel_calls
        kernel_calls+=1
        raise AssertionError("schema validation entered geometry kernel")
    # Instrument the actual kernel facade and feature dispatcher.  The fuzz
    # path must remain validation-only even if that implementation changes.
    with patch.object(generative_engine.adapter,"_require",side_effect=forbidden_kernel),patch.object(generative_engine,"_operation",side_effect=forbidden_kernel):
        positive_controls=sum(bool(validate_generic_document(doc)) for _,doc,_ in corpus)
        outcomes=_mutate_and_validate(base,rng,iterations,counts)
        accepted,rejected,crashed=outcomes
    if accepted or crashed or kernel_calls: raise AssertionError(f"validation fuzz unsafe accepted={accepted} crashed={crashed} kernel={kernel_calls}")
    return {"iterations":iterations,"seed":20261012,"accepted":accepted,"rejected":rejected,"crashed":crashed,"kernelCalls":kernel_calls,"positiveControlsAccepted":positive_controls,"mutationCounts":counts}


def _mutate_and_validate(base,rng,iterations,counts):
    accepted=rejected=crashed=0
    for i in range(iterations):
        value=copy.deepcopy(base); mode=i%14
        counts[str(mode)]=counts.get(str(mode),0)+1
        feature=value["features"][0]
        if mode==0: feature["op"]="eval"
        elif mode==1: feature["params"].pop("width",None)
        elif mode==2: feature["params"]["unknown"]=1
        elif mode==3: feature["params"]["width"]=float("nan")
        elif mode==4: feature["params"]["width"]="$missing"
        elif mode==5: feature["id"]="../unsafe"
        elif mode==6: value["outputId"]="missing"
        elif mode==7: value["features"].append(node("orphan","box",{"width":2,"depth":2,"height":2}))
        elif mode==8: feature["params"]["width"]=-rng.random()*2000
        elif mode==9: value["parameters"]={"p":float("inf")}
        elif mode==10: feature["params"]["width"]="1+2"
        elif mode==11: value["features"][0]["suppressed"]=True
        elif mode==12:
            value["features"]=[node("cycle_a","transform",{"translation":[1,0,0]},["cycle_b"]),node("cycle_b","transform",{"translation":[0,1,0]},["cycle_a"])]
            value["outputId"]="cycle_a"
        else: feature["params"]["position"]=[rng.uniform(2001,10000),0,0]
        try:
            validate_generic_document(value); accepted+=1
        except (ValueError,TypeError,OverflowError,GenericValidationError): rejected+=1
        except Exception: crashed+=1
    return accepted,rejected,crashed


def main(argv=None):
    parser=argparse.ArgumentParser(); parser.add_argument("--write-fixtures",action="store_true"); parser.add_argument("--fuzz",type=int,default=10000); args=parser.parse_args(argv)
    corpus=cases()
    if args.write_fixtures or len(list(FIXTURES.glob("*.json")))!=50: write_fixtures(corpus)
    corpus=load_fixtures(corpus)
    started=time.perf_counter(); records=[]; warm=[]
    from backend import generative_engine
    original_exports=generative_engine.EXPORT_DIR
    process=psutil.Process(); rss_samples=[process.memory_info().rss]; stop_sampler=threading.Event()
    cpu_started=process.cpu_times()
    def sample_rss():
        while not stop_sampler.wait(.05): rss_samples.append(process.memory_info().rss)
    sampler=threading.Thread(target=sample_rss,daemon=True); sampler.start()
    with tempfile.TemporaryDirectory(prefix="aegis-generated-release-") as temporary:
        workdir=Path(temporary)
        generative_engine.EXPORT_DIR=workdir
        try:
            for identifier,doc,expected in corpus:
                cold_record,warm_record=check_case(identifier,doc,expected,workdir)
                records.append(cold_record); warm.append(warm_record)
        finally:
            generative_engine.EXPORT_DIR=original_exports
    fuzz=fuzz_validation(corpus,args.fuzz)
    stop_sampler.set(); sampler.join(); cpu_finished=process.cpu_times()
    cold_ms=[r["coldMs"] for r in records]; warm_ms=[r["warmMs"] for r in warm]
    drift={
        "stepBBoxMaxMm":max(bbox_delta(r["stepBBoxMm"],r["stats"]["bboxMm"]) for r in records),
        "meshBBoxMaxMm":max(bbox_delta(r["meshBBoxMm"],{"x":r["stats"]["bboxMm"]["x"],"y":r["stats"]["bboxMm"]["z"],"z":r["stats"]["bboxMm"]["y"]}) for r in records),
        "stlBBoxMaxMm":max(bbox_delta(r["stl"]["bboxMm"],r["stats"]["bboxMm"]) for r in records),
        "stepVolumeMaxFraction":max(abs(r["stepVolumeMm3"]-r["volumeMm3"])/r["volumeMm3"] for r in records),
        "meshVolumeMaxFraction":max(abs(r["meshVolumeMm3"]-r["volumeMm3"])/r["volumeMm3"] for r in records),
        "stlVolumeMaxFraction":max(abs(r["stl"]["volumeMm3"]-r["volumeMm3"])/r["volumeMm3"] for r in records),
    }
    fixture_hash=hashlib.sha256(json.dumps(corpus,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    report={"phase":"generated-feature-graph-release","generatedAt":time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()),"seed":20261012,"passed":True,
            "fixtureCount":len(records),"compositionFamilies":10,"cold":records,"warm":warm,"fuzz":fuzz,
            "fixtureCorpusSha256":fixture_hash,"drift":drift,
            "latencyMs":{"coldP50":statistics.median(cold_ms),"coldP95":percentile(cold_ms,95),"warmP50":statistics.median(warm_ms),"warmP95":percentile(warm_ms,95)},
            "cache":generated_cache_info(),"limits":{"stepBBoxMm":.01,"meshBBoxMm":.1,"stepVolumeFraction":1e-8,"stlVolumeFraction":.005,"meshVolumeFraction":.005},
            "runtime":{"python":sys.version.split()[0],"platform":sys.platform,"versions":generative_engine.adapter.versions},
            "resources":{"processRssStartBytes":rss_samples[0],"processRssMaxObservedBytes":max(rss_samples),"rssSamplingIntervalSeconds":.05,"processCpuSeconds":cpu_finished.user+cpu_finished.system-cpu_started.user-cpu_started.system,"measurementScope":"entire release verifier process; not exact per-worker peak"},
            "scopeNotes":["50 independently varied non-template GenericDocument v2 DAGs across 10 composition families.","STEP readback is performed by the same OCCT/CadQuery family; independent SolidWorks/FreeCAD import is not claimed.","The provider/cloud path is excluded; these are local deterministic geometry and validation gates.","RSS/CPU hard limits are covered by the separate supervised jobs gate; this report records synchronous same-process execution.","Warm cache measurements share one Python process; job workers intentionally use fresh processes and do not share this cache."],
            "totalSeconds":time.perf_counter()-started}
    REPORT_JSON.parent.mkdir(parents=True,exist_ok=True); REPORT_JSON.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    REPORT_MD.write_text(render_markdown(report),encoding="utf-8")
    print(json.dumps({"passed":True,"fixtures":50,"fuzz":fuzz,"latencyMs":report["latencyMs"],"report":str(REPORT_JSON)},ensure_ascii=False))
    return 0


def render_markdown(report):
    return """# Generated Feature Graph Release Gate

本报告验证 v2 通用特征图的几何执行闭环。样例是固定的 10 类组合，共 50 个非模板文档，不是 50 次真实 AI 生成；每个文档都由 OCCT B-Rep 生成网格并导出 STEP/STL。STEP 用同一 CadQuery/OCCT 家族回读，不能替代 SolidWorks、FreeCAD 或 Onshape 的独立互操作验收。

| Gate | Result |
| --- | --- |
| 通用文档样例 | {fixtureCount}/50 |
| 冷构建 P50/P95 | {coldP50:.1f} / {coldP95:.1f} ms |
| 热缓存 P50/P95 | {warmP50:.1f} / {warmP95:.1f} ms |
| schema fuzz | {fuzzIter} 次，接受 {fuzzAccepted}，拒绝 {fuzzRejected}，崩溃 {fuzzCrash} |
| schema 正例对照 | 50 个有效文档均接受，内核调用 0 次（已插桩） |
| STEP 包络/体积阈值 | ≤0.01 mm / 1e-8 |
| 网格包络阈值 | ≤0.10 mm |
| 网格/STL 实体体积误差阈值 | ≤0.5% |
| 热缓存一致性 | 50 次网格哈希与冷构建一致 |
| 进程 RSS 采样最大值 | {rssMiB:.1f} MiB（每 50 ms 采样整个验证进程） |

## 组合覆盖

box、cylinder、stepped shaft union、revolve profile/ring、pocket boolean、asymmetric concave bracket、open shell、transform boolean、linear pattern、circular pattern。

## 证据边界

- 构建、网格、质量属性、STEP 和 STL 都来自同一个最终 B-Rep。
- 几何参数只接受有限数字或 `$parameter` 引用，派生关系另由白名单 AST 验证；模糊验证 10000 个固定种子变异，拒绝未知操作、循环、孤立特征、非法 ID、NaN、文本公式和越界值，且不进入几何内核。有效 AST 与联动另外由参数测试覆盖。
- 同进程冷/热内核计时使用已加载的运行时，不含模型网络、排队或新作业进程启动成本；不能当作用户端到端延迟。
- 这份报告不宣称任意自由曲面、装配、工程图、商业发布或跨 CAD 软件互操作已经完成。
- 作业隔离、取消、超时和资源监控由 `backend/jobs.py` 的独立发布门另行验证。
""".format(fixtureCount=report["fixtureCount"],coldP50=report["latencyMs"]["coldP50"],coldP95=report["latencyMs"]["coldP95"],warmP50=report["latencyMs"]["warmP50"],warmP95=report["latencyMs"]["warmP95"],fuzzIter=report["fuzz"]["iterations"],fuzzAccepted=report["fuzz"]["accepted"],fuzzRejected=report["fuzz"]["rejected"],fuzzCrash=report["fuzz"]["crashed"],rssMiB=report["resources"]["processRssMaxObservedBytes"]/1024**2)


if __name__=="__main__": raise SystemExit(main())
