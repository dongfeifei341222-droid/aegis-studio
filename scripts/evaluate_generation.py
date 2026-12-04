"""Reproducible real HTTP image/text→plan→job→export semantic evaluation.

Cases are input prompts and independent geometric expectations, never output
presets. Each case is checkpointed. No credentials/base64/images are reported.
"""
from __future__ import annotations
import argparse
import base64
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request,urlopen

ROOT = Path(__file__).resolve().parents[1]


def local_url(url):
    parts = urlsplit(url)
    if parts.scheme != 'http' or parts.hostname not in {'127.0.0.1','localhost'} or parts.username or parts.password or parts.path not in {'','/'}:
        raise ValueError('Evaluation requires a local HTTP CAD service')
    return url.rstrip('/')


def request(api,path,payload=None):
    data = json.dumps(payload,ensure_ascii=False,allow_nan=False).encode('utf-8') if payload is not None else None
    req = Request(api+path,data=data,headers={'Content-Type':'application/json'})
    try:
        with urlopen(req,timeout=180) as response:
            return response.status,json.loads(response.read(32*1024*1024))
    except HTTPError as error:
        return error.code,json.loads(error.read(1024*1024))


def checkpoint(path,report):
    path.parent.mkdir(parents=True,exist_ok=True)
    pending=path.with_suffix(path.suffix+'.partial')
    pending.write_text(json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2)+'\n',encoding='utf-8')
    pending.replace(path)


def percentile(values,p):
    if not values:
        return None
    values=sorted(values)
    return values[max(0,math.ceil(len(values)*p)-1)]


def measure_step(path,expected):
    import cadquery as cq
    shape=cq.importers.importStep(str(path)).val()
    bounds=shape.BoundingBox()
    checks=[]
    def check(name,passed,actual):
        checks.append({'name':name,'passed':bool(passed),'actual':actual})
    check('valid single solid',shape.isValid() and len(shape.Solids())==1,len(shape.Solids()))
    tolerance=expected.get('toleranceMm',.05)
    for axis,target in expected.get('bboxMm',{}).items():
        value=getattr(bounds,axis+'len')
        check('bbox '+axis,abs(value-target)<=tolerance,value)
    target=expected.get('volumeMm3')
    if target is not None:
        check('volume',abs(shape.Volume()-target)<=expected.get('volumeToleranceMm3',1),shape.Volume())
    for i,probe in enumerate(expected.get('materialProbes',[])):
        point=probe['point']
        inside=shape.isInside(cq.Vector(*point),1e-6)
        check(f'material probe {i} at {point}',inside==probe['inside'],inside)
    return {'passed':all(item['passed'] for item in checks),'checks':checks,'readbackKernel':'CadQuery/OCCT (same family, not independent CAD)'}


def tokens(calls):
    return {'inputTokens':sum(c.get('inputTokens',0) for c in calls),
            'outputTokens':sum(c.get('outputTokens',0) for c in calls),
            'cachedInputTokens':sum(c.get('cachedInputTokens',0) for c in calls),
            'complete':bool(calls) and all('inputTokens' in c and 'outputTokens' in c for c in calls)}


def evaluate_case(api,case,root,artifacts,provider,repair):
    started=time.perf_counter()
    case_id=case['id']
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',case_id):
        raise ValueError('Case ID must be a short filename-safe identifier')
    record={'id':case_id,'status':'error','source':case.get('source',{}),'engineerApproved':case.get('engineerApproved',False),
            'inputSha256':hashlib.sha256(case['prompt'].encode()).hexdigest(),'calls':[],'attempts':[]}
    payload={'prompt':case['prompt'],'provider':provider,'hints':case.get('hints',{})}
    if case.get('image'):
        path=(root/case['image']).resolve()
        raw=path.read_bytes()
        if len(raw)>8*1024*1024:
            raise ValueError('Case image exceeds 8 MiB')
        mime={'.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.webp':'image/webp'}.get(path.suffix.lower())
        if not mime:
            raise ValueError('Unsupported case image format')
        payload['image']='data:'+mime+';base64,'+base64.b64encode(raw).decode()
        record['imageSha256']=hashlib.sha256(raw).hexdigest()
    try:
        plan_started=time.perf_counter()
        code,plan=request(api,'/api/generate/plan',payload)
        record['planningMs']=round((time.perf_counter()-plan_started)*1000,3)
        record['calls'].extend((plan.get('requestMetrics') or {}).get('calls',[]))
        if code!=200 or not plan.get('document') or plan.get('needsClarification'):
            record['diagnostics']=plan.get('diagnostics',[])
            record['status']='clarification' if plan.get('needsClarification') else 'planning_failed'
            record['clarifications']=plan.get('clarifications',[])
            return record
        for attempt in range(2 if repair else 1):
            document=plan['document']
            artifacts.mkdir(parents=True,exist_ok=True)
            checkpoint(artifacts/(case_id+f'-attempt-{attempt+1}.aegis.json'),document)
            submitted=time.perf_counter()
            code,job=request(api,'/api/jobs',{'document':document,'export':['step','stl'],'timeoutSeconds':120})
            if code!=200:
                record['diagnostics']=job.get('diagnostics',[])
                record['status']='job_rejected'
                return record
            deadline=time.monotonic()+150
            while job['state'] in {'queued','running'} and time.monotonic()<deadline:
                time.sleep(.25)
                _,job=request(api,'/api/jobs/'+job['id'])
            if job['state'] in {'queued','running'}:
                request(api,'/api/jobs/'+job['id']+'/cancel',{})
                record['status']='evaluation_timeout'
                return record
            result=job.get('result') or {}
            queue_ms=None
            if job.get('startedAt'):
                queue_ms=round((datetime.fromisoformat(job['startedAt'])-datetime.fromisoformat(job['createdAt'])).total_seconds()*1000,3)
            attempt_record={'state':job['state'],'jobMs':round((time.perf_counter()-submitted)*1000,3),'queueMs':queue_ms,
                            'resources':job.get('resources'),'stats':result.get('stats'),'diagnostics':job.get('diagnostics',[])}
            build_ms=(result.get('stats') or {}).get('buildMs')
            if build_ms is not None:
                attempt_record['startupAndSupervisorMs']=max(0,job['resources']['wallSeconds']*1000-build_ms)
            record['attempts'].append(attempt_record)
            if job['state']=='succeeded':
                download_started=time.perf_counter()
                record['exports']={}
                for fmt,url in result['files'].items():
                    if not re.fullmatch(r'/api/export/[0-9a-f]{12}\?format=(step|stl)',url):
                        raise ValueError('Unsafe export URL')
                    with urlopen(api+url,timeout=30) as response:
                        data=response.read(64*1024*1024)
                    target=artifacts/(case_id+'.'+fmt)
                    target.write_bytes(data)
                    record['exports'][fmt]={'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}
                record['downloadMs']=round((time.perf_counter()-download_started)*1000,3)
                if 'step' not in record['exports']:
                    raise ValueError('Successful job is missing STEP')
                record['geometry']=measure_step(artifacts/(case_id+'.step'),case['expected'])
                record['status']='passed' if record['geometry']['passed'] else 'semantic_failed'
                return record
            if attempt==0 and repair and provider in {'deepseek','openai'}:
                code,plan=request(api,'/api/generate/repair',{**payload,'document':document,'diagnostics':job.get('diagnostics',[])})
                record['calls'].extend((plan.get('requestMetrics') or {}).get('calls',[]))
                if code==200 and plan.get('document') and not plan.get('needsClarification'):
                    continue
            record['status']='kernel_failed'
            return record
    except Exception as error:
        # A bounded local exception summary, never raw HTTP response or prompt.
        record['errorType']=type(error).__name__
        record['status']='evaluation_error'
    finally:
        record['totalMs']=round((time.perf_counter()-started)*1000,3)
        record['tokenUsage']=tokens(record['calls'])
    return record


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest',type=Path)
    parser.add_argument('--api',default='http://127.0.0.1:8000')
    parser.add_argument('--provider',choices=['deepseek','openai','local'],default='deepseek')
    parser.add_argument('--output',type=Path,default=ROOT/'reports'/'generation-evaluation.json')
    parser.add_argument('--limit',type=int,default=30)
    parser.add_argument('--repair',action='store_true',help='At most one kernel feedback repair per case')
    args=parser.parse_args()
    api=local_url(args.api)
    manifest=args.manifest.resolve()
    cases=json.loads(manifest.read_text(encoding='utf-8'))['cases']
    if not 1<=args.limit<=100 or not isinstance(cases,list):
        raise ValueError('Invalid case limit or manifest')
    if len({case['id'] for case in cases})!=len(cases):
        raise ValueError('Case IDs must be unique')
    output=args.output.resolve()
    report={'provider':args.provider,'pricing':{'status':'unpriced','reason':'No dated verified rate table configured'},
            'manifestSha256':hashlib.sha256(manifest.read_bytes()).hexdigest(),'repairLimit':1 if args.repair else 0,
            'status':'running','cases':[]}
    checkpoint(output,report)
    for case in cases[:args.limit]:
        result=evaluate_case(api,case,manifest.parent,output.parent/(output.stem+'-artifacts'),args.provider,args.repair)
        report['cases'].append(result)
        checkpoint(output,report)
        print(json.dumps({'id':result['id'],'status':result['status'],'totalMs':result.get('totalMs'),'tokenUsage':result.get('tokenUsage')},ensure_ascii=False),flush=True)
    report['status']='completed'
    durations=[case['totalMs'] for case in report['cases']]
    report['summary']={'count':len(report['cases']),'passed':sum(case['status']=='passed' for case in report['cases']),
                       'engineerApprovedRealCases':sum(case['engineerApproved'] and case['source'].get('kind') in {'real-photo','real-drawing','real-contour'} for case in report['cases']),
                       'p50Ms':percentile(durations,.5),'p95Ms':percentile(durations,.95),
                       'tokens':tokens([call for case in report['cases'] for call in case['calls']])}
    checkpoint(output,report)
    return 0 if report['summary']['passed']==len(report['cases']) else 1


if __name__=='__main__':
    sys.path.insert(0,str(ROOT))
    raise SystemExit(main())
