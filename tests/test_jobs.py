"""Spawn-safe worker lifecycle, publication boundary and restart recovery."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

import psutil
import pytest

from backend.jobs import JobError, JobManager, TERMINAL


def job_doc(name="success"):
    return {"schemaVersion":"2.0","documentId":str(uuid4()),"name":name,"features":[{"id":"base","op":"box","params":{"width":20,"depth":15,"height":10}}],"outputId":"base"}


def lifecycle_worker(request,stage,result_path):
    """Server-owned test target.  Document name selects fixture behavior only."""
    stage=Path(stage); name=request["document"]["name"]
    if name=="crash": os._exit(24)
    if name=="cpu":
        while True: sum(range(100000))
    if name=="memory":
        allocation=bytearray(80*1024**2)
        allocation[0]=123
        while True: time.sleep(.1)
    if name=="descendant":
        child=subprocess.Popen([sys.executable,"-c","import time; time.sleep(60)"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        (stage/"child-pid.txt").write_text(str(child.pid),encoding="utf-8")
        time.sleep(60)
    if name in {"slow","prewrite"}:
        (stage/"aaaaaaaaaaaa.step").write_bytes(b"private-until-supervisor-success")
        time.sleep(60)
    if name=="parallel": time.sleep(.5)
    build_id=uuid4().hex[:12]
    files={}
    for fmt in request["exports"]:
        if fmt=="mesh": continue
        (stage/f"{build_id}.{fmt}").write_bytes((build_id+"-"+fmt).encode())
        files[fmt]=f"/api/export/{build_id}?format={fmt}"
    result={"id":build_id,"status":"ok","files":files,"diagnostics":[],"stats":{"valid":True},"mesh":{"vertices":[],"faces":[]},"document":request["document"]}
    Path(result_path).write_text(json.dumps(result),encoding="utf-8")


@pytest.fixture
def manager(tmp_path):
    value=JobManager(runtime_dir=tmp_path/"jobs",exports_dir=tmp_path/"exports",worker_target=lifecycle_worker)
    yield value
    value.shutdown()


def wait_job(manager,job_id,timeout=20):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        result=manager.get(job_id)
        if result["state"] in TERMINAL: return result
        time.sleep(.03)
    pytest.fail(f"job did not finish: {manager.get(job_id)}")


def wait_state(manager,job_id,state,timeout=10):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        record=manager.get(job_id)
        if record["state"]==state: return record
        time.sleep(.02)
    pytest.fail(f"expected {state}: {manager.get(job_id)}")


def test_success_only_supervisor_publishes_and_persists(manager):
    record=manager.submit(job_doc(),["step","stl"])
    assert record["state"]=="queued" and len(record["id"])==32
    result=wait_job(manager,record["id"])
    assert result["state"]=="succeeded" and result["result"]["status"]=="ok"
    identifier=result["result"]["id"]
    assert (manager.exports_dir/f"{identifier}.step").is_file()
    assert (manager.exports_dir/f"{identifier}.stl").is_file()
    directory=manager.runtime_dir/record["id"]
    assert json.loads((directory/"state.json").read_text(encoding="utf-8"))["state"]=="succeeded"
    assert json.loads((directory/"request.json").read_text(encoding="utf-8"))["document"]==record["document"]


def test_cancel_running_private_stage_no_publish_healthy_next(manager):
    record=manager.submit(job_doc("prewrite"),["step"])
    wait_state(manager,record["id"],"running")
    stage=manager.runtime_dir/record["id"]/"stage"
    end=time.monotonic()+10
    while not (stage/"aaaaaaaaaaaa.step").exists() and time.monotonic()<end: time.sleep(.02)
    assert (stage/"aaaaaaaaaaaa.step").exists()
    assert list(manager.exports_dir.iterdir())==[]
    cancelled=manager.cancel(record["id"])
    assert cancelled["state"]=="cancelled" and cancelled["result"] is None
    assert list(manager.exports_dir.iterdir())==[]
    recovered=wait_job(manager,manager.submit(job_doc())["id"])
    assert recovered["state"]=="succeeded"


def test_timeout_stops_work_process_and_next_job_runs(manager):
    record=manager.submit(job_doc("slow"),["step"],timeoutSeconds=.4)
    result=wait_job(manager,record["id"])
    assert result["state"]=="timeout" and result["error"]["code"]=="JOB_TIMEOUT"
    assert result["result"] is None and list(manager.exports_dir.iterdir())==[]
    assert wait_job(manager,manager.submit(job_doc())["id"])["state"]=="succeeded"


def test_worker_crash_isolated(manager):
    result=wait_job(manager,manager.submit(job_doc("crash"))["id"])
    assert result["state"]=="failed" and result["error"]["code"]=="WORKER_CRASH"
    assert wait_job(manager,manager.submit(job_doc())["id"])["state"]=="succeeded"


def test_two_concurrent_jobs_have_independent_files(manager):
    first=manager.submit(job_doc("parallel"),["step"])
    second=manager.submit(job_doc("parallel"),["step"])
    end=time.monotonic()+10
    simultaneous=False
    while time.monotonic()<end:
        states=[manager.get(r["id"])["state"] for r in (first,second)]
        if states==["running","running"]: simultaneous=True; break
        time.sleep(.02)
    assert simultaneous
    a,b=[wait_job(manager,r["id"]) for r in (first,second)]
    assert a["state"]==b["state"]=="succeeded"
    assert a["result"]["id"]!=b["result"]["id"]
    assert len(list(manager.exports_dir.glob("*.step")))==2


def test_queue_limit_queued_cancel(tmp_path):
    value=JobManager(runtime_dir=tmp_path/"jobs",exports_dir=tmp_path/"exports",max_running=1,max_queue=1,worker_target=lifecycle_worker)
    try:
        first=value.submit(job_doc("slow")); wait_state(value,first["id"],"running")
        second=value.submit(job_doc())
        with pytest.raises(JobError,match="队列"): value.submit(job_doc())
        assert value.cancel(second["id"])["state"]=="cancelled"
        assert value.cancel(first["id"])["state"]=="cancelled"
    finally: value.shutdown()


def test_cancel_kills_descendants(manager):
    record=manager.submit(job_doc("descendant"))
    path=manager.runtime_dir/record["id"]/"stage"/"child-pid.txt"
    end=time.monotonic()+10
    while not path.exists() and time.monotonic()<end: time.sleep(.02)
    assert path.exists()
    child_pid=int(path.read_text(encoding="utf-8"))
    assert psutil.pid_exists(child_pid)
    manager.cancel(record["id"])
    end=time.monotonic()+3
    while psutil.pid_exists(child_pid) and time.monotonic()<end: time.sleep(.02)
    assert not psutil.pid_exists(child_pid)


@pytest.mark.parametrize("kind,limits,code",[("memory",{"memory_limit_bytes":20*1024**2},"JOB_MEMORY_LIMIT"),("cpu",{"cpu_limit_seconds":.1},"JOB_CPU_LIMIT")])
def test_resource_watchdog(tmp_path,kind,limits,code):
    value=JobManager(runtime_dir=tmp_path/"jobs",exports_dir=tmp_path/"exports",worker_target=lifecycle_worker,**limits)
    try:
        result=wait_job(value,value.submit(job_doc(kind))["id"])
        assert result["state"]=="failed" and result["error"]["code"]==code
        assert result["resources"]["limitMode"]=="watchdog"
        assert not list(value.exports_dir.iterdir())
    finally: value.shutdown()


def test_restart_recovers_completed_and_marks_interrupted(tmp_path):
    jobs=tmp_path/"jobs"; exports=tmp_path/"exports"
    value=JobManager(runtime_dir=jobs,exports_dir=exports,worker_target=lifecycle_worker)
    finished=wait_job(value,value.submit(job_doc())["id"])
    value.shutdown()
    interrupted_id=uuid4().hex; directory=jobs/interrupted_id; directory.mkdir(); (directory/"stage").mkdir()
    (directory/"stage"/"aaaaaaaaaaaa.step").write_bytes(b"never-published")
    interrupted=dict(finished,id=interrupted_id,state="running",result=None,error=None)
    (directory/"state.json").write_text(json.dumps(interrupted),encoding="utf-8")
    restored=JobManager(runtime_dir=jobs,exports_dir=exports,worker_target=lifecycle_worker)
    try:
        assert restored.get(finished["id"])["result"]==finished["result"]
        recovered=restored.get(interrupted_id)
        assert recovered["state"]=="failed" and recovered["error"]["code"]=="JOB_INTERRUPTED"
        assert not (directory/"stage").exists()
        assert not (exports/"aaaaaaaaaaaa.step").exists()
    finally: restored.shutdown()


@pytest.mark.parametrize("identifier",["../etc", "a"*31, "A"*32, "z"*32, "a"*33])
def test_job_ids_are_server_owned(manager,identifier):
    with pytest.raises(JobError): manager.get(identifier)
    with pytest.raises(JobError): manager.cancel(identifier)


def test_export_quota_and_retention(tmp_path):
    value=JobManager(runtime_dir=tmp_path/"jobs",exports_dir=tmp_path/"exports",max_queue=1,max_running=1,retention=2,export_quota_bytes=10,worker_target=lifecycle_worker)
    try:
        for _ in range(3): assert wait_job(value,value.submit(job_doc())["id"])["state"]=="succeeded"
        assert len(list(value.runtime_dir.iterdir()))==2
        (value.exports_dir/"existing.step").write_bytes(b"1234567890")
        with pytest.raises(JobError) as caught: value.submit(job_doc())
        assert caught.value.code=="EXPORT_QUOTA_EXCEEDED"
    finally: value.shutdown()


def test_result_that_exceeds_quota_never_publishes(tmp_path):
    value=JobManager(runtime_dir=tmp_path/"jobs",exports_dir=tmp_path/"exports",export_quota_bytes=1,worker_target=lifecycle_worker)
    try:
        result=wait_job(value,value.submit(job_doc(),["step"])["id"])
        assert result["state"]=="failed" and result["error"]["code"]=="EXPORT_QUOTA_EXCEEDED"
        assert not list(value.exports_dir.iterdir())
    finally: value.shutdown()


def test_real_occt_worker_and_step_export(tmp_path):
    value=JobManager(runtime_dir=tmp_path/"jobs",exports_dir=tmp_path/"exports")
    try:
        result=wait_job(value,value.submit(job_doc(),["mesh","step"])["id"],timeout=30)
        assert result["state"]=="succeeded",result
        assert result["result"]["stats"]["volumeMm3"]==pytest.approx(3000)
        assert result["result"]["mesh"]["faces"]
        identifier=result["result"]["id"]
        assert (value.exports_dir/f"{identifier}.step").stat().st_size>1000
        assert result["resources"]["peakRssBytes"]>0
    finally: value.shutdown()


def test_links_refused_before_manager_start(tmp_path,monkeypatch):
    import backend.jobs as module
    original=module._reparse
    unsafe=tmp_path/"unsafe"
    monkeypatch.setattr(module,"_reparse",lambda p:p==unsafe or original(p))
    with pytest.raises(JobError,match="junction"): JobManager(runtime_dir=unsafe,exports_dir=tmp_path/"exports")


def test_pruned_cancelled_queue_id_cannot_kill_dispatcher(tmp_path):
    value=JobManager(runtime_dir=tmp_path/"jobs",exports_dir=tmp_path/"exports",max_running=1,max_queue=1,retention=2,worker_target=lifecycle_worker)
    try:
        running=value.submit(job_doc("slow")); wait_state(value,running["id"],"running")
        cancelled=value.submit(job_doc()); value.cancel(cancelled["id"])
        # The running task holds the dispatcher.  Submitting the replacement
        # prunes the cancelled record while its ID remains in the queue.
        replacement=value.submit(job_doc())
        with pytest.raises(JobError): value.get(cancelled["id"])
        value.cancel(running["id"])
        completed=wait_job(value,replacement["id"])
        assert completed["state"]=="succeeded"
        assert value._dispatcher.is_alive()
    finally: value.shutdown()
