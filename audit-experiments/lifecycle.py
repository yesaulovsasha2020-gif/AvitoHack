"""Failure injection and historical quota calibration. No network."""
import json
import math
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from agent.bench import execute, read_state, session_for
from agent.loop import run_loop
from agent.parallel import ParallelTask
from agent.quota import Quota
from test_stage_one import config, reply, task


class Backpressure(RuntimeError):
    status_code=429
    response=SimpleNamespace(headers={'retry-after':'120'})


def triage_cooldown():
    """Simulate immediate resume with the exact same plan after provider 429."""
    t=task(2)
    cfg=config(t)
    with TemporaryDirectory() as tmp:
        root=Path(tmp)
        q=Quota(root/'test-only-ledger.json')
        calls=[]
        run=root/'run'
        def provider(messages, **kwargs):
            payload=json.loads(messages[1]['content'])
            phase=payload.get('phase','targeted')
            calls.append(phase)
            if phase=='shared_triage':
                raise Backpressure('fixture')
            return reply({'finish': True})
        def identity(code, language, stdin, **kwargs):
            return {'status':'OK','stdout':stdin,'cpu_s':.001,'stderr':''}
        with patch('sandbox.checker.run',side_effect=identity):
            first=execute(run,{t.id:t},cfg,q,chat=provider,notify=lambda _:None)
            second=execute(run,{t.id:t},cfg,q,chat=provider,notify=lambda _:None)
        return {'statuses':[first['stop_reason'],second['stop_reason']],
                'phases':calls,'uncertain':q.summary()['uncertain'],
                'triage_on_resume':read_state(run,t.id).get('triage')}


def lost_usage_after_response():
    """A controller bookkeeping failure after HTTP success must not hide usage."""
    t=task(1)
    cfg=config(t,parallel_search=True,parallel_llms=1)
    with TemporaryDirectory() as tmp:
        root=Path(tmp)
        q=Quota(root/'q.json')
        ctx=ParallelTask(root/'run',t,cfg,q,lambda _:None)
        ctx.deadline=time.monotonic()+60
        s=session_for(ctx.root,t,t.solutions[0]['id'],cfg,'qwen',ctx.deadline,store=ctx.store)
        s.benchmark_context={}
        def responded(*args,**kwargs):
            return reply({'finish': True})
        with patch.object(ctx,'observe',side_effect=OSError('fixture: state read failed')),patch.object(ctx,'safe_step',return_value=False):
            result=run_loop(s,quota=q,chat=ctx.wrap(responded,s),max_rounds=1,
                deadline=ctx.deadline,allow_rag=False,allow_coverage=False)
        result_row=q.summary()
        return {'loop_status':result['status'],'known_mock_usage':[20,10],
                'charged':[result_row['input'],result_row['output']],
                'uncertain':result_row['uncertain'],'consumed_rounds':s.state['rounds']}


def reservation_sample():
    """Match existing logs by reservation ID. No request content included in result."""
    source=Path('reports/workflow-verified-2026-11-28/raw-logs.zip')
    req={};actual={}
    with ZipFile(source) as archive:
        for member in archive.namelist():
            key=member.split('/')[-1]
            if key not in ('requests.jsonl','rounds.jsonl'):
                continue
            for raw in archive.read(member).splitlines():
                row=json.loads(raw)
                rid=row.get('reservation_id')
                if not rid:
                    continue
                if key=='requests.jsonl' and isinstance(row.get('messages'),list):
                    req[rid]=len(json.dumps(row['messages'],ensure_ascii=False).encode())
                elif isinstance(row.get('usage'),dict) and type(row['usage'].get('input')) is int:
                    actual[rid]=row['usage']['input']
    matched=[(n,actual[rid]) for rid,n in req.items() if actual.get(rid,0)>0]
    ratios=[(n+512)/count for n,count in matched]
    return {'matched':len(matched),'raw_sizes_and_usage':sorted(matched),
        'median_global_reservation_to_actual_input':round(median(ratios),3) if ratios else None,
        'max_ratio':round(max(ratios),3) if ratios else None}


if __name__=='__main__':
    print(json.dumps({'429_resume':triage_cooldown(),
        'post_http_failure':lost_usage_after_response(),'historical_reservation':reservation_sample()},indent=2))
