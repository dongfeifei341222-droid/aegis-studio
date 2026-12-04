"""Isolated real-job stability/concurrency run. No remote AI calls or user data."""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import threading
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def probe_document(index):
    # Varied generic operation graphs exercise geometry rather than presets.
    return {"schemaVersion":"2.0","documentId":str(uuid4()),"name":"isolated concurrency probe","parameters":{},
            "features":[{"id":"base","op":"box","params":{"width":60+index,"depth":40,"height":8},"inputs":[]},
                        {"id":"tool","op":"cylinder","params":{"diameter":6+index*.1,"height":10,"position":[0,0,-1]},"inputs":[]},
                        {"id":"hole","op":"cut","params":{},"inputs":["base","tool"]}],"outputId":"hole"}


def run_client(service,index,barrier):
    from scripts.evaluate_generation import request
    barrier.wait(timeout=20)
    start=time.perf_counter()
    rejected=0
    for attempt in range(10):
        code,job=request(service.api,'/api/jobs',{'document':probe_document(index),'export':['mesh'],'timeoutSeconds':90})
        if code==200:
            break
        if code==429 and any(d.get('code')=='JOB_QUEUE_FULL' for d in job.get('diagnostics',[])):
            rejected+=1
            time.sleep(1)
            continue
        return {'status':'rejected','http':code,'diagnostics':job.get('diagnostics',[])}
    else:
        return {'status':'backpressure_exhausted','queueRejections':rejected}
    deadline=time.monotonic()+120
    while job['state'] in {'queued','running'} and time.monotonic()<deadline:
        time.sleep(.4)
        _,job=request(service.api,'/api/jobs/'+job['id'])
    if job['state'] in {'queued','running'}:
        request(service.api,'/api/jobs/'+job['id']+'/cancel',{})
    stats=(job.get('result') or {}).get('stats') or {}
    return {'status':job['state'],'queueRejections':rejected,'elapsedMs':round((time.perf_counter()-start)*1000,3),
            'valid':stats.get('valid'),'solidCount':stats.get('solidCount'),'resources':job.get('resources'),
            'diagnostics':job.get('diagnostics',[])}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hours',type=float,default=24)
    parser.add_argument('--clients',type=int,default=10)
    parser.add_argument('--interval',type=float,default=60)
    parser.add_argument('--output',type=Path,default=ROOT/'reports'/'soak-24h.json')
    args=parser.parse_args()
    if not 0<args.hours<=48 or not 1<=args.clients<=16 or not 0<=args.interval<=600:
        raise ValueError('Invalid soak limits')
    output=args.output.resolve()
    data=output.parent/(output.stem+'-data')
    os.environ['AEGIS_DATA_DIR']=str(data)
    from scripts.desktop_launcher import DesktopServices
    from scripts.evaluate_generation import checkpoint,request,percentile
    import psutil
    process=psutil.Process()
    start=time.monotonic()
    deadline=start+args.hours*3600
    report={'status':'running','pid':os.getpid(),'requestedHours':args.hours,'clients':args.clients,'intervalSeconds':args.interval,
            'remoteModelCalls':0,'dataDirectory':str(data),'batches':[],'restartCount':0,'notes':'Fresh worker per job; watchdog limits; dedicated service/data; bounded queue retries'}
    checkpoint(output,report)
    service=None
    try:
        service=DesktopServices().start()
        while time.monotonic()<deadline:
            batch_start=time.monotonic()
            barrier=threading.Barrier(args.clients)
            with ThreadPoolExecutor(max_workers=args.clients) as pool:
                futures=[pool.submit(run_client,service,i,barrier) for i in range(args.clients)]
                clients=[future.result() for future in futures]
            # Probe cancel with a real submitted job; must never publish files.
            _,cancelled=request(service.api,'/api/jobs',{'document':probe_document(0),'export':['step'],'timeoutSeconds':60})
            if cancelled.get('id'):
                _,cancelled=request(service.api,'/api/jobs/'+cancelled['id']+'/cancel',{})
            time.sleep(.5)
            _,cancel_state=request(service.api,'/api/jobs/'+cancelled['id']) if cancelled.get('id') else (0,cancelled)
            descendants=process.children(recursive=True)
            batch={'index':len(report['batches'])+1,'elapsedSeconds':round(time.monotonic()-start,3),'clients':clients,
                   'serviceRssBytes':process.memory_info().rss,'threadCount':process.num_threads(),
                   'childCountAfterBatch':len(descendants),'cancelState':cancel_state.get('state'),
                   'cancelFiles':(cancel_state.get('result') or {}).get('files',{}),
                   'durationSeconds':round(time.monotonic()-batch_start,3)}
            batch['passed']=all(c['status']=='succeeded' and c.get('valid') and c.get('solidCount')==1 for c in clients) and batch['cancelState']=='cancelled' and not batch['cancelFiles']
            report['batches'].append(batch)
            report['elapsedHours']=round((time.monotonic()-start)/3600,5)
            checkpoint(output,report)
            print(json.dumps({'batch':batch['index'],'passed':batch['passed'],'durationSeconds':batch['durationSeconds'],'rss':batch['serviceRssBytes'],'children':batch['childCountAfterBatch']}),flush=True)
            if batch['index']%20==0:
                service.close()
                service=DesktopServices().start()
                report['restartCount']+=1
            remaining=min(args.interval,max(0,deadline-time.monotonic()))
            time.sleep(remaining)
        report['status']='completed'
    except Exception as error:
        report['status']='failed'
        report['errorType']=type(error).__name__
    finally:
        if service:
            service.close()
        report['elapsedHours']=round((time.monotonic()-start)/3600,5)
        durations=[c['elapsedMs'] for batch in report['batches'] for c in batch['clients'] if 'elapsedMs' in c]
        report['summary']={'batches':len(report['batches']),'passedBatches':sum(batch['passed'] for batch in report['batches']),
                           'p50Ms':percentile(durations,.5),'p95Ms':percentile(durations,.95),
                           'remainingChildCount':len(process.children(recursive=True)),'durationSatisfied':time.monotonic()>=deadline}
        checkpoint(output,report)
    return 0 if report['status']=='completed' and report['summary']['passedBatches']==len(report['batches']) else 1


if __name__=='__main__':
    sys.path.insert(0,str(ROOT))
    raise SystemExit(main())
