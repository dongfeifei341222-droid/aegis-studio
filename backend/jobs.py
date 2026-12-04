"""Persisted CAD jobs supervised outside the API process.

Each job runs OCCT in a fresh spawn process.  RSS/CPU watchdogs are monitored
limits (not OS-enforced allocation caps).  Only the supervisor publishes files,
after successful completion; cancellation kills the worker and descendants.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import copy
import json
import math
import multiprocessing
import os
from pathlib import Path
import re
import shutil
import stat
import threading
import time
from typing import Any, Callable, Iterable, Mapping
import uuid

import psutil
from .runtime_paths import data_root

ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")
EXPORT_PATTERN = re.compile(r"^[0-9a-f]{12}$")
TERMINAL = {"succeeded","failed","cancelled","timeout"}
DEFAULT_RUNTIME = data_root() / "runtime" / "jobs"
DEFAULT_EXPORTS = data_root() / "exports"


class JobError(RuntimeError):
    def __init__(self,code: str,message: str,status: int = 400):
        self.code,self.message,self.status = code,message,status
        super().__init__(message)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _reparse(path: Path) -> bool:
    try:
        info=path.lstat()
        return path.is_symlink() or bool(getattr(info,"st_file_attributes",0)&getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0x400))
    except FileNotFoundError:
        return False


def _safe_root(path: Path) -> Path:
    path=path.absolute()
    # Refuse a reparse point in any existing ancestor, not just the leaf.
    for ancestor in [path,*path.parents]:
        if _reparse(ancestor): raise JobError("UNSAFE_JOB_PATH","任务目录包含符号链接或 junction",500)
    path.mkdir(parents=True,exist_ok=True)
    if not path.is_dir(): raise JobError("UNSAFE_JOB_PATH","任务目录不是目录",500)
    return path.resolve()


def _safe_child(root: Path,child: Path) -> Path:
    absolute=child.absolute()
    if absolute.parent!=root and root not in absolute.parents:
        raise JobError("UNSAFE_JOB_PATH","任务路径超出服务目录",500)
    cursor=absolute
    while cursor!=root:
        if _reparse(cursor): raise JobError("UNSAFE_JOB_PATH","任务路径包含符号链接或 junction",500)
        cursor=cursor.parent
    if _reparse(root): raise JobError("UNSAFE_JOB_PATH","任务根目录被替换",500)
    return absolute


def _atomic_json(path: Path,value: Any) -> None:
    temporary=path.with_name(path.name+".partial")
    if _reparse(path) or _reparse(temporary): raise JobError("UNSAFE_JOB_PATH","记录文件是符号链接",500)
    payload=json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(",",":"))
    with temporary.open("w",encoding="utf-8") as handle:
        handle.write(payload); handle.flush(); os.fsync(handle.fileno())
    temporary.replace(path)


def _default_worker(request: dict[str,Any],stage: str,result_path: str) -> None:
    # Import only in the process: no OCCT shape is pickled or shared with API.
    from . import engine, generative_engine
    from .generative_schema import validate_generic_document
    from .schema import CadDocument
    engine.EXPORT_DIR=Path(stage); generative_engine.EXPORT_DIR=Path(stage)
    document=request["document"]
    if document.get("schemaVersion")=="2.0":
        result=generative_engine.build_generated(validate_generic_document(document),request["exports"])
    else:
        parsed=CadDocument.model_validate(document)
        result=engine.build(parsed.template,parsed.model,exports=request["exports"],document=parsed)
    _atomic_json(Path(result_path),result)


def _worker_entry(target: Callable[...,None],request: dict[str,Any],stage: str,result_path: str,parent_pid: int) -> None:
    # Abnormal API exit must not leave an orphan calculation running forever.
    def watch_parent() -> None:
        while True:
            time.sleep(.25)
            if not psutil.pid_exists(parent_pid): os._exit(91)
    threading.Thread(target=watch_parent,daemon=True).start()
    target(request,stage,result_path)


def _kill_tree(process: multiprocessing.Process | None) -> None:
    if process is None or process.pid is None: return
    children=[]
    try: children=psutil.Process(process.pid).children(recursive=True)
    except psutil.Error: pass
    for child in reversed(children):
        try: child.kill()
        except psutil.Error: pass
    try:
        if process.is_alive(): process.kill()
    except (OSError,ValueError): pass
    process.join(timeout=1)
    if children: psutil.wait_procs(children,timeout=1)


class JobManager:
    def __init__(self,*,runtime_dir: str | Path=DEFAULT_RUNTIME,exports_dir: str | Path=DEFAULT_EXPORTS,
                 max_queue: int=8,max_running: int=2,retention: int=64,timeout_seconds: float=60,
                 memory_limit_bytes: int=1024**3,cpu_limit_seconds: float=60,
                 export_quota_bytes: int=1024**3,worker_target: Callable[...,None] | None=None,
                 poll_interval: float=.05):
        if max_queue<1 or max_running<1 or retention<max_running+max_queue:
            raise ValueError("invalid job concurrency/retention")
        if any(not math.isfinite(v) or v<=0 for v in (timeout_seconds,memory_limit_bytes,cpu_limit_seconds,export_quota_bytes,poll_interval)):
            raise ValueError("invalid job limits")
        self.runtime_dir=_safe_root(Path(runtime_dir)); self.exports_dir=_safe_root(Path(exports_dir))
        self.max_queue,self.max_running,self.retention=max_queue,max_running,retention
        self.timeout_seconds,self.memory_limit_bytes,self.cpu_limit_seconds=timeout_seconds,memory_limit_bytes,cpu_limit_seconds
        self.export_quota_bytes,self.poll_interval=export_quota_bytes,poll_interval
        self.worker_target=worker_target or _default_worker
        self._ctx=multiprocessing.get_context("spawn")
        self._condition=threading.Condition(threading.RLock())
        self._records: dict[str,dict[str,Any]]={}; self._queue: deque[str]=deque()
        self._active: set[str]=set(); self._processes: dict[str,Any]={}
        self._cancel_events: dict[str,threading.Event]={}; self._threads: dict[str,threading.Thread]={}
        self._closing=False
        self._recover()
        self._dispatcher=threading.Thread(target=self._dispatch,daemon=True,name="cad-job-dispatch")
        self._dispatcher.start()

    def _job_dir(self,job_id: str) -> Path:
        if not isinstance(job_id,str) or not ID_PATTERN.fullmatch(job_id): raise JobError("JOB_NOT_FOUND","任务不存在",404)
        return _safe_child(self.runtime_dir,self.runtime_dir/job_id)

    def _persist(self,record: dict[str,Any]) -> None:
        directory=self._job_dir(record["id"])
        _atomic_json(_safe_child(self.runtime_dir,directory/"state.json"),record)

    def _recover(self) -> None:
        for directory in self.runtime_dir.iterdir():
            if not ID_PATTERN.fullmatch(directory.name) or _reparse(directory) or not directory.is_dir(): continue
            state=directory/"state.json"
            if _reparse(state) or not state.is_file() or state.stat().st_size>128*1024**2: continue
            try:
                record=json.loads(state.read_text(encoding="utf-8"))
                if record.get("id")!=directory.name or record.get("state") not in TERMINAL|{"queued","running"}: continue
                if record["state"] in {"queued","running"}:
                    record.update(state="failed",updatedAt=_now(),result=None,error={"code":"JOB_INTERRUPTED","message":"服务重启中断了未完成任务"},diagnostics=[{"code":"JOB_INTERRUPTED","severity":"error","operation":"job","featureId":None,"message":"服务重启中断了未完成任务"}])
                    self._persist(record)
                    self._clean_stage(record["id"])
                self._records[record["id"]]=record
            except (OSError,ValueError,TypeError): continue
        self._prune()

    def _public(self,record: dict[str,Any]) -> dict[str,Any]:
        value=copy.deepcopy(record)
        if value["state"]=="queued":
            pending=[i for i in self._queue if self._records.get(i,{}).get("state")=="queued"]
            value["queuePosition"]=pending.index(value["id"])+1 if value["id"] in pending else 1
        return value

    def _export_size(self) -> int:
        if _reparse(self.exports_dir): raise JobError("UNSAFE_JOB_PATH","导出根目录被替换",500)
        return sum(path.stat().st_size for path in self.exports_dir.iterdir() if path.is_file() and not _reparse(path))

    def submit(self,document: Mapping[str,Any] | Any,exports: Iterable[str]=("mesh",),timeoutSeconds: float | None=None) -> dict[str,Any]:
        from .generative_schema import validate_generic_document
        from .schema import CadDocument
        source=document.model_dump(mode="json") if hasattr(document,"model_dump") else dict(document)
        normalized=(validate_generic_document(source) if source.get("schemaVersion")=="2.0" else CadDocument.model_validate(source)).model_dump(mode="json")
        if isinstance(exports,str): raise JobError("INVALID_EXPORT","导出格式必须为列表",422)
        formats=list(dict.fromkeys(exports))
        if any(fmt not in {"mesh","step","stl","glb","3mf","svg"} for fmt in formats): raise JobError("INVALID_EXPORT","非法导出格式",422)
        timeout=self.timeout_seconds if timeoutSeconds is None else timeoutSeconds
        if isinstance(timeout,bool) or not isinstance(timeout,(int,float)) or not math.isfinite(timeout) or not 0.05<=timeout<=300:
            raise JobError("INVALID_TIMEOUT","计算超时必须在 0.05–300 秒",422)
        with self._condition:
            if self._closing: raise JobError("JOB_SERVICE_STOPPED","任务服务已停止",503)
            queued=sum(r["state"]=="queued" for r in self._records.values())
            if queued>=self.max_queue: raise JobError("JOB_QUEUE_FULL","任务队列已满，请稍后重试",429)
            if self._export_size()>=self.export_quota_bytes: raise JobError("EXPORT_QUOTA_EXCEEDED","导出目录达到容量上限，请清理过期导出",507)
            self._prune(target=self.retention-1)
            if len(self._records)>=self.retention: raise JobError("JOB_STORAGE_FULL","任务存储已满",429)
            job_id=uuid.uuid4().hex; directory=self._job_dir(job_id); directory.mkdir()
            stage=_safe_child(self.runtime_dir,directory/"stage"); stage.mkdir()
            now=_now()
            record={"id":job_id,"state":"queued","createdAt":now,"updatedAt":now,"startedAt":None,"finishedAt":None,
                    "document":normalized,"exports":formats,"timeoutSeconds":float(timeout),"result":None,"diagnostics":[],"error":None,
                    "resources":{"peakRssBytes":0,"cpuSeconds":0,"wallSeconds":0,"limitMode":"watchdog","memoryLimitBytes":self.memory_limit_bytes,"cpuLimitSeconds":self.cpu_limit_seconds}}
            _atomic_json(directory/"request.json",{"document":normalized,"exports":formats,"timeoutSeconds":timeout})
            self._records[job_id]=record; self._cancel_events[job_id]=threading.Event()
            self._persist(record); self._queue.append(job_id); public=self._public(record)
            self._condition.notify_all()
            return public

    def get(self,job_id: str) -> dict[str,Any]:
        with self._condition:
            self._job_dir(job_id)
            if job_id not in self._records: raise JobError("JOB_NOT_FOUND","任务不存在",404)
            return self._public(self._records[job_id])

    def cancel(self,job_id: str) -> dict[str,Any]:
        with self._condition:
            self._job_dir(job_id)
            if job_id not in self._records: raise JobError("JOB_NOT_FOUND","任务不存在",404)
            record=self._records[job_id]
            if record["state"] in TERMINAL: return self._public(record)
            self._cancel_events[job_id].set()
            self._terminal(record,"cancelled","JOB_CANCELLED","任务已取消")
            process=self._processes.get(job_id)
            self._condition.notify_all()
        _kill_tree(process)
        with self._condition:
            if job_id not in self._active: self._clean_stage(job_id)
            return self._public(record)

    def _terminal(self,record: dict[str,Any],state: str,code: str | None=None,message: str | None=None,result: Any=None) -> None:
        record.update(state=state,updatedAt=_now(),finishedAt=_now(),result=result,
                      error={"code":code,"message":message} if code else None)
        record["diagnostics"]=(result or {}).get("diagnostics",[]) if result else [{"code":code,"severity":"error","featureId":None,"operation":"job","message":message,"suggestion":"修改参数或重试；该任务没有发布建模文件"}]
        self._persist(record)

    def _dispatch(self) -> None:
        while True:
            with self._condition:
                while not self._closing and (not self._queue or len(self._active)>=self.max_running): self._condition.wait()
                if self._closing: return
                job_id=self._queue.popleft()
                record=self._records.get(job_id)
                if record is None or record["state"]!="queued": continue
                record.update(state="running",startedAt=_now(),updatedAt=_now())
                self._active.add(job_id); self._persist(record)
                thread=threading.Thread(target=self._run_job,args=(job_id,),daemon=True,name=f"cad-job-{job_id[:8]}")
                self._threads[job_id]=thread; thread.start()

    def _resources(self,process: Any) -> tuple[int,float]:
        rss,cpu=0,0.0
        try:
            parent=psutil.Process(process.pid)
            for child in [parent,*parent.children(recursive=True)]:
                try:
                    rss+=child.memory_info().rss; times=child.cpu_times(); cpu+=times.user+times.system
                except psutil.Error: pass
        except psutil.Error: pass
        return rss,cpu

    def _run_job(self,job_id: str) -> None:
        started=time.monotonic(); process=None
        try:
            directory=self._job_dir(job_id); stage=_safe_child(self.runtime_dir,directory/"stage"); result_path=directory/"result.json"
            with self._condition:
                record=self._records[job_id]; request={"document":record["document"],"exports":record["exports"]}
                if record["state"]=="cancelled": return
                process=self._ctx.Process(target=_worker_entry,args=(self.worker_target,request,str(stage),str(result_path),os.getpid()),daemon=True)
                process.start(); self._processes[job_id]=process
            reason=None
            while process.is_alive():
                with self._condition:
                    if self._cancel_events[job_id].is_set(): reason=("cancelled","JOB_CANCELLED","任务已取消"); break
                    rss,cpu=self._resources(process); wall=time.monotonic()-started
                    resources=record["resources"]
                    resources.update(peakRssBytes=max(resources["peakRssBytes"],rss),cpuSeconds=round(max(resources["cpuSeconds"],cpu),3),wallSeconds=round(wall,3))
                    if wall>record["timeoutSeconds"]: reason=("timeout","JOB_TIMEOUT","计算超时，工作进程已终止"); break
                    if rss>self.memory_limit_bytes: reason=("failed","JOB_MEMORY_LIMIT","计算超过内存监控上限，工作进程已终止"); break
                    if cpu>self.cpu_limit_seconds: reason=("failed","JOB_CPU_LIMIT","计算超过 CPU 时间监控上限，工作进程已终止"); break
                self._cancel_events[job_id].wait(self.poll_interval)
            if reason: _kill_tree(process)
            else: process.join(timeout=1)
            with self._condition:
                record["resources"]["wallSeconds"]=round(time.monotonic()-started,3)
                if record["state"] in TERMINAL: return
                if reason: self._terminal(record,*reason); return
                if process.exitcode!=0:
                    self._terminal(record,"failed","WORKER_CRASH",f"计算工作进程异常退出（{process.exitcode}）"); return
                if _reparse(result_path) or not result_path.is_file() or result_path.stat().st_size>128*1024**2:
                    self._terminal(record,"failed","WORKER_RESULT_INVALID","工作进程没有返回有效结果"); return
                result=json.loads(result_path.read_text(encoding="utf-8"))
                if not isinstance(result,dict) or result.get("status") not in {"ok","error"}:
                    self._terminal(record,"failed","WORKER_RESULT_INVALID","工作进程返回的结果格式无效"); return
                if result["status"]=="error":
                    self._terminal(record,"failed",result=result)
                else:
                    self._publish(job_id,result)
                    self._terminal(record,"succeeded",result=result)
        except Exception as error:
            _kill_tree(process)
            with self._condition:
                record=self._records[job_id]
                if record["state"] not in TERMINAL:
                    self._terminal(record,"failed",getattr(error,"code","JOB_SUPERVISOR_ERROR"),str(error)[:600])
        finally:
            if process and process.is_alive(): _kill_tree(process)
            with self._condition:
                self._processes.pop(job_id,None); self._active.discard(job_id)
                self._clean_stage(job_id); self._condition.notify_all()

    def _publish(self,job_id: str,result: dict[str,Any]) -> None:
        record=self._records[job_id]; stage=self._job_dir(job_id)/"stage"
        files=result.get("files",{}); build_id=result.get("id","")
        if not isinstance(files,dict) or (files and not EXPORT_PATTERN.fullmatch(str(build_id))): raise JobError("WORKER_RESULT_INVALID","导出文件标识无效",500)
        incoming=[]
        for fmt,url in files.items():
            if fmt not in {"step","stl","glb","3mf","svg"} or fmt not in record["exports"] or url!=f"/api/export/{build_id}?format={fmt}": raise JobError("WORKER_RESULT_INVALID","导出文件合同无效",500)
            source=_safe_child(self.runtime_dir,stage/f"{build_id}.{fmt}")
            target=_safe_child(self.exports_dir,self.exports_dir/f"{build_id}.{fmt}")
            if not source.is_file() or source.stat().st_size==0 or target.exists(): raise JobError("WORKER_RESULT_INVALID","导出文件缺失或名称冲突",500)
            incoming.append((source,target))
        if self._export_size()+sum(source.stat().st_size for source,_ in incoming)>self.export_quota_bytes: raise JobError("EXPORT_QUOTA_EXCEEDED","导出结果超出目录容量上限",507)
        written=[]; temporary=[]
        try:
            for source,target in incoming:
                pending=_safe_child(self.exports_dir,target.with_name(f"{build_id}.partial.{target.suffix.lstrip('.')}") )
                if pending.exists(): raise JobError("WORKER_RESULT_INVALID","导出暂存文件名称冲突",500)
                temporary.append(pending); shutil.copyfile(source,pending); pending.replace(target); written.append(target)
        except Exception:
            for path in written: path.unlink(missing_ok=True)
            raise
        finally:
            for path in temporary: path.unlink(missing_ok=True)

    def _clean_stage(self,job_id: str) -> None:
        directory=self._job_dir(job_id); stage=directory/"stage"
        if stage.exists():
            try:
                _safe_child(self.runtime_dir,stage)
                # A compromised worker may create links; refuse traversal.
                entries=list(stage.iterdir())
                if any(_reparse(p) or p.is_dir() for p in entries): return
                for entry in entries:
                    _safe_child(self.runtime_dir,entry).unlink(missing_ok=True)
                stage.rmdir()
            except (OSError,JobError): pass

    def _prune(self,target: int | None=None) -> None:
        target=self.retention if target is None else target
        completed=sorted((r for r in self._records.values() if r["state"] in TERMINAL and r["id"] not in self._active),key=lambda r:r["createdAt"])
        while len(self._records)>target and completed:
            record=completed.pop(0); job_id=record["id"]; directory=self._job_dir(job_id)
            self._clean_stage(job_id)
            known={"state.json","request.json","result.json","state.json.partial","request.json.partial","result.json.partial"}
            entries=list(directory.iterdir())
            if any(entry.name not in known or _reparse(entry) or not entry.is_file() for entry in entries): continue
            for entry in entries: _safe_child(self.runtime_dir,entry).unlink()
            directory.rmdir(); self._records.pop(job_id,None); self._cancel_events.pop(job_id,None); self._threads.pop(job_id,None)

    def shutdown(self,wait: bool=True) -> None:
        with self._condition:
            if self._closing: return
            self._closing=True
            ids=[job_id for job_id,r in self._records.items() if r["state"] not in TERMINAL]
        for job_id in ids: self.cancel(job_id)
        with self._condition: self._condition.notify_all()
        if wait:
            self._dispatcher.join(timeout=2)
            for thread in list(self._threads.values()): thread.join(timeout=3)


_global_manager: JobManager | None=None
_manager_lock=threading.Lock()


def get_job_manager() -> JobManager:
    global _global_manager
    with _manager_lock:
        if _global_manager is None or _global_manager._closing: _global_manager=JobManager()
        return _global_manager


def shutdown_job_manager() -> None:
    global _global_manager
    with _manager_lock:
        if _global_manager is not None: _global_manager.shutdown(); _global_manager=None
