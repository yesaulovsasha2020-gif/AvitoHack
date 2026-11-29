"""Reproducible, resumable contest runner. Only the run command calls Qwen."""
import argparse
import importlib.util
import json
import os
import re
import sys
import time
from pathlib import Path

from evaluation.dataset import load_task, digest
from evaluation.external import load_manifest
from evaluation.storage import RunStore, atomic_bytes
from evaluation import benchmark
from . import contest, model
from .external import ExternalSession
from .night import run_lock
from .session import Session
from .loop import run_loop
from .quota import Quota


def write_json(path,value):
    atomic_bytes(path,(json.dumps(value,ensure_ascii=False,indent=2)+"\n").encode("utf-8"))


def manifest_from_folder(root,default_time,default_memory,*,include_reference=False,default_comparison="unknown"):
    """Adapt the repository's numbered folder layout, not an assumed official format."""
    root=Path(root)
    rows=[]
    for folder in sorted(root.iterdir(),key=lambda p:(not p.name.isdigit(),int(p.name) if p.name.isdigit() else p.name)):
        if not folder.is_dir() or not re.fullmatch(r"[1-9][0-9]{0,5}",folder.name):
            continue
        pid=folder.name
        statement=(folder/"statement.md").read_text(encoding="utf-8")
        metadata=folder/"task.json"
        meta=json.loads(metadata.read_text(encoding="utf-8")) if metadata.is_file() else {}
        if set(meta)-{"time_limit_s","memory_limit_mb","comparison","samples","validator","checker"}:
            raise ValueError(f"{pid}: unsupported task.json keys")
        samples=meta.get("samples")
        if samples is None:
            # Preserve exact sample input; only pair adjacent, explicitly labeled blocks.
            fence=r"\x60\x60\x60"
            block=fence+r"\n((?:(?!"+fence+r").)*?)"+fence
            inputs=re.findall(r"\*\*Ввод\*\*\s*"+block,statement,re.S)
            pairs=re.findall(r"\*\*Ввод\*\*\s*"+block+r"\s*\*\*Вывод\*\*\s*"+block,statement,re.S)
            answers=dict(pairs)
            samples=[dict(stdin=x,**({"stdout":answers[x]} if x in answers else {})) for x in dict.fromkeys(inputs)]
        solutions=[]
        for path in sorted(folder.iterdir()):
            if re.fullmatch(pid+r"-[1-9][0-9]{0,5}\.(?:py|cpp)",path.name):
                solutions.append(dict(id=path.stem,language="python" if path.suffix==".py" else "cpp",
                                      code=path.read_text(encoding="utf-8")))
        if not solutions:
            raise ValueError(f"{pid}: no numbered solutions")
        # Recognize the explicit limit header used by the local files, rather
        # than incorrectly applying the default to a 0.5-second task.
        header=re.search(r"(?m)^Лимиты (?:первого этапа|соревнования):\s*"
                         r"(\d+(?:[,.]\d+)?)\s+секунд[аы]?\s+CPU,\s*(\d+)\s+МиБ памяти\.",statement)
        time_limit=float(header[1].replace(",",".")) if header else default_time
        memory_limit=int(header[2]) if header else default_memory
        rows.append(dict(id=pid,statement=statement,solutions=solutions,samples=samples,
                         time_limit_s=meta.get("time_limit_s",time_limit),
                         memory_limit_mb=meta.get("memory_limit_mb",memory_limit),
                         comparison=meta.get("comparison",default_comparison)))
        if include_reference:
            refs=[p for p in folder.iterdir() if p.name in (pid+"-correct.py",pid+"-correct.cpp")]
            if len(refs)!=1:
                raise ValueError(f"{pid}: exactly one {pid}-correct.py/.cpp is required")
            ref=refs[0]
            rows[-1]["oracle"]={"code":ref.read_text(encoding="utf-8"),
                                "language":"python" if ref.suffix==".py" else "cpp"}
        for k in ("validator","checker"):
            if k in meta:
                rows[-1][k]=meta[k]
    if not rows:
        raise ValueError("no numbered task folders")
    return {"problems":rows}


def task_map(manifest=None,trust=False):
    return load_manifest(manifest,trust_judge=trust) if manifest else {str(i):load_task(i) for i in range(1,11)}


def selection(tasks,targets):
    return [sid for _,sid in contest.selected(tasks,targets)]


def fingerprint(tasks):
    return digest(json.dumps({pid:{s["id"]:t.fingerprint(s) for s in t.solutions}
                              for pid,t in tasks.items()},sort_keys=True))


def config_for(tasks,targets,manifest,trust,*,max_rounds=12,max_tokens=1600,
               max_tests=96,max_calls=32,max_time=240,share=True,rag=True,coverage=True,bootstrap_tests=0):
    if not 0<=bootstrap_tests<=64:
        raise ValueError("bootstrap test budget must be 0..64")
    if bootstrap_tests and (manifest or not share):
        raise ValueError("bootstrap requires the local trusted judge and sharing")
    config=dict(version=1,kind="external" if manifest else "local",
                dataset_fingerprint=fingerprint(tasks),targets=selection(tasks,targets),
                trust_judge=bool(trust),max_rounds=max_rounds,max_tokens=max_tokens,
                max_tests=max_tests,max_calls=max_calls,max_time=max_time,
                share=share,rag=rag,coverage=coverage)
    if bootstrap_tests:
        config['bootstrap_tests']=bootstrap_tests
    return config


def read_plan(root,tasks,config):
    path=root/"plan.json"
    if path.exists():
        previous=json.loads(path.read_text(encoding="utf-8"))
        if previous!=config:
            raise ValueError("run configuration or dataset changed; use a new run directory or original options")
    else:
        if (root/"checks.jsonl").exists() or (root/"sessions").exists():
            raise ValueError("refusing to mix a new automated run with an existing corpus")
        write_json(path,config)


def snapshot(root,tasks,config,quota,results,stop):
    store=RunStore(root)
    if config["kind"]=="external":
        scores=contest.summarize(tasks,store)
    else:
        scores=benchmark.summary(list(tasks.values()),store)
    status=dict(stop_reason=stop,results=results,score=scores,quota=quota.summary())
    write_json(root/"progress.json",status)
    return status


def bootstrap(root,tasks,config,deadline,report):
    """Optional CPU-only prepass, with no transfer of precomputed answers."""
    from .offline import sample_candidates
    limit=config.get("bootstrap_tests",0)
    if not limit:
        return True
    state_path=root/"bootstrap.json"
    state=json.loads(state_path.read_text()) if state_path.exists() else {}
    store=RunStore(root)
    for pid in dict.fromkeys(sid.split("-")[0] for sid in config["targets"]):
        if state.get(pid,{}).get("complete"):
            continue
        task=tasks[pid]
        inputs=sample_candidates(task,"mixed",limit)
        # Rebuild the same deterministic plan after interruption; completed
        # input checks are cached, and progress is updated after each input.
        cursor=state.get(pid,{}).get("cursor",0)
        for i in range(cursor,len(inputs)):
            if time.monotonic()>=deadline:
                return False
            benchmark.check_group(task,inputs[i],store,strategy="bootstrap:mixed",unsolved_only=True)
            state[pid]={"cursor":i+1,"total":len(inputs),"complete":False}
            write_json(state_path,state)
            if all(store.verified(task,s) for s in task.solutions):
                break
        score=benchmark.summary([task],store)
        state[pid]={"cursor":len(inputs),"total":len(inputs),"complete":True,"solved":score["solved"]}
        write_json(state_path,state)
        report(json.dumps({"bootstrap_task":pid,"solved":score["solved"],"generated":len(inputs)}))
    return True


def execute(root,tasks,config,quota,*,wall_seconds=1800,chat=None,report=print):
    """Resume the exact same run after a time/quota/API stop. No hidden retries."""
    root=Path(root)
    with run_lock(root):
        read_plan(root,tasks,config)
        progress=root/"progress.json"
        old=json.loads(progress.read_text(encoding="utf-8")) if progress.exists() else {}
        results=old.get("results",{})
        deadline=time.monotonic()+wall_seconds
        stop="complete"
        if not bootstrap(root,tasks,config,deadline,report):
            return snapshot(root,tasks,config,quota,results,"deadline")
        for sid in config["targets"]:
            if time.monotonic()>=deadline:
                stop="deadline"
                break
            task=tasks[sid.split("-")[0]]
            cls=ExternalSession if config["kind"]=="external" else Session
            session=cls(root,sid,task=task,mode="qwen",share=config["share"],
                        max_tests=config["max_tests"],max_calls=config["max_calls"],
                        max_time=config["max_time"])
            # Preserve the one hard cap across all runs. Deadline is soft for
            # sandbox tools; network request timeout is bounded by remaining time.
            def request(messages,**kwargs):
                if chat is not None:
                    return chat(messages,**kwargs)
                return model.chat(messages,timeout=max(1,min(90,deadline-time.monotonic())),**kwargs)
            result=run_loop(session,quota=quota,chat=request,max_rounds=config["max_rounds"],
                            max_tokens=config["max_tokens"],deadline=deadline,
                            allow_rag=config["rag"],allow_coverage=config["coverage"])
            results[sid]=result
            snapshot(root,tasks,config,quota,results,result["status"])
            report(json.dumps({"solution_id":sid,"status":result["status"],
                               "rounds":result["budget"]["rounds"],
                               "output_used":result["quota"]["output"]},ensure_ascii=False))
            if result["status"] in ("quota_exceeded","api_error","deadline"):
                stop=result["status"]
                break
        return snapshot(root,tasks,config,quota,results,stop)


def export_run(root,tasks,kind,include_candidates=False,*,fresh=False):
    root=Path(root)
    with run_lock(root):
        plan_path=root/"benchmark-plan.json"
        plan=json.loads(plan_path.read_text()) if plan_path.exists() else {}
        if kind=="external" and plan.get("closed_contest"):
            from .contest_output import ContestOutput
            store=ContestOutput(root,tasks,include_candidates=(
                include_candidates or (root/"candidates.zip").is_file())).store
        else:
            store=RunStore(root)
        if not include_candidates and plan.get("parallel_search") and not (fresh and kind=="local"):
            from .parallel import export_collected
            selected={pid:tasks[pid] for pid in plan['targets']}
            result=export_collected(root,selected,store,root/"submission.zip")
            write_json(root/"submission.report.json",result)
            return result
        if kind=="external":
            return contest.export(tasks,store,root/("candidates.zip" if include_candidates else "submission.zip"),include_candidates)
        if include_candidates:
            raise ValueError("candidate export only applies to external tasks")
        output=root/"submission.zip"
        result=benchmark.export(list(tasks.values()),store,output)
        write_json(root/"submission.report.json",result)
        return result


def preflight():
    """Local-only environment check: no model request, no key output."""
    import sandbox
    from retrieval import rag
    from .quota import Quota, budget_profile
    result={"python":sys.version.split()[0],
            "sdk_available":importlib.util.find_spec("openai") is not None}
    try:
        model.get_api_key()
        result["api_key_configured"]=True
    except (OSError,RuntimeError):
        result["api_key_configured"]=False
    try:
        r=sandbox.run("print(123)","python","",timeout_s=2,memory_mb=256)
        result["sandbox_ok"]=r["status"]=="OK" and r["stdout"].strip()=="123"
    except Exception as exc:
        result["sandbox_ok"]=False
        result["sandbox_error"]=type(exc).__name__
    result["retrieval"]=rag.runtime_snapshot(verify_embedding=True)
    result["quota"]=Quota().summary()
    result["benchmark_quota"]=Quota().benchmark_summary()
    result["budget_profile"]=budget_profile()
    result["ready_without_rag"]=(result["sdk_available"] and result["api_key_configured"]
                                 and result["sandbox_ok"])
    result["ready"]=(result["ready_without_rag"] and result["retrieval"]["rag_available"])
    if not result["retrieval"]["rag_available"]:
        result["ready_reason"]="Default benchmark enables RAG, but the lexical index is unavailable. Use --no-rag only when intentionally running without retrieval."
    elif result["retrieval"]["mode"]=="lexical":
        result["ready_reason"]="RAG is available in lexical mode; embedding prerequisites/runtime are unavailable."
    else:
        result["ready_reason"]="RAG embedding and lexical retrieval are available."
    return result


def cli(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="cmd",required=True)
    sub.add_parser("preflight",help="verify local environment without using Qwen")
    a=sub.add_parser("prepare",help="convert numbered folder layout to a portable manifest")
    a.add_argument("folder");a.add_argument("output")
    a.add_argument("--default-time",type=float,required=True)
    a.add_argument("--default-memory",type=int,required=True)
    a.add_argument("--include-reference",action="store_true")
    a.add_argument("--default-comparison",choices=("unknown","tokens"),default="unknown")
    for name in ("plan","run","status","export"):
        a=sub.add_parser(name)
        a.add_argument("--run",required=True)
        a.add_argument("--manifest")
        a.add_argument("--trust-manifest-judge",action="store_true")
        if name in ("plan","run"):
            a.add_argument("targets",nargs="*")
            a.add_argument("--max-rounds",type=int,default=12)
            a.add_argument("--max-tokens",type=int,default=1600)
            a.add_argument("--max-tests",type=int,default=96)
            a.add_argument("--max-calls",type=int,default=32)
            a.add_argument("--max-time",type=int,default=240)
            a.add_argument("--bootstrap-tests",type=int,default=0,
                           help="optional CPU-only mutations per local task before model calls (0..64)")
            a.add_argument("--no-share",action="store_true")
            a.add_argument("--no-rag",action="store_true")
            a.add_argument("--no-coverage",action="store_true")
        if name=="run":
            a.add_argument("--output-budget",type=int,default=200000)
            a.add_argument("--wall-seconds",type=int,default=1800)
            a.add_argument("--export",action="store_true",help="recheck and export verified tests after stopping")
        if name=="export":
            a.add_argument("--include-candidates",action="store_true")
    args=p.parse_args(argv)
    if args.cmd=="preflight":
        result=preflight()
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0 if result["ready"] else 1
    if args.cmd=="prepare":
        data=manifest_from_folder(args.folder,args.default_time,args.default_memory,
                                  include_reference=args.include_reference,
                                  default_comparison=args.default_comparison)
        output=Path(args.output)
        if output.exists():
            p.error("output already exists")
        write_json(output,data)
        try:
            load_manifest(output)
        except Exception:
            output.unlink()
            raise
        print(f"Prepared {len(data['problems'])} tasks; review metadata and limits.")
        return
    root=Path(args.run)
    tasks=task_map(args.manifest,args.trust_manifest_judge)
    kind="external" if args.manifest else "local"
    if args.cmd in ("status","export"):
        if not root.is_dir():
            p.error("run directory does not exist")
        if (root/"plan.json").exists():
            plan=json.loads((root/"plan.json").read_text())
            if plan["dataset_fingerprint"]!=fingerprint(tasks) or plan["kind"]!=kind:
                p.error("saved report/export uses a different dataset or sandbox fingerprint; do not disable fingerprints: use the original commit in a detached worktree for an old export, or use 'run-night benchmark reverify --source-run OLD --run NEW' for an explicit current-judge recheck in a separate directory")
        if args.cmd=="export":
            result=export_run(root,tasks,kind,args.include_candidates)
        else:
            with run_lock(root):
                store=RunStore(root)
                result=contest.summarize(tasks,store) if args.manifest else benchmark.summary(list(tasks.values()),store)
                if (root/"progress.json").exists():
                    result["stop_reason"]=json.loads((root/"progress.json").read_text())["stop_reason"]
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return
    if not (1<=args.max_rounds<=100 and 1<=args.max_tokens<=4096 and 1<=args.max_tests<=10000
            and 1<=args.max_calls<=1000 and 1<=args.max_time<=3600 and 0<=args.bootstrap_tests<=64):
        p.error("invalid run limits")
    if args.bootstrap_tests and (args.manifest or args.no_share):
        p.error("--bootstrap-tests requires local trusted judge and sharing")
    config=config_for(tasks,args.targets,args.manifest,args.trust_manifest_judge,
                      max_rounds=args.max_rounds,max_tokens=args.max_tokens,max_tests=args.max_tests,
                      max_calls=args.max_calls,max_time=args.max_time,share=not args.no_share,
                      rag=not args.no_rag,coverage=not args.no_coverage,bootstrap_tests=args.bootstrap_tests)
    if args.cmd=="plan":
        print(json.dumps(config,ensure_ascii=False,indent=2))
        return
    if args.wall_seconds<1:
        p.error("wall-seconds must be positive")
    quota=Quota(output_limit=args.output_budget)
    result=execute(root,tasks,config,quota,wall_seconds=args.wall_seconds,report=lambda s:print(s,flush=True))
    print("STOP:",result["stop_reason"],"progress:",root/"progress.json",flush=True)
    if args.export:
        exported=export_run(root,tasks,kind)
        print("ZIP:",exported["zip"],flush=True)


if __name__=="__main__":
    sys.exit(cli())
