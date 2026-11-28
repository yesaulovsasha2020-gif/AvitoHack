"""Local benchmark CLI: real sandbox, persistent inputs, exact submission ZIP."""
import argparse
from collections import Counter
import json
from pathlib import Path
import zipfile
import io
import sys
import time

from sandbox import check_all
from .dataset import load_task, examples
from .storage import RunStore, atomic_bytes, SCORING
from .validation_feedback import explicit_reason


def check_group(task,stdin,store,*,solution_id=None,strategy="manual",fresh=False,
                unsolved_only=False,workers=1):
    chosen = [s for s in task.solutions if solution_id is None or s["id"]==solution_id]
    if not chosen:
        raise ValueError("unknown solution")
    result = {}
    pending = []
    for s in chosen:
        old = None if fresh else store.lookup(task,s,stdin)
        if old is not None and old["status"] not in ("error","candidate"):
            result[s["id"]] = dict(old,cached=True)
        elif unsolved_only and store.verified(task,s):
            result[s["id"]] = {"status":"already_solved"}
        else:
            pending.append(s)
    if pending:
        # Capture an optional explanation during the same validation call.
        # The sandbox judge still receives the original boolean decision.
        judge = task.judge
        reason = None
        validator = judge.get("validator")
        if callable(validator):
            def explained(text):
                nonlocal reason
                value = validator(text)
                reason = explicit_reason(value)
                return bool(value)
            judge = dict(judge,validator=explained)
        checked = check_all(judge,stdin,pending,workers=workers)
        for s in pending:
            row = checked[s["id"]]
            if row["status"]=="invalid" and reason:
                row = dict(row,validator_reason=reason)
            result[s["id"]] = store.append(task,s,stdin,row,strategy=strategy)
    return {s["id"]:result[s["id"]] for s in chosen}


def summary(tasks,store):
    rows = {}
    solved = 0
    count = 0
    for task in tasks:
        row = {}
        for s in task.solutions:
            tests = store.verified(task,s)
            row[s["id"]] = {"verified":len(tests),"verdict":tests[0]["verdict"] if tests else None}
            solved += bool(tests)
            count += len(tests)
        rows[task.id] = row
    hashes = {(r["problem_id"],r["input_hash"]) for task in tasks for s in task.solutions
              for r in store.verified(task,s)}
    return {"solved":solved,"total":sum(len(t.solutions) for t in tasks),
            "countertest_solution_pairs":count,"unique_countertests":len(hashes),"tasks":rows}


def export(tasks,store,output,*,deadline=None):
    """Always recheck chosen tests with current judge before writing flat ZIP."""
    entries = {}
    rejected = []
    details = {}
    skipped=[]
    for task in tasks:
        for s in task.solutions:
            for record in store.verified(task,s):
                if deadline is not None and deadline-time.monotonic()<max(8,task.judge["time_limit_s"])+2*task.judge["time_limit_s"]+2:
                    skipped.append(s["id"])
                    break
                try:
                    stdin = store.read_input(task.id,record["input_hash"])
                except (OSError,ValueError) as exc:
                    store.reject_unreadable_export(task,s,record,type(exc).__name__)
                    rejected.append(s["id"])
                    details.setdefault(s["id"],{"rejected":[]})["rejected"].append(
                        {"input_hash":record["input_hash"],"reason":type(exc).__name__})
                    continue
                row = check_group(task,stdin,store,solution_id=s["id"],fresh=True,
                                  strategy="export_recheck")[s["id"]]
                if row["status"]=="verified" and row.get("verdict") in SCORING:
                    entries[s["id"]+".in"] = stdin.encode("utf-8")
                    details.setdefault(s["id"],{"rejected":[]})["selected"]={
                        "input_hash":row["input_hash"],"verdict":row["verdict"],
                        "input_bytes":row["input_bytes"]}
                    break
                rejected.append(s["id"])
                details.setdefault(s["id"],{"rejected":[]})["rejected"].append(
                    {"input_hash":record["input_hash"],"status":row["status"],
                     "verdict":row.get("verdict"),"reason":row.get("reason")})
    data = io.BytesIO()
    with zipfile.ZipFile(data,"w",compression=zipfile.ZIP_DEFLATED) as zipf:
        for name,stdin in sorted(entries.items()):
            info=zipfile.ZipInfo(name,date_time=(1980,1,1,0,0,0))
            info.compress_type=zipfile.ZIP_DEFLATED
            zipf.writestr(info,stdin)
    atomic_bytes(output,data.getvalue())
    result={"zip":str(output),"entries":sorted(entries),"count":len(entries),
            "failed_rechecks":rejected,"details":details}
    if deadline is not None:result["budget_skipped"]=skipped
    return result


def show_result(rows):
    for sid,row in rows.items():
        print(json.dumps({"solution_id":sid,"status":row["status"],
                          "verdict":row.get("verdict"),"input_hash":row.get("input_hash"),
                          "cpu_s":row.get("execution",{}).get("cpu_s"),
                          "cached":row.get("cached",False)},ensure_ascii=False),flush=True)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run",default="results/night",help="separate run directory")
    sub=parser.add_subparsers(dest="command",required=True)
    p=sub.add_parser("check",help="check one input")
    p.add_argument("problem"); p.add_argument("--solution"); p.add_argument("--input",default="-")
    p.add_argument("--fresh",action="store_true"); p.add_argument("--strategy",default="manual")
    p.add_argument("--workers",type=int,default=1)
    p=sub.add_parser("examples",help="benchmark all statement examples")
    p.add_argument("problems",nargs="*",default=[str(i) for i in range(1,11)])
    p.add_argument("--workers",type=int,default=1)
    sub.add_parser("summary")
    p=sub.add_parser("export"); p.add_argument("--output",default="results/night/submission.zip")
    args=parser.parse_args(argv)
    store=RunStore(args.run)
    if args.command=="check":
        raw=sys.stdin.buffer.read() if args.input=="-" else Path(args.input).read_bytes()
        stdin=raw.decode("utf-8")
        task=load_task(args.problem)
        show_result(check_group(task,stdin,store,solution_id=args.solution,strategy=args.strategy,
                                fresh=args.fresh,workers=args.workers))
    elif args.command=="examples":
        for pid in args.problems:
            task=load_task(pid)
            for i,stdin in enumerate(examples(task),1):
                print(f"problem {pid}, example {i}",flush=True)
                show_result(check_group(task,stdin,store,strategy="statement_example",workers=args.workers))
    elif args.command=="summary":
        print(json.dumps(summary([load_task(i) for i in range(1,11)],store),ensure_ascii=False,indent=2))
    elif args.command=="export":
        print(json.dumps(export([load_task(i) for i in range(1,11)],store,Path(args.output)),
                         ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
