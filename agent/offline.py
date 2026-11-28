"""Offline mutation benchmark. Uses official examples only, no LLM or prior corpus."""
import argparse
import json
from pathlib import Path
import time

from evaluation.dataset import load_task, examples
from evaluation.storage import RunStore, atomic_bytes
from evaluation.benchmark import check_group, summary
from .night import run_lock
from .neighbors import neighbors
from .structured import mixed_neighbors


def sample_candidates(task, method="mixed", limit=24):
    """Deterministic seed proposals shared by offline bench and optional bootstrap."""
    mutate=neighbors if method=="numeric" else mixed_neighbors
    seeds=examples(task)
    seen=set(seeds)
    generated=[]
    for i,seed in enumerate(seeds):
        allowance=(limit-len(generated))//(len(seeds)-i)
        if allowance<1:
            continue
        def accept(x):
            return x not in seen and task.judge["validator"](x)
        candidates=mutate(seed,accept,allowance)
        generated.extend(candidates)
        seen.update(candidates)
    return generated


def run(root,ids,method,limit):
    root=Path(root)
    with run_lock(root):
        if (root/"checks.jsonl").exists():
            raise ValueError("use a fresh directory for an independent experiment")
        store=RunStore(root)
        start=time.monotonic()
        tasks=[]
        for pid in ids:
            task=load_task(pid)
            tasks.append(task)
            generated=sample_candidates(task,method,limit)
            for x in generated:
                check_group(task,x,store,strategy="offline:"+method,unsolved_only=True)
                if all(store.verified(task,s) for s in task.solutions):
                    break
            result=summary([task],store)
            print(json.dumps({"task":pid,"method":method,"generated":len(generated),
                              "solved":result["solved"],"total":result["total"]},ensure_ascii=False),flush=True)
        result=summary(tasks,store)
        result.update(method=method,elapsed_s=round(time.monotonic()-start,2),
                      proposed_limit_per_task=limit,executed_checks=len(store.records))
        atomic_bytes(root/"offline-report.json",json.dumps(result,indent=2).encode())
        return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run",required=True)
    p.add_argument("--method",choices=("numeric","mixed"),required=True)
    p.add_argument("--limit",type=int,default=24)
    p.add_argument("tasks",nargs="*",default=[str(i) for i in range(1,11)])
    a=p.parse_args()
    if not 1<=a.limit<=64:
        p.error("limit must be 1..64")
    result=run(a.run,a.tasks,a.method,a.limit)
    print(json.dumps({k:v for k,v in result.items() if k!="tasks"}),flush=True)


if __name__=="__main__":
    main()
