"""Run manual or Qwen search on unfamiliar tasks described by a JSON manifest."""
import argparse
import io
import json
from pathlib import Path
import sys
import time
import zipfile

from evaluation.external import load_manifest,check_external,verify_scripts
from evaluation.storage import RunStore,atomic_bytes,SCORING
from .external import ExternalSession,candidate_rows,ACCEPTED_VALIDITY,exportable_candidate
from .loop import run_loop,messages
from .night import run_lock,emit
from .quota import Quota


def selected(tasks,targets):
    solutions={s["id"]:t for t in tasks.values() for s in t.solutions}
    ids=[]
    for target in targets or list(tasks):
        if target in tasks:
            options=[s["id"] for s in tasks[target].solutions]
        elif target in solutions:
            options=[target]
        else:
            raise ValueError("unknown target "+target)
        for sid in options:
            if sid not in ids:
                ids.append(sid)
    return [(solutions[sid],sid) for sid in ids]


def summarize(tasks,store):
    # The current cache supersedes older observations. Keep history in
    # checks.jsonl, but do not report rejected/replaced results as current.
    rows={}
    verified=provisional=unvalidated=disagreement_only=0
    current={}
    for record in store.cache.copy().values():
        current.setdefault((record["solution_id"],record["fingerprint"]),[]).append(record)
    for task in tasks.values():
        for s in task.solutions:
            good=store.verified(task,s)
            candidates=candidate_rows(store,task,s,latest_only=True)
            eligible=[r for r in candidates if r.get("evidence",{}).get("validity") in ACCEPTED_VALIDITY]
            observations=[r for r in current.get((s["id"],task.fingerprint(s)),[])
                          if r["status"]=="candidate"
                          and r.get("evidence",{}).get("validity") not in ("invalid","provisional_invalid")
                          and r.get("evidence",{}).get("output_disagreement")]
            verified+=bool(good)
            provisional+=not good and bool(eligible)
            unvalidated+=not good and not eligible and bool(candidates)
            disagreement_only+=not good and not candidates and bool(observations)
            rows[s["id"]]={"verified":len(good),"candidates":len(candidates),
                          "eligible_candidates":len(eligible),
                          "output_disagreements":len(observations),
                          "best_verdict":(good or eligible or candidates or [{}])[0].get("verdict")}
    return dict(total=len(rows),verified=verified,provisional_only=provisional,
                unvalidated_only=unvalidated,disagreement_only=disagreement_only,
                no_evidence=len(rows)-verified-provisional-unvalidated-disagreement_only,
                solutions=rows)


def export(tasks,store,output,include_candidates=False,*,deadline=None):
    data=io.BytesIO()
    plan=store.root/"benchmark-plan.json"
    closed=plan.is_file() and json.loads(plan.read_text(encoding="utf-8")).get("closed_contest",False)
    entries={}
    failed_rechecks=[]
    skipped=[]
    with zipfile.ZipFile(data,"w",compression=zipfile.ZIP_DEFLATED) as z:
        for task in tasks.values():
            for s in task.solutions:
                rows=store.verified(task,s)
                if include_candidates:
                    rows+=candidate_rows(store,task,s,latest_only=closed)
                for row in rows:
                    limit=task.judge["time_limit_s"]
                    if deadline is not None and deadline-time.monotonic()<26+max(8,limit)+2*limit:
                        skipped.append(s["id"])
                        break
                    try:
                        stdin=store.read_input(task.id,row["input_hash"])
                    except (OSError,ValueError) as exc:
                        store.reject_unreadable_export(task,s,row,type(exc).__name__)
                        failed_rechecks.append({"solution_id":s["id"],"input_hash":row["input_hash"],
                                                "status":"error","reason":type(exc).__name__})
                        continue
                    # Reuse the exact provisional script revision recorded at discovery.
                    rev=row.get("evidence",{}).get("judge_revision")
                    generated={}
                    if rev:
                        from evaluation.dataset import digest
                        if len(rev)!=64 or any(c not in "0123456789abcdef" for c in rev):
                            raise ValueError("bad stored judge revision")
                        raw=(store.root/"judges"/task.id/(rev+".json")).read_bytes()
                        if digest(raw)!=rev:
                            raise ValueError("judge revision corrupted")
                        generated=json.loads(raw)
                    result=check_external(task,s,stdin,generated,closed=closed)
                    result.setdefault("evidence",{})["judge_revision"]=rev
                    if result["evidence"].get("validity")=="provisional_validator":
                        result["evidence"]["sample_check"]=row.get("evidence",{}).get("sample_check")
                    # Persist the latest current-fingerprint recheck. A rejected
                    # historical hit must stop contributing to verified/method stats.
                    store.append(task,s,stdin,result,strategy="export_recheck")
                    ev=result.get("evidence",{})
                    eligible=result["status"]=="verified" or (
                        include_candidates and exportable_candidate(result))
                    if eligible and result.get("verdict") in SCORING:
                        # Keep manifest and status OUTSIDE archive, as required.
                        name=s["id"]+".in"
                        z.writestr(name,stdin.encode("utf-8"))
                        entries[name]=dict(status=result["status"],verdict=result["verdict"],
                                           input_hash=row["input_hash"],evidence=ev)
                        break
                    failed_rechecks.append({"solution_id":s["id"],"input_hash":row["input_hash"],
                                            "status":result.get("status"),"verdict":result.get("verdict"),
                                            "reason":result.get("reason")})
    output=Path(output)
    atomic_bytes(output,data.getvalue())
    metadata={"zip":str(output),"includes_candidates":include_candidates,"entries":entries,
              "verified":sum(r["status"]=="verified" for r in entries.values()),
              "candidates":sum(r["status"]=="candidate" for r in entries.values()),
              "failed_rechecks":failed_rechecks}
    if deadline is not None:metadata["budget_skipped"]=skipped
    atomic_bytes(output.with_suffix(output.suffix+".report.json"),
                 json.dumps(metadata,ensure_ascii=False,indent=2).encode("utf-8"))
    return metadata


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest",required=True)
    p.add_argument("--run",required=True)
    p.add_argument("--trust-manifest-judge",action="store_true",
                   help="ONLY if supplied validator/oracle/checker were independently verified")
    p.add_argument("--max-tests",type=int,default=96)
    p.add_argument("--max-calls",type=int,default=32)
    p.add_argument("--max-time",type=int,default=240)
    p.add_argument("--no-share",action="store_true")
    sub=p.add_subparsers(dest="cmd",required=True)
    a=sub.add_parser("context");a.add_argument("solution")
    a=sub.add_parser("call");a.add_argument("solution");a.add_argument("tool");a.add_argument("--json")
    a=sub.add_parser("qwen");a.add_argument("targets",nargs="*")
    a.add_argument("--max-rounds",type=int,default=12)
    a.add_argument("--max-tokens",type=int,default=1800)
    a.add_argument("--output-budget",type=int,default=200000)
    a.add_argument("--wall-seconds",type=int,default=1800)
    a.add_argument("--no-rag",action="store_true");a.add_argument("--no-coverage",action="store_true")
    sub.add_parser("summary")
    a=sub.add_parser("export");a.add_argument("--output",required=True)
    a.add_argument("--include-candidates",action="store_true")
    args=p.parse_args(argv)
    tasks=load_manifest(args.manifest,trust_judge=args.trust_manifest_judge)
    if args.cmd=="qwen" and (not 1<=args.max_rounds<=100 or not 1<=args.max_tokens<=4096 or args.wall_seconds<1):
        p.error("invalid Qwen limits")
    def session(task,sid,mode):
        return ExternalSession(args.run,sid,task=task,mode=mode,max_tests=args.max_tests,
                               max_calls=args.max_calls,max_time=args.max_time,share=not args.no_share)
    with run_lock(args.run):
        if args.cmd in ("context","call"):
            task,sid=selected(tasks,[args.solution])[0]
            if sid!=args.solution:
                p.error("specify solution ID")
            s=session(task,sid,"manual")
            if args.cmd=="context":
                msg=messages(s)
                emit(dict(system_prompt=msg[0]["content"],**s.context()))
            else:
                raw=args.json if args.json is not None else sys.stdin.read(4100000)
                emit(s.call(args.tool,json.loads(raw)))
        elif args.cmd=="summary":
            emit(summarize(tasks,RunStore(args.run)))
        elif args.cmd=="export":
            emit(export(tasks,RunStore(args.run),args.output,args.include_candidates))
        else:
            quota=Quota(output_limit=args.output_budget)
            deadline=time.monotonic()+args.wall_seconds
            for task,sid in selected(tasks,args.targets):
                if time.monotonic()>=deadline:
                    break
                result=run_loop(session(task,sid,"qwen"),quota=quota,max_rounds=args.max_rounds,
                                max_tokens=args.max_tokens,deadline=deadline,
                                allow_rag=not args.no_rag,allow_coverage=not args.no_coverage)
                emit(result)
                if result["status"] in ("quota_exceeded","api_error","deadline"):
                    break
            emit(summarize(tasks,RunStore(args.run)))


if __name__=="__main__":
    main()
