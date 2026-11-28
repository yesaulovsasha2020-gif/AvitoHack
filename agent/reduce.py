"""Bounded countertest reduction. Never weakens a verified verdict.

Only trusted local validators/checkers are used. No Qwen, no hidden tests,
no changes to the source corpus. CPU TLE is intentionally not minimized:
making a timing failure smaller can make it unreliable on another machine.
"""
import argparse
import json
import re
import time
from pathlib import Path

from evaluation.dataset import load_task, digest
from evaluation.storage import RunStore, atomic_bytes
from evaluation.benchmark import check_group, export
from .night import run_lock

INT=re.compile(r"[+-]?[0-9]+")
WORD=re.compile(r"[a-z]+")


def cost(text):
    return len(text.encode("utf-8")), text


def proposals(text):
    """Generic syntax-preserving reductions, subject to the trusted validator."""
    lines=text.splitlines()
    if not lines:
        return
    canonical="\n".join(" ".join(line.split()) for line in lines)+"\n"
    if canonical!=text:
        yield canonical
    # Delete whole counted records or parallel array entries, updating count.
    rows=[line.split() for line in lines]
    head=rows[0]
    for h,field in enumerate(head[:2]):
        if not INT.fullmatch(field) or len(field)>6:
            continue
        n=int(field)
        if not 2<=n<=10000:
            continue
        for trailing in range(min(3,len(rows)-1)):
            body=rows[1:len(rows)-trailing if trailing else None]
            tail=rows[len(rows)-trailing:] if trailing else []
            records=len(body)==n
            vectors=bool(body) and all(len(r)==n for r in body)
            if not (records or vectors):
                continue
            # Half, then quarters, then individual elements.
            widths=list(dict.fromkeys([n//2,max(1,n//4),1]))
            for width in widths:
                starts=list(dict.fromkeys([0,n-width,n//2-width//2]))
                if n<=12:
                    starts.extend(range(n-width+1))
                for start in dict.fromkeys(starts):
                    new_head=head.copy()
                    new_head[h]=str(n-width)
                    options=[]
                    if records:
                        options.append(body[:start]+body[start+width:])
                    if vectors:
                        options.append([r[:start]+r[start+width:] for r in body])
                    for new_body in options:
                        yield "\n".join(" ".join(r) for r in [new_head]+new_body+tail)+"\n"
    # Shrink tokens without destroying line/field layout. Avoid int conversion
    # for long decimal strings (including inputs longer than Python's limit).
    tokens=list(re.finditer(r"\S+",text))
    for m in tokens[:2000]:
        v=m.group()
        if INT.fullmatch(v):
            opts=["0","1","2","-1"]
            if len(v)<=12:
                n=int(v)
                opts.extend([str(n//2),str(n-1 if n>0 else n+1)])
            else:
                sign="-" if v.startswith("-") else ""
                digits=v.lstrip("+-")
                opts.extend([sign+digits[:len(digits)//2],
                             sign+digits[1:], sign+"9"*(len(digits)-1)])
        elif WORD.fullmatch(v):
            opts=["a","b",v[:1],v[:len(v)//2],v[:-1],v[1:]]
        else:
            continue
        for value in dict.fromkeys(opts):
            if value and value!=v:
                yield text[:m.start()]+value+text[m.end():]


def minimize(text, accepts, validate, *, max_checks=24, max_proposals=3000, deadline=None):
    """Return a strictly smaller accepted input or original; bound all work."""
    best=text
    seen={text}
    checks=attempts=0
    while checks<max_checks and attempts<max_proposals:
        improved=False
        for candidate in proposals(best):
            if deadline is not None and time.monotonic()>=deadline:
                return best,checks,attempts
            attempts+=1
            if attempts>max_proposals:
                break
            # Strict byte reduction avoids spending budget on cosmetic changes.
            if candidate in seen or len(candidate.encode("utf-8"))>=len(best.encode("utf-8")):
                continue
            seen.add(candidate)
            if not validate(candidate):
                continue
            checks+=1
            if accepts(candidate):
                best=candidate
                improved=True
                break
            if checks>=max_checks:
                break
        if not improved:
            break
    return best,checks,attempts


def reduce_run(source,output,tasks,*,max_checks=12,max_bytes=20000,wall_seconds=120):
    source,output=Path(source).resolve(),Path(output).resolve()
    if source==output or source in output.parents or output in source.parents:
        raise ValueError("source and output must be separate run directories")
    if not (source/"checks.jsonl").is_file():
        raise ValueError("source journal missing")
    if not 1<=max_checks<=128 or not 1<=max_bytes<=100000 or wall_seconds<=0:
        raise ValueError("invalid reduction budget")
    deadline=time.monotonic()+wall_seconds
    with run_lock(source),run_lock(output):
        if (output/"checks.jsonl").exists():
            raise ValueError("use a fresh reduction directory")
        original=RunStore(source)
        store=RunStore(output)
        rows=[]
        for task in tasks:
            for sol in task.solutions:
                sid=sol["id"]
                choices=original.verified(task,sol)
                if not choices:
                    continue
                # Copy historical verified rows, preserving all fallback tests.
                copied=[]
                for row in choices:
                    try:
                        text=original.read_input(task.id,row["input_hash"])
                    except (OSError,ValueError):
                        continue
                    store.append(task,sol,text,row,strategy="reduction:source")
                    copied.append(row)
                if not copied:
                    continue
                row=copied[0]
                text=original.read_input(task.id,row["input_hash"])
                verdict=row["verdict"]
                best=text
                checks=attempts=0
                reason="reduced"
                if verdict=="TLE":
                    reason="timing_preserved"
                elif len(text.encode("utf-8"))>max_bytes:
                    reason="size_limit"
                elif time.monotonic()>=deadline:
                    reason="deadline"
                else:
                    def accept(candidate):
                        result=check_group(task,candidate,store,solution_id=sid,
                                           strategy="reduction:check")[sid]
                        return result["status"]=="verified" and result.get("verdict")==verdict
                    best,checks,attempts=minimize(text,accept,task.judge["validator"],
                                              max_checks=max_checks,deadline=deadline)
                    if best==text:
                        reason="unchanged"
                rows.append(dict(solution_id=sid,verdict=verdict,before_bytes=len(text.encode()),
                                 after_bytes=len(best.encode()),checks=checks,proposals=attempts,
                                 original_hash=digest(text),selected_hash=digest(best),reason=reason))
        report=dict(solutions=len(rows),reduced=sum(r["after_bytes"]<r["before_bytes"] for r in rows),
                    before_bytes=sum(r["before_bytes"] for r in rows),
                    after_bytes=sum(r["after_bytes"] for r in rows),checks=sum(r["checks"] for r in rows),
                    details=rows)
        atomic_bytes(output/"reduction-report.json",json.dumps(report,indent=2).encode())
        return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source-run",required=True)
    p.add_argument("--output-run",required=True)
    p.add_argument("--max-checks",type=int,default=12)
    p.add_argument("--max-bytes",type=int,default=20000)
    p.add_argument("--wall-seconds",type=int,default=120)
    p.add_argument("--export",action="store_true")
    args=p.parse_args()
    tasks=[load_task(i) for i in range(1,11)]
    report=reduce_run(args.source_run,args.output_run,tasks,max_checks=args.max_checks,
                      max_bytes=args.max_bytes,wall_seconds=args.wall_seconds)
    print(json.dumps({k:v for k,v in report.items() if k!="details"}),flush=True)
    if args.export:
        output=Path(args.output_run)
        with run_lock(output):
            result=export(tasks,RunStore(output),output/"submission.zip")
        atomic_bytes(output/"submission.report.json",json.dumps(result,indent=2).encode())
        print(json.dumps({k:v for k,v in result.items() if k not in ("entries","details")}),flush=True)


if __name__=="__main__":
    main()
