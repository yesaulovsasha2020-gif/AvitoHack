"""Contest correctness trials, Docker only. No API and no persisted stdin."""
from collections import Counter
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from agent.offline import sample_candidates
from agent.exhaustive import families, next_cases
from agent.rag_replay import retrieved_for, select
from coverage_engine import collect
from evaluation.benchmark import check_group
from evaluation.dataset import Task, examples, load_task
from evaluation.storage import RunStore


def cases_for(task, method, limit):
    if method == 'bootstrap':
        return sample_candidates(task, 'mixed', limit)
    if method == 'historical':
        records, _ = retrieved_for(task.statement)
        result, _ = select(records,examples(task),task.judge['validator'],'adapted',limit)
        return [r['candidate'] for r in result]
    fs = families(examples(task))
    inputs, _, _ = next_cases(fs,0,limit)
    return list(dict.fromkeys(x for _,x in inputs))


def ordinary(limit):
    results = {}
    for pid in (3,6,8,9):
        t=load_task(pid)
        for method in ('bootstrap','finite','historical'):
            with TemporaryDirectory() as tmp:
                store=RunStore(tmp)
                for value in examples(t):
                    check_group(t,value,store,strategy='sample',unsolved_only=True)
                def hits():
                    return {s['id'] for s in t.solutions if store.verified(t,s)}
                initial=hits()
                start=time.monotonic()
                cases=cases_for(t,method,limit)
                checked=0
                first=None
                begin_rows=len(store.records)
                for value in cases:
                    if len(hits())==len(t.solutions):
                        break
                    check_group(t,value,store,strategy=method,unsolved_only=True)
                    checked+=1
                    if first is None and hits()-initial:
                        first=round(time.monotonic()-start,3)
                records=store.records[begin_rows:]
                results.setdefault(str(pid),{})[method]={
                    'sample_verified':sorted(initial),
                    'new_verified_ordinary':sorted(hits()-initial),
                    'planned_inputs':len(cases),'attempted_inputs':checked,
                    'judge_rows':len(records),'status_rows':dict(Counter(r['status'] for r in records)),
                    'seconds':round(time.monotonic()-start,3),'first_extra_seconds':first}
    return results


def coverage():
    # Same decisions across small and large valid values, different amount of work.
    solution = 'n=int(input())\ns=0\nfor i in range(n):\n s+=i\nprint(s)\n'
    t=Task('989','Read n in 1..200000. Output sum 0 through n-1.',
          [{'id':'989-1','language':'python','code':solution}],
          {'validator':lambda v: v.strip().isdigit() and 1<=int(v)<=200000,
           'oracle':lambda v: str(int(v)*(int(v)-1)//2)+'\n','comparison':'tokens',
           'time_limit_s':2,'memory_limit_mb':256},'night-audit-coverage-fixture')
    values=['2\n','200000\n']
    start=time.monotonic()
    report=collect(solution,'python',values)
    coverage_s=round(time.monotonic()-start,4)
    with TemporaryDirectory() as tmp:
        store=RunStore(tmp)
        start=time.monotonic()
        for value in values:
            check_group(t,value,store)
        normal_s=round(time.monotonic()-start,4)
        timings=[r.get('execution',{}).get('cpu_s') for r in store.records]
    signatures=[(r.get('hit_lines'),r.get('hit_branches')) for r in report.get('runs',[])]
    return {'status':report['status'],'coverage_seconds':coverage_s,'ordinary_seconds':normal_s,
            'same_signature':len(signatures)==2 and signatures[0]==signatures[1],
            'ordinary_cpu_s':timings,'valid_input_sizes':[2,200000]}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=('ordinary','coverage'))
    p.add_argument('--limit',type=int,default=8)
    args=p.parse_args()
    print(json.dumps(ordinary(args.limit) if args.mode=='ordinary' else coverage(),indent=2))
