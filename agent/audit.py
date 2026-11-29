"""Independent offline audit of external candidate corpora.

A separately reviewed judge manifest is required. The source run is read-only;
audit output is a separate corpus with its own trust and fingerprint.
"""
import argparse
import json
from pathlib import Path

from evaluation.external import load_manifest, check_external, prepare_evidence
from evaluation.storage import RunStore, atomic_bytes, SCORING
from .external import candidate_rows, review_rows
from .contest import export, summarize
from .night import run_lock


def assert_compatible(source, trusted):
    if set(source)!=set(trusted):
        raise ValueError("audit manifest must have identical task IDs")
    for pid, original in source.items():
        other=trusted[pid]
        if original.statement!=other.statement:
            raise ValueError(f"{pid}: statement differs")
        for key in ("time_limit_s","memory_limit_mb"):
            if original.judge[key]!=other.judge[key]:
                raise ValueError(f"{pid}: {key} differs")
        if original.samples!=other.samples:
            raise ValueError(f"{pid}: official samples differ")
        a={s["id"]:(s["language"],s["code"]) for s in original.solutions}
        b={s["id"]:(s["language"],s["code"]) for s in other.solutions}
        if a!=b:
            raise ValueError(f"{pid}: solution IDs or source code differ")
        if not other.trusted or "validator" not in other.supplied:
            raise ValueError(f"{pid}: independently reviewed validator required")
        if "checker" not in other.supplied and (
            other.judge["comparison"]!="tokens" or "oracle" not in other.supplied):
            raise ValueError(f"{pid}: independently reviewed oracle/checker required")


def audit(source_tasks, trusted_tasks, source_dir, output_dir, limit=0):
    """Recheck unique saved inputs with trusted scripts, never use generated scripts."""
    assert_compatible(source_tasks,trusted_tasks)
    source_dir=Path(source_dir).resolve()
    output_dir=Path(output_dir).resolve()
    if source_dir==output_dir or source_dir in output_dir.parents:
        raise ValueError("audit output must be separate from the source corpus")
    if not (source_dir/"checks.jsonl").is_file():
        raise ValueError("source checks.jsonl not found")
    if not 0<=limit<=10000:
        raise ValueError("invalid candidate limit")
    with run_lock(source_dir),run_lock(output_dir):
        if (output_dir/"checks.jsonl").exists():
            raise ValueError("use a fresh directory for an independent audit")
        source_store=RunStore(source_dir)
        plan=source_dir/"benchmark-plan.json"
        closed=plan.is_file() and json.loads(plan.read_text(encoding="utf-8")).get("closed_contest",False)
        out=RunStore(output_dir)
        report={"source_run":str(source_dir),"solutions":{},
                "tested":0,"confirmed":0,"disproved":0,"inconclusive":0}
        for pid, original in source_tasks.items():
            task=trusted_tasks[pid]
            evidence_cache={}
            for s in original.solutions:
                sid=s["id"]
                reviewed=next(x for x in task.solutions if x["id"]==sid)
                rows=source_store.verified(original,s)+candidate_rows(source_store,original,s)
                if closed:
                    rows+=review_rows(source_store,original,s,limit=limit or 8)
                seen=set()
                results=[]
                for row in rows:
                    key=row["input_hash"]
                    if key in seen:
                        continue
                    if limit and len(seen)>=limit:
                        break
                    seen.add(key)
                    stdin=source_store.read_input(pid,key)
                    if key not in evidence_cache:
                        evidence_cache[key]=prepare_evidence(task,stdin,{})
                    verdict=check_external(task,reviewed,stdin,{},prepared=evidence_cache[key])
                    out.append(task,reviewed,stdin,verdict,strategy="independent_audit")
                    status=verdict["status"]
                    category=("confirmed" if status=="verified" and verdict.get("verdict") in SCORING
                              else "disproved" if status in ("passed","invalid") else "inconclusive")
                    report["tested"]+=1
                    report[category]+=1
                    results.append({"input_hash":key,"original_verdict":row.get("verdict"),
                                    "audit_status":status,"audit_verdict":verdict.get("verdict"),
                                    "classification":category})
                report["solutions"][sid]={"tested":len(results),
                    "confirmed":sum(r["classification"]=="confirmed" for r in results),
                    "results":results}
        report["score"]=summarize(trusted_tasks,out)
        atomic_bytes(output_dir/"audit-report.json",json.dumps(report,indent=2).encode())
        return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source-manifest",required=True)
    p.add_argument("--source-run",required=True)
    p.add_argument("--source-trusted",action="store_true")
    p.add_argument("--trusted-manifest",required=True)
    p.add_argument("--confirm-reviewed-judge",action="store_true",
                   help="confirm that the supplied audit scripts have been independently reviewed")
    p.add_argument("--output-run",required=True)
    p.add_argument("--max-per-solution",type=int,default=0,help="0 means all saved inputs")
    p.add_argument("--export",action="store_true")
    a=p.parse_args()
    if not a.confirm_reviewed_judge:
        p.error("independent judge review must be explicitly confirmed")
    source=load_manifest(a.source_manifest,trust_judge=a.source_trusted)
    trusted=load_manifest(a.trusted_manifest,trust_judge=True)
    report=audit(source,trusted,a.source_run,a.output_run,a.max_per_solution)
    print(json.dumps({k:v for k,v in report.items() if k not in ("solutions","score")},indent=2))
    print("Verified solutions:",report["score"]["verified"])
    if a.export:
        root=Path(a.output_run)
        with run_lock(root):
            result=export(trusted,RunStore(root),root/"submission.zip")
        print("ZIP:",result["zip"])


if __name__=="__main__":
    main()
