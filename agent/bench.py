"""Task-oriented benchmark for contest problems with supplied reference answers.

One task at a time; shared preparation and automatic probes, then fair
round-robin model slices on unsolved submissions only. No API in plan/report.
The existing sandbox, quota, corpus and tool registry remain authoritative.
"""
import argparse
from collections import Counter
from contextvars import ContextVar
import json
import os
from pathlib import Path
import subprocess
import time

from evaluation.dataset import digest, examples
from evaluation.storage import RunStore, SCORING
from evaluation.external import ExternalTask, validator_result
from evaluation import benchmark
from . import contest, model
from .external import ExternalSession, ACCEPTED_VALIDITY, candidate_rows, review_rows
from .generator import generate
from .launch import task_map, fingerprint, write_json, export_run
from .loop import run_loop
from .setup_protocol import parse_setup
from .api_errors import error_info
from .protocol import completion_content
from .night import run_lock
from .offline import sample_candidates
from .quota import (Quota, QuotaExceeded, TASK_TOTAL_DEFAULT, TASK_INPUT_DEFAULT,
                   TASK_OUTPUT_DEFAULT)
from .session import Session, trace_append, bounded, dump, REUSE_TOOL


DEFAULTS=dict(task_output=TASK_OUTPUT_DEFAULT,task_input=TASK_INPUT_DEFAULT,task_total=TASK_TOTAL_DEFAULT,setup_output=5000,
              solution_output=6000,setup_rounds=2,first_rounds=1,max_rounds=6,
              max_tokens=1600,random_tests=128,batch=32,bootstrap_tests=24,
              rag_tests=24,auto_seconds=180,max_tests=192,max_calls=40,
              max_time=240,parallel_search=False,parallel_llms=2,task_seconds=360,finalize_seconds=30,background_tests=5000,background_batch=4,rag=True,coverage=True,diagnostics=True,json_mode=True,compact_tools=False,stop_on_candidate=True,shared_triage=True,adaptive_search=True,rag_guidance=True,structural_search=False,performance_search=False,smart_controller=False,task_schedule="auto",background_llm_percent=0,checker_workers=1,constraint_validator=True)

STRESS_TOOL=REUSE_TOOL
_contest_worker=ContextVar("benchmark_contest_worker",default=None)
_contest_store=ContextVar("benchmark_contest_store",default=None)


def current_store(root):
    return _contest_store.get() or RunStore(root)


def config_for(tasks,targets,manifest,trust,**opts):
    cfg=dict(DEFAULTS,**opts)
    closed=cfg.get("closed_contest",False)
    if closed:
        if not manifest or cfg["parallel_search"] or cfg["task_schedule"]=="sequential":
            raise ValueError("closed contest requires an external manifest and the Main global-pass scheduler")
        cfg["stop_on_candidate"]=False
    if cfg["task_schedule"]=="auto":
        cfg["task_schedule"]="sequential" if cfg["parallel_search"] else "passes"
    if cfg["task_schedule"] not in ("sequential","passes"):
        raise ValueError("invalid task_schedule")
    if cfg["task_schedule"]=="sequential" and not cfg["parallel_search"]:
        raise ValueError("sequential task scheduling requires parallel_search")
    if type(cfg["background_llm_percent"]) is not int or not 0<=cfg["background_llm_percent"]<=30:
        raise ValueError("background_llm_percent must be 0..30")
    if cfg["background_llm_percent"] and not ((cfg["parallel_search"] or
            (closed and cfg["checker_workers"]==2 and cfg["parallel_llms"]==2)) and cfg["adaptive_search"]):
        raise ValueError("deep background requires parallel and adaptive search")
    if type(cfg["checker_workers"]) is not int or cfg["checker_workers"] not in (1,2):
        raise ValueError("checker_workers must be 1 or 2")
    if not closed and cfg["checker_workers"]==2 and not (cfg["background_llm_percent"] and
            cfg["parallel_llms"]==2 and cfg["task_schedule"]=="sequential"):
        raise ValueError("two checker workers require sequential deep search and two LLM slots")
    ids=targets or list(tasks)
    if len(set(ids))!=len(ids) or any(pid not in tasks for pid in ids):
        raise ValueError("benchmark selectors must be distinct task IDs, not solution IDs")
    if manifest:
        for pid in ids:
            if "oracle" not in tasks[pid].supplied:
                raise ValueError(f"{pid}: benchmark requires an organizer-supplied reference (oracle)")
    for k in ("task_output","task_input","task_total","setup_output","solution_output","setup_rounds",
              "first_rounds","max_rounds","max_tokens","batch","max_tests",
              "max_calls","auto_seconds","max_time","parallel_llms","task_seconds","finalize_seconds","background_tests","background_batch"):
        if type(cfg[k]) is not int or cfg[k]<1:
            raise ValueError("invalid "+k)
    for k in ("random_tests","bootstrap_tests","rag_tests"):
        if type(cfg[k]) is not int or cfg[k]<0:
            raise ValueError("invalid "+k)
    run_caps=(cfg.get("run_input_budget",0),cfg.get("run_output_budget",0))
    if any(run_caps) and not all(type(cap) is int and cap>0 for cap in run_caps):
        raise ValueError("explicit run budgets must both be positive integers")
    if not (cfg["setup_output"]<=cfg["task_output"] and cfg["solution_output"]<=cfg["task_output"]
            and cfg["first_rounds"]<=cfg["max_rounds"]<=100
            and cfg["setup_rounds"]<=8 and cfg["max_tokens"]<=4096
            and cfg["batch"]<=64 and cfg["bootstrap_tests"]<=64 and cfg["rag_tests"]<=64
            and cfg["random_tests"]<=5000 and cfg["max_tests"]<=10000
            and cfg["max_calls"]<=1000 and cfg["max_time"]<=3600 and cfg["auto_seconds"]<=3600):
        raise ValueError("inconsistent benchmark limits")
    if any(type(cfg[k]) is not bool for k in ("shared_triage","adaptive_search","rag_guidance")):
        raise ValueError("invalid shared_triage/adaptive_search/rag_guidance")
    if type(cfg["parallel_search"]) is not bool or not 1<=cfg["parallel_llms"]<=2 or not 30<=cfg["task_seconds"]<=3600 or not 1<=cfg["finalize_seconds"]<cfg["task_seconds"] or not 1<=cfg["background_tests"]<=10000 or not 1<=cfg["background_batch"]<=16:
        raise ValueError("invalid parallel search limits")
    retrieval_snapshot=None
    if cfg["rag"]:
        from retrieval.rag import runtime_snapshot
        retrieval_snapshot=runtime_snapshot(verify_embedding=True)
    try:
        code_revision=subprocess.run(
            ["git","rev-parse","HEAD"],cwd=Path(__file__).resolve().parents[1],
            check=True,capture_output=True,text=True,timeout=2).stdout.strip()
    except (OSError,subprocess.SubprocessError):
        code_revision=None
    if model.provider() != "contest":
        cfg["api_backend"] = {"provider":model.provider(), "model":model.connection_settings()[1]}
    return dict(cfg,version=2,kind="external" if manifest else "local",
                dataset_fingerprint=fingerprint({pid:tasks[pid] for pid in ids}),
                targets=ids,trust_judge=bool(trust),code_revision=code_revision,
                retrieval_snapshot=retrieval_snapshot)


class ScopedQuota:
    def __init__(self,quota,scopes):
        self.quota=quota
        self.scopes=scopes
        self.blocked=None

    def reserve(self,messages,max_tokens):
        self.blocked=None
        try:
            return self.quota.reserve(messages,max_tokens,scopes=self.scopes)
        except QuotaExceeded as exc:
            self.blocked=str(exc)
            raise

    def settle(self,key,usage=None):
        return self.quota.settle(key,usage)

    def summary(self):
        return self.quota.summary()

    def remaining(self):
        result={}
        for scope,limits in self.scopes.items():
            if limits:
                usage=self.quota.scoped_summary(scope)
                label=scope.split(":task:",1)[-1]
                result[label]={k:max(0,v-(usage["input"]+usage["output"] if k=="total" else usage[k])) for k,v in limits.items()}
        return result


def scope_root(root):
    return "benchmark:"+digest(str(Path(root).resolve()))[:24]


def scope_for(root,pid):
    return scope_root(root)+":task:"+pid


def quota_for(root,pid,cfg,quota,phase):
    task=scope_for(root,pid)
    limits={scope_root(root):{},task:{"input":cfg["task_input"],"output":cfg["task_output"],"total":cfg.get("task_total",35000)}}
    if cfg.get("local_gpu"):
        return ScopedQuota(quota,{scope_root(root):{},task:{},task+":"+phase:{}})
    if phase=="setup":
        limits[task+":setup"]={"output":cfg["setup_output"]}
    elif phase=="triage":
        limits[task+":triage"]={"output":cfg["max_tokens"]}
    else:
        limits[task+":solution:"+phase]={"output":cfg["solution_output"]}
    return ScopedQuota(quota,limits)


def folder(root,pid):
    p=root/"tasks"/pid
    p.mkdir(parents=True,exist_ok=True)
    return p


def read_state(root,pid):
    path=folder(root,pid)/"state.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {
        "stage":"samples","setup_rounds":0,"seed":0,"generated_requested":0,
        "blocked_solutions":[],"finished":False}


def save_state(root,pid,state):
    write_json(folder(root,pid)/"state.json",state)


def event(root,pid,kind,**data):
    trace_append(root/"events.jsonl",dict(at=time.time(),task=pid,event=kind,**data))


def task_samples(task):
    return [s["stdin"] for s in task.samples] if isinstance(task,ExternalTask) else examples(task)


def eligible_candidates(store,task,sol,*,latest_only=True):
    if not isinstance(task,ExternalTask):
        return []
    return [r for r in candidate_rows(store,task,sol,latest_only=latest_only)
            if r.get("evidence",{}).get("validity") in ACCEPTED_VALIDITY]


def solved_or_candidate(store,task,sol,cfg):
    return bool(store.verified(task,sol) or
                (cfg["stop_on_candidate"] and eligible_candidates(store,task,sol,latest_only=cfg.get("closed_contest",False))))


def remaining(root,task,cfg,store=None):
    store=store if store is not None else current_store(root)
    return [s["id"] for s in task.solutions if not solved_or_candidate(store,task,s,cfg)]


def solution_rounds(root,sid):
    """Count received rounds across roles; a quick round is real search work."""
    folder=Path(root)/"sessions"/"qwen"/sid
    result=[]
    for path in (folder/"state.json",folder/"roles"/"quick"/"state.json"):
        try:
            state=json.loads(path.read_text(encoding="utf-8"))
            result.append(max(0,int(state.get("rounds",0))-int(state.get("adaptive_rounds",0))))
        except FileNotFoundError:
            result.append(0)
    return tuple(result)


def triage_credit(root,sid):
    task_state=read_state(root,sid.split("-",1)[0])
    triage=task_state.get("triage",{})
    return int(triage.get("status") in ("received","complete") and sid in triage.get("analyses",{}))


def search_rounds(root,sid):
    return sum(solution_rounds(root,sid))+triage_credit(root,sid)


def fair_order(root,ids,task=None):
    # Count both roles and the shared first look; stable source-hash ties
    # make the new scheduler independent of incidental input/ID order.
    keys={s["id"]:digest(s["code"]) for s in task.solutions} if task else {}
    return sorted(ids,key=lambda sid:(search_rounds(root,sid),keys.get(sid,"")))


def session_for(root,task,sid,cfg,mode,deadline,*,store=None,role=None):
    cls=ExternalSession if isinstance(task,ExternalTask) else Session
    # Automatic work gets its own session budget, separate from targeted LLM.
    auto=mode=="manual"
    background=cfg["background_tests"] if cfg.get("parallel_search") else 0
    extra_probes=32*bool(cfg.get("structural_search"))+24*bool(cfg.get("performance_search"))
    independent=_contest_worker.get()
    if store is None:
        store=_contest_store.get()
    auto_time=max(cfg["auto_seconds"],cfg["task_seconds"]) if background else cfg["auto_seconds"]
    if role=="setup":
        auto_time=max(auto_time,15)
    s=cls(root,sid,task=task,mode=mode,share=True,
          max_tests=min(10000,max(256,cfg["random_tests"]+cfg["bootstrap_tests"]+cfg["rag_tests"]+background+extra_probes+64)) if auto else cfg["max_tests"],
          max_calls=min(1000,max(40,cfg["random_tests"]+background+extra_probes+16)) if auto else cfg["max_calls"],
          max_time=auto_time if auto else cfg["max_time"],store=store,role=role)
    s.skip_solved=True
    s.closed_contest=cfg.get("closed_contest",False)
    s.require_valid_input=bool(cfg.get("local_gpu"))
    if independent:
        s.background_submit=lambda proposal: independent.submit(task.id,sid,proposal)
    s.parallel_enabled=cfg.get("parallel_search",False)
    s.adaptive_enabled=s.parallel_enabled and cfg.get("adaptive_search",True)
    s.rag_guidance_enabled=bool(cfg.get("rag") and cfg.get("rag_guidance",True))
    s.compact_tools=cfg.get("compact_tools",False)
    s.smart_controller=cfg.get("smart_controller",False)
    s.skip_candidates=cfg["stop_on_candidate"]
    s.hard_deadline=deadline
    task_state=read_state(root,task.id)
    s.benchmark_stage=("targeted_quick" if role else "targeted") if mode=="qwen" else task_state["stage"]
    if mode=="qwen" and cfg["rag_tests"] and "rag" in task_state.get("auto_completed",[]):
        s.state["auto_rag_replay"]=True
        s.save()
    if isinstance(s,ExternalSession) and "oracle" in task.supplied:
        s.tools["install_judge"]=(
            'Install or repair provisional validator/checker only: '
            '{"validator":"Python code printing VALID or INVALID",'
            '"comparison":"tokens or unknown","checker":"Python semantic checker code"}. '
            'Include only needed fields. The organizer reference is already installed; do not generate an oracle.')
    if isinstance(s,ExternalSession) and s.shared_path.exists():
        shared=json.loads(s.shared_path.read_text(encoding="utf-8"))
        if shared.get("judge_revision")!=s.state.get("judge_revision"):
            s.read_revision(shared["judge_revision"])
            s.state.update(shared)
            s.save()
    path=folder(root,task.id)/"generator.py"
    if path.exists():
        source=path.read_text(encoding="utf-8")
        meta_path=path.with_name("generator-meta.json")
        if meta_path.exists() and json.loads(meta_path.read_text(encoding="utf-8")).get("sha256")!=digest(source):
            raise ValueError("installed generator hash mismatch")
        s.benchmark_generator=source
        s.benchmark_generator_profiles=(json.loads(meta_path.read_text(encoding="utf-8")).get("supported_profiles")
                                        if meta_path.exists() else None)
        s.tools["stress_test"]=STRESS_TOOL
    if not cfg["rag"]:
        for name in ("rag_replay","search_examples"):
            s.tools.pop(name,None)
    if not cfg["coverage"]:
        s.tools.pop("get_coverage",None)
    return s


def auto_remaining_seconds(root,task,cfg):
    states=root/"sessions"/"manual"
    used=0
    for sol in task.solutions:
        p=states/sol["id"]/"state.json"
        if p.exists():
            used+=json.loads(p.read_text(encoding="utf-8"))["active_s"]
    return max(0,cfg["auto_seconds"]-used)


def auto_session(root,task,cfg,deadline,*,parallel=None):
    left=auto_remaining_seconds(root,task,cfg)
    if left<=0:
        return None
    for sid in remaining(root,task,cfg,parallel.store if parallel else None):
        s=parallel.session(sid) if parallel else session_for(root,task,sid,cfg,"manual",deadline)
        s.hard_deadline=min(deadline,time.monotonic()+left)
        s.benchmark_stage=read_state(root,task.id)["stage"]
        if s.available():
            return s
    return None


def auto_call(root,task,cfg,deadline,name,args,notify=print,*,parallel=None):
    s=auto_session(root,task,cfg,deadline,parallel=parallel)
    if s is None:
        return {"status":"auto_budget_or_done"}
    s.live_log=notify
    result=s.call(name,args,origin="auto")
    event(root,task.id,"auto_tool",solution=s.id,tool=name,
          status=result["status"],checked=result.get("checked",0),
          verified=result.get("all_verified_solutions",[]))
    return result


def setup_prompt(task,s,need_validator,need_generator,need_comparison,feedback):
    from .stress_catalog import graph_hint
    hint=graph_hint(task.statement) if need_generator else None
    system=("Prepare reusable input-testing tools for ONE unseen programming task. "
            "Read all bounds and structural constraints. The organizer reference is already installed; "
            "do not solve the problem or generate another reference. Return ONLY one complete JSON object. "
            "Use the generator field for ACTUAL executable Python, never a placeholder or the words Python source. Define def generate(seed, count): "
            "return a list of 1..count complete valid stdin strings, each including every header/count/body/tail line. Every smoke input must pass validation. For random cases use random.Random(seed); "
            "vary boundaries and adversarial structures. Randomize/rotate fixed cases with seed even for count=1; do not return the same prefix. "
            + ("Use the single advisory stress_hint if relevant. " if hint else
               "Preloaded stress helpers are optional: stress.array(n,lo,hi,kind,seed), stress.permutation(n,kind,seed), "
            "stress.edges(n,m,kind,seed), stress.strings(n,alphabet,seed), stress.matrices(rows,cols,lo,hi,seed), "
            "stress.ranges(n,q,kind,seed), stress.numbers(lo,hi), stress.points(n,lo,hi,kind,seed), stress.exhaustive(n,values,limit). "
            "Kinds: array random/equal/alternating/almost_sorted/distinct, permutation random/identity/reverse, "
            "edges undirected/connected/dag, ranges random/full/point/nested. ") +
            "Serialize fragments yourself, choose valid task-specific bounds. stress is preloaded. "
            "For N-followed-by-N-lines formats ONLY, stress.counted_lines(records) makes one full stdin; return [stress.counted_lines(records)], not return records. "
            "For large decimal tokens use stress.decimal_string(digits,kind='random',seed=0) without int conversion; for distinct common-prefix strings use stress.prefix_strings(n,length,common=0,seed=0). "
            "Cover tiny, boundary and legal large families; predicate problems need positive and negative near-misses. Each case <=4 million bytes, batch <=8 million; return fewer large cases if needed. "
            "Do not print JSON: the controller serializes the return value. No CLI, files or network. "
            "If you only have fixed ready tests, return {\"inputs\":[\"complete stdin\"]}; "
            "this is not a reusable generator and may require another preparation round. "
            "For a requested validator provide Python reading stdin and printing VALID or INVALID. "
            "For requested comparison choose tokens only for unique output; otherwise provide a checker "
            "reading JSON {stdin,actual,expected}, printing ACCEPT or REJECT. "
            "Generated judges are provisional. Include only requested components or ready inputs. "
            "Keep code short, no reasoning inside comments. Repair the exact previous_feedback error.")
    payload=dict(statement=task.statement,time_limit_s=task.judge["time_limit_s"],
                 memory_limit_mb=task.judge["memory_limit_mb"],
                 requested={"validator":need_validator,"generator":need_generator,
                            "comparison":need_comparison},
                 samples=[x[:1600] for x in task_samples(task)[:4]],
                 previous_feedback=feedback)
    if need_generator and getattr(s,"parallel_enabled",False):
        system += ' Parallel search: optionally define generate(seed,count,size=None,mode="random") and return an optional profiles array alongside generator. Each profile has mode and/or size; size is a legal explicit integer. Modes: exhaustive/random/boundary/structured/stress. Prefer a few diverse profiles including a large case. Only declare size/mode profiles if your function explicitly accepts those parameters. Old seed/count generators remain supported.'
    if hint:
        payload["stress_hint"]=hint
    if getattr(s,"smart_controller",False) and model.provider()=="ollama" and need_generator and not (need_validator or need_comparison):
        system=("Return one complete JSON object: {\"generator\":\"Python source\"} or {\"inputs\":[\"complete stdin\"]}. "
                "Write a short generate(seed,count) returning 1..count complete valid stdin strings. "
                "Use the supplied format and constraints; vary seed. No input(), solving, printed JSON, files or network. "
                "Prefer a short complete generator or a few concrete inputs over a long incomplete answer.")
    return [{"role":"system","content":system},{"role":"user","content":dump(payload)}]


def _smoke_problem(s, task, text, seed, index, validity):
    # Store only an input, not a judge record. Large cases remain inspectable
    # without pushing megabytes of escaped text into the next setup request.
    problem = dict(seed=seed,index=index,validity=validity,
                   input_id=s.store.save_input(task.id,text),
                   input_bytes=len(text.encode("utf-8")))
    if len(dump(text))<=400:
        problem["stdin"]=text
    else:
        preview=text[:160]
        while len(dump(preview))>400:
            preview=preview[:len(preview)//2]
        problem.update(input_preview=preview,truncated=True)
    problem["reason"]=("validator rejected this input" if validity=="invalid"
                       else "validator did not establish validity (unknown output or execution failure)")
    return problem


def install_generator(root,task,s,code,profiles=None):
    smoke=[]
    normalized=code
    seen=set()
    accepted=set()
    problem=None
    if isinstance(task,ExternalTask):
        validator=task.supplied.get("validator") or s.generated.get("validator")
        if not validator:
            return {"status":"generator_error","reason":"validator unavailable"}
        validator_kind=("trusted_validator" if task.trusted and "validator" in task.supplied
                        else "provisional_validator")
        validate=lambda text:validator_result(validator,text)
    else:
        validator_kind="local_validator"
        validate=task.judge["validator"]
    for seed,count in ((0,8),(1,4)):
        if time.monotonic()>=getattr(s,"hard_deadline",float("inf")):
            return {"status":"generator_error","reason":"deadline before generator smoke"}
        cases,info=generate(normalized,seed,count)
        if cases is None:
            return dict(info,seed=seed,smoke=smoke,problem_input=problem)
        info=dict(info)
        normalized=info.pop("normalized_source",normalized)
        # Adapter deduplicates before returning at most count cases. Raw
        # production stats cover the entire emitted list; validity stats
        # cover only the bounded returned unique prefix, not unseen cases.
        unique_cases=list(dict.fromkeys(cases))
        def count_field(key,default):
            value=info.get(key)
            return value if type(value) is int and 0<=value<=64 else default
        unique=max(len(unique_cases),count_field("unique",len(unique_cases)))
        produced=max(unique,count_field("produced",len(cases)))
        cross=sum(text in seen for text in unique_cases)
        counts={"valid":0,"invalid":0,"unknown":0}
        for index,text in enumerate(unique_cases,1):
            if time.monotonic()>=getattr(s,"hard_deadline",float("inf")):
                return {"status":"generator_error","reason":"deadline during generator smoke"}
            value=validate(text)
            from evaluation.validation_feedback import ValidationResult
            if isinstance(value,ValidationResult):
                value=bool(value)
            kind="valid" if value is True else "invalid" if value is False else "unknown"
            counts[kind]+=1
            if kind=="valid":
                accepted.add(text)
            elif problem is None or (problem["validity"]=="unknown" and kind=="invalid"):
                # Prioritize a definite rejection over an unknown validator result.
                problem=_smoke_problem(s,task,text,seed,index,kind)
        seen.update(unique_cases)
        smoke.append(dict(seed=seed,requested=count,generated=len(cases),**counts,
                          produced=produced,unique=unique,duplicates=produced-unique,
                          checked_unique=len(unique_cases),unchecked_unique=unique-len(unique_cases),
                          cross_seed_repeats=cross,new_unique=len(unique_cases)-cross,
                          first_input_id=digest(cases[0]) if cases else None,
                          generation=info))
    stats={key:sum(row[key] for row in smoke) for key in
           ("valid","invalid","unknown","generated","produced","duplicates",
            "checked_unique","unchecked_unique","cross_seed_repeats")}
    stats.update(unique_across_seeds=len(seen),valid_unique_across_seeds=len(accepted),
                 validator_kind=validator_kind)
    # Validity is mandatory; diversity is advisory. A small, deterministic
    # boundary suite is legitimate, including identical output on both seeds.
    if problem is not None or not all(row["valid"] for row in smoke):
        return dict(status="generator_error",reason="smoke requires every checked input to be accepted",
                    problem_input=problem,stats=stats,smoke=smoke,
                    next_action="Repair generator constraints; if validity is unknown, diagnose validator failure. Do not weaken the validator.")
    supported=smoke[-1]["generation"].get("supported_profiles")
    if profiles and supported is not None and any(set(profile)-set(supported) for profile in profiles):
        return dict(status="generator_error",reason="declared profiles require matching explicit size/mode parameters",
                    stats=stats,smoke=smoke,
                    next_action="Remove unsupported profiles or add explicit matching parameters to generate().")
    diversity_warning=None
    if smoke[-1]["new_unique"]==0:
        diversity_warning="Seeds repeat all returned cases; rotate/sample edge cases, including when count=1."
    elif smoke[0]["first_input_id"]==smoke[-1]["first_input_id"]:
        diversity_warning="First emitted input repeats across seeds in smoke batches; possible fixed-prefix waste at count=1."

    if diversity_warning:
        stats["diversity_warning"]=diversity_warning
    from evaluation.storage import atomic_bytes
    atomic_bytes(folder(root,task.id)/"generator.py",normalized.encode("utf-8"))
    write_json(folder(root,task.id)/"generator-meta.json",
               {"sha256":digest(normalized),"smoke":smoke,"stats":stats,"profiles":profiles or [],"supported_profiles":supported})
    return dict(status="generator_installed",valid=stats["valid"],generated=stats["generated"],
                smoke=smoke,stats=stats,sha256=digest(normalized),
                warning="smoke checks do not prove generator correctness or validator trust")


def setup_feedback(feedback):
    """Keep repair evidence intact even when other setup tool results are large."""
    if len(dump(feedback))<=2400:
        return feedback
    generator=feedback.get("generator")
    if not isinstance(generator,dict) or generator.get("status")!="generator_error":
        next_action=feedback.get("next_action")
        if next_action:
            return {"next_action":next_action,
                    "summary":bounded({k:v for k,v in feedback.items() if k!="next_action"},1400)}
        return bounded(feedback,2400)
    # Full result is logged by install_generator event. Keep only the fields
    # relevant for repairing the generator; never replace the input with a
    # slice of the serialized response.
    repair={k:generator[k] for k in ("status","reason","error_type","line","seed",
                                    "problem_input","stats","next_action") if k in generator}
    for key in ("reason","error_type","next_action","stderr"):
        if isinstance(generator.get(key),str):
            repair[key]=generator[key][:300]
    out={"generator":repair}
    for row in generator.get("smoke",[]):
        summary={k:row[k] for k in ("seed","requested","generated","valid","invalid","unknown",
                 "produced","unique","duplicates","checked_unique","unchecked_unique",
                 "cross_seed_repeats","new_unique") if k in row}
        candidate=repair.get("smoke",[])+[summary]
        if len(dump({"generator":dict(repair,smoke=candidate)}))<=2100:
            repair["smoke"]=candidate
    for key in ("judge","ready_inputs","missing_required_fields","next_action"):
        if key in feedback:
            value=feedback[key]
            if len(dump(dict(out,**{key:value})))<=2350:
                out[key]=value
                continue
            if isinstance(value,dict):
                value={k:value[k] for k in ("status","reason","checked","counts","candidate_count",
                                           "sample_check") if k in value}
            if len(dump(dict(out,**{key:value})))<=2350:
                out[key]=value
    return out


def ready_inputs(root,task,s,inputs):
    """Check proposed tests independently; newline adaptation requires validity."""
    chosen=[]
    for text in inputs:
        def valid(value):
            if isinstance(task,ExternalTask):
                return s._valid(value) in ("official_sample","trusted_validator","provisional_validator")
            return task.judge["validator"](value)
        candidate=text
        adaptation=None
        if "\n" not in text and "\\n" in text and not valid(text):
            decoded=text.replace("\\r\\n","\r\n").replace("\\n","\n").replace("\\t","\t")
            if valid(decoded):
                candidate=decoded
                adaptation="escaped_input_lines"
        if candidate not in chosen:
            chosen.append(candidate)
        if adaptation:
            source=s.store.save_input(task.id,text)
            target=s.store.save_input(task.id,candidate)
            trace_append(folder(root,task.id)/"setup-input-provenance.jsonl",{
                "source_input_id":source,"target_input_id":target,"adaptation":adaptation})
    result=s.call("try_tests",{"inputs":[{"stdin":x} for x in chosen],"stop_on_hit":False},origin="model")
    return dict(result,component="ready_inputs",warning="fixed tests are not an installed generator")


def setup(root,task,cfg,state,quota,request,deadline,notify=print,*,parallel=None):
    """Bounded mandatory shared preparation; never ask for a new reference."""
    pid=task.id
    if not remaining(root,task,cfg):
        return "ok"
    closed=cfg.get("closed_contest",False)
    local_schema_mode=bool(cfg.get("local_gpu") and cfg.get("constraint_validator",False))
    setup_limit=min(5 if local_schema_mode else 2,cfg["setup_rounds"]) if closed else cfg["setup_rounds"]
    while state["setup_rounds"]<setup_limit:
        if not remaining(root,task,cfg):
            break
        repair_validator = closed and state["setup_rounds"] > 0
        repair_reserve=min(10,cfg["finalize_seconds"]) if cfg.get("local_gpu") else cfg["finalize_seconds"]
        if repair_validator and ((not local_schema_mode and not state.get("repair_rejected_validator"))
                                 or deadline-time.monotonic() <= repair_reserve):
            break
        if state.get("setup_api_error",{}).get("retry_at",0)>time.time():
            return "api_error" if state["setup_api_error"].get("status_code")==429 else ("setup_deferred" if closed else "api_error")
        if time.monotonic()>=deadline:
            return "deadline"
        sid=remaining(root,task,cfg)[0]
        s=parallel.session(sid) if parallel else session_for(
            root,task,sid,cfg,"manual",deadline,role="setup" if closed else None)
        external=isinstance(task,ExternalTask)
        need_validator=external and "validator" not in task.supplied and "validator" not in s.generated
        if repair_validator and not need_validator and not local_schema_mode:
            break
        need_comparison=(external and task.judge["comparison"]=="unknown"
                         and "checker" not in task.supplied and "checker" not in s.generated
                         and s.generated.get("comparison")!="tokens")
        need_generator=bool(cfg["random_tests"] and not cfg.get("background_llm_percent")
                            and not (folder(root,pid)/"generator.py").exists())
        # Keep judge preparation mandatory. A task with a trusted judge
        # and a single residual target needs source analysis, not a generic
        # paid generator. With multiple targets allow one optional setup.
        adaptive_setup=bool(parallel and cfg.get("adaptive_search",True))
        if adaptive_setup and need_generator and not (need_validator or need_comparison):
            left=len(remaining(root,task,cfg,parallel.store))
            reason=("one_remaining_target" if left<=1 else
                    "optional_attempt_used" if state.get("optional_generator_attempts",0)>=1 else
                    "low_time" if deadline-time.monotonic()<(120 if cfg.get("smart_controller") and model.provider()=="ollama" else 45) else None)
            if reason:
                need_generator=False
                state["generator_setup_skipped"]=reason
                save_state(root,pid,state)
                event(root,pid,"generator_setup_skipped",reason=reason)
        if not (need_validator or need_generator or need_comparison):
            break
        # Old saved plans without the flag keep the legacy behavior. A failed
        # declarative attempt falls back to the existing Python setup path.
        use_spec=bool(need_validator and cfg.get("constraint_validator",False)
                      and (state.get("local_spec_attempts",0)<2 if local_schema_mode
                           else not state.get("constraint_spec_attempted")))
        standalone_spec=bool(use_spec and local_schema_mode)
        if local_schema_mode and need_validator:
            # A failed declarative validator must have a dedicated Python
            # fallback; do not make a short response carry two distinct jobs.
            need_comparison=False
        msgs=setup_prompt(task,s,need_validator,need_generator,need_comparison,state.get("setup_feedback"))
        if closed:
            msgs[0]["content"]=(
                "Prepare judge metadata for an unseen programming contest task. Return one compact JSON object. "
                "The organizer reference is already installed. When requested, prioritize an executable Python "
                "validator as the 'validator' string. Read the complete stdin and check its format, field counts, "
                "bounds, and input invariants against the statement and samples. Preserve explicitly required "
                "empty rows and print exactly VALID for every legal instance, including negative-answer instances. "
                "Check only input guarantees. The property the contestant must decide can be false on valid input. "
                "Never print the contestant output. Print INVALID only for a violated input guarantee. "
                "You may explain a rejection on a stderr line "
                "starting VALIDATOR_REASON:. A validator must check input rather than run the problem solution. "
                "For the requested 'comparison' field choose exactly 'tokens' for a unique exact token sequence, "
                "or 'unknown' if there may be multiple answers or numerical tolerance. For semantic output, "
                "you may provide a Python 'checker' reading JSON with stdin, actual, and expected and printing "
                "ACCEPT or REJECT. If a generator is requested, provide a Python 'generator' defining "
                "generate(seed,count) returning complete stdin strings. Omit components you cannot implement. "
                "Do not include an oracle, ready inputs, explanations, or markdown.")
        if use_spec:
            from .constraint_validator import setup_spec_instructions, compact_evidence, SPEC_PROMPT, SPEC_SCHEMA
            if closed:
                msgs[0]["content"]=(
                    "Prepare judge metadata for ONE unseen programming contest task. "
                    "Return one compact JSON object; include only requested components. "
                    "The organizer reference is already installed. Do not generate an oracle. "
                    "For requested comparison choose tokens for unique exact token output, unknown otherwise. "
                    "For semantic output, optionally provide checker Python reading JSON "
                    "{stdin,actual,expected}, printing ACCEPT or REJECT. "
                    "If a generator is requested, define generate(seed,count) returning complete valid stdin strings. "
                    "Omit components you cannot implement. No markdown or explanations. ")
            else:
                msgs[0]["content"]=msgs[0]["content"].replace(
                    "For a requested validator provide Python reading stdin and printing VALID or INVALID. ", "")
            msgs[0]["content"] += "\n" + setup_spec_instructions()
            payload=json.loads(msgs[1]["content"])
            payload["requested"]["validator"]=False
            payload["requested"]["validator_spec"]=True
            payload["validator_static_evidence"]=compact_evidence(task.statement,task_samples(task))
            msgs[1]["content"]=dump(payload)
            if standalone_spec:
                msgs[0]["content"]=SPEC_PROMPT
                payload["requested"]={"validator_spec":True}
                msgs[1]["content"]=dump(payload)
        response_schema=None
        if standalone_spec:
            response_schema=SPEC_SCHEMA
        elif local_schema_mode and not need_generator:
            from .setup_protocol import judge_response_schema
            response_schema=judge_response_schema(validator=need_validator,comparison=need_comparison)
            if need_validator:
                msgs[0]["content"] = ("Return exactly one JSON object with validator, a complete Python input "
                    "validator reading stdin and printing VALID or INVALID. Check only stated input guarantees "
                    "and accept every official sample, including negative-answer instances. "
                    "Do not return a generator, comparison, or reference. Use ordinary Python source without markdown. "
                    "Repair the concrete previous_feedback error.")
            else:
                msgs[0]["content"] = ("Return exactly one JSON object with comparison set to tokens only if "
                    "the statement requires one exact token sequence, otherwise unknown. "
                    "For multiple valid answers or numeric tolerance optionally include checker, complete Python "
                    "reading JSON {stdin,actual,expected}, printing ACCEPT or REJECT. "
                    "Matching official samples is not proof of unique output. If uncertain, use unknown. "
                    "Do not return a validator, generator, or reference.")
        if need_generator:
            from .constraint_validator import load_contract
            contract=load_contract(root,task)
            if contract:
                payload=json.loads(msgs[1]["content"])
                payload["validator_contract"]=contract
                msgs[1]["content"]=dump(payload)
        sq=quota_for(root,pid,cfg,quota,"setup")
        try:
            key,cap=sq.reserve(msgs,min(4096,cfg["setup_output"]))
        except QuotaExceeded:
            if repair_validator:
                break
            return "setup_budget" if sq.blocked.startswith("scope ") else "quota_exceeded"
        state["setup_requests"]=state.get("setup_requests",0)+1
        next_round=state["setup_rounds"]+1
        save_state(root,pid,state)
        trace_append(folder(root,pid)/"setup-requests.jsonl",{
            "round":next_round,"request":state["setup_requests"],"reservation_id":key,"max_tokens":cap,"messages":msgs})
        notify(f"[{pid}] Qwen setup {next_round}/{setup_limit} (max {cap} output tokens)")
        try:
            if parallel:
                response=parallel.overlap(request,msgs,max_tokens=cap,stream=False)
            else:
                response=request(msgs,max_tokens=cap,stream=False,
                                 **({"response_schema":response_schema} if response_schema is not None else {}))
        except Exception as exc:
            sq.settle(key)
            state["setup_api_error"]=error_info(exc)
            save_state(root,pid,state)
            event(root,pid,"setup_api_error",**state["setup_api_error"])
            return "deadline" if time.monotonic()>=deadline else ("setup_deferred" if closed and state["setup_api_error"].get("status_code")!=429 else "api_error")
        usage=getattr(response,"usage",None)
        sq.settle(key,usage)
        state["setup_rounds"]=next_round
        if use_spec:
            state["constraint_spec_attempted"]=True
            if standalone_spec:
                state["local_spec_attempts"]=state.get("local_spec_attempts",0)+1
        if adaptive_setup and need_generator and not (need_validator or need_comparison):
            state["optional_generator_attempts"]=state.get("optional_generator_attempts",0)+1
        state.pop("setup_api_error",None)
        save_state(root,pid,state)
        content,finish_reason=completion_content(response)
        trace_append(folder(root,pid)/"setup-responses.jsonl",{
            "round":state["setup_rounds"],"request":state["setup_requests"],"reservation_id":key,"response":content,
            "finish_reason":finish_reason,
            "usage":{"input":getattr(usage,"prompt_tokens",None),"output":getattr(usage,"completion_tokens",None)}})
        if parallel and not parallel.remaining():
            return "ok"
        if parallel and time.monotonic()>=deadline:
            return "deadline"
        feedback={}
        try:
            if finish_reason=="length":
                raise ValueError("output token limit reached; return shorter complete setup JSON")
            if content is None or not content.strip():
                raise ValueError("empty completion content; return complete setup JSON")
            fields=set()
            if need_validator:
                fields.add("validator")
                if use_spec: fields.add("validator_spec")
            if need_comparison:
                fields.update(("checker","comparison"))
            if standalone_spec:
                from .protocol import decode_object
                spec,_=decode_object(content,limit=80000)
                # Older injected clients used a wrapper. Live schema-constrained
                # requests return the specification itself.
                if set(spec)=={"validator_spec"}:
                    spec=spec["validator_spec"]
                value={"validator_spec":spec}
            else:
                value=parse_setup(content,generator_only=need_generator and not fields,
                                  judge_fields=fields if closed and not need_generator else None)

            judge_args={}
            if need_validator and use_spec and "validator_spec" in value:
                judge_args["validator_spec"]=value["validator_spec"]
            elif need_validator and "validator" in value:
                judge_args["validator"]=value["validator"]
            if need_comparison:
                for k in ("comparison","checker"):
                    if k in value:
                        judge_args[k]=value[k]
            if closed and "comparison" in judge_args and judge_args["comparison"] not in ("tokens","unknown"):
                judge_args.pop("comparison")
                feedback["comparison_error"]="comparison field must be 'tokens' or 'unknown'"
            if judge_args:
                feedback["judge"]=s.call("install_judge",judge_args,origin="model")
                if "validator_spec" in judge_args and feedback["judge"].get("constraint_spec_failed"):
                    # Preserve usable comparison/checker metadata even if the spec
                    # cannot be represented. Never install a weakened validator.
                    other={k:v for k,v in judge_args.items() if k!="validator_spec"}
                    if other:
                        feedback["comparison_install"]=s.call("install_judge",other,origin="model")
                    feedback["next_action"]="Declarative validator rejected: "+str(feedback["judge"].get("reason",""))[:800]+(". Repair the JSON specification." if standalone_spec and state.get("local_spec_attempts",0)<2 else ". Return the existing Python validator format instead.")

            if value.get("inputs"):
                feedback["ready_inputs"]=ready_inputs(root,task,s,value["inputs"])
            if need_generator and "generator" in value:
                feedback["generator"]=install_generator(root,task,s,value["generator"],value.get("profiles"))
                event(root,pid,"install_generator",origin="model",result=feedback["generator"])
            missing=[name for name,needed in (("generator",need_generator),("validator",need_validator)) if needed and not value.get(name)]
            if use_spec and need_validator and "validator_spec" in value:
                installed=feedback.get("judge",{})
                if installed.get("status")=="judge_installed" and "validator" in installed.get("installed",[]) and "validator" not in installed.get("rejected",[]):
                    missing=[x for x in missing if x!="validator"]
                elif "validator" not in missing:
                    missing.append("validator")
            if missing:
                feedback["missing_required_fields"]=missing
                if "generator" in missing and "inputs" in value:
                    feedback["next_action"]="Ready inputs were checked. Now return generator source defining generate(seed, count), not another fixed array."
            if not feedback:
                feedback={"error":"no requested components supplied"}
        except (ValueError,TypeError,SyntaxError) as exc:
            feedback={"error":str(exc)[:300]}
        if closed:
            sample_check=feedback.get("judge",{}).get("sample_check",{})
            failed=sample_check.get("rejected_checks",[]) or sample_check.get("checks",[])
            rejected=next((row for row in failed if row.get("script")=="validator"
                           and not row.get("passed")), None)
            state["repair_rejected_validator"]=bool(rejected or (need_validator and
                ("error" in feedback or "validator" in feedback.get("missing_required_fields", []))))
            if rejected and rejected.get("kind")=="negative":
                feedback["next_action"]="Validator failed the malformed-input smoke check. Return a corrected Python validator which rejects the extra record."
            elif rejected:
                feedback["next_action"]=(f"Official input example {rejected['sample']} failed validator smoke. "
                                         "It must print VALID regardless of the expected solution output. "
                                         "Return a corrected compact input validator.")
                reason=rejected.get("reason")
                if reason:
                    feedback["next_action"]+=" Observed failure: "+reason+"."
                sample=task.samples[rejected["sample"]-1]["stdin"]
                feedback["next_action"]+=" Official stdin excerpt: "+repr(sample[:240])
        if standalone_spec and state.get("local_spec_attempts",0)<2 and state.get("repair_rejected_validator"):
            feedback["next_action"]="Repair the rejected JSON specification, preserving every stated input constraint. "+str(feedback.get("judge",{}).get("reason",""))[:600]
        state["setup_feedback"]=setup_feedback(feedback)
        save_state(root,pid,state)
        event(root,pid,"setup_attempt",round=state["setup_rounds"],feedback=state["setup_feedback"])
        notify(f"[{pid}] setup result: {dump(state['setup_feedback'])[:1200]} | tokens {getattr(usage,'prompt_tokens',None)}/{getattr(usage,'completion_tokens',None)}")
    if local_schema_mode and isinstance(task,ExternalTask):
        ids=remaining(root,task,cfg)
        if ids:
            session=session_for(root,task,ids[0],cfg,"manual",deadline,role="setup")
            generated=session.generated
            validator_ready="validator" in task.supplied or "validator" in generated
            comparison_ready=("checker" in task.supplied or "checker" in generated
                              or task.judge["comparison"]=="tokens" or generated.get("comparison")=="tokens")
            state["judge_preparation"]={"validator_ready":validator_ready,
                                        "comparison_ready":comparison_ready}
            save_state(root,pid,state)
            if not validator_ready or not comparison_ready:
                return "setup_incomplete"
    return "ok"


def task_context(root,task,cfg,state,sid,store=None,*,role='main'):
    store=store if store is not None else current_store(root)
    stats=Counter(r["strategy"] for r in store.records if r["problem_id"]==task.id
                  and not r["strategy"].startswith("model:"))
    # The model's checks are summarized in recent_attempts/history, not here.
    target=next(s for s in task.solutions if s["id"]==sid)
    fingerprint=task.fingerprint(target)
    prior=next((r for r in reversed(store.records) if r["solution_id"]==sid
                and r["fingerprint"]==fingerprint
                and not r["strategy"].startswith("model:")),None)
    from .search_state import sibling_memory
    siblings=sibling_memory(root,task,sid,store,current_role=role)
    triage=state.get("triage",{})
    hints=[]
    if cfg.get("rag") and cfg.get("rag_guidance",True):
        from .rag_guidance import prepare,public
        hints=public(prepare(root,task,store))
    observations={}
    if cfg.get("closed_contest"):
        solution=next(sol for sol in task.solutions if sol["id"]==sid)
        observations={"pending_contest_observations":[
            {"input_id":row["input_hash"],"verdict":row.get("verdict"),"reason":row.get("reason"),
             "evidence":row.get("evidence",{})}
            for row in review_rows(store,task,solution,limit=3)]}
    return {"stage":"targeted_search","rag_hints":hints,**observations,
            "rag_shared_first_look":bool(triage.get("rag_hint_ids")),
            "first_look":triage.get("analyses",{}).get(sid),
            "first_look_feedback":triage.get("feedback"),"sibling_search":siblings,"verified_solutions":[s["id"] for s in task.solutions
                if store.verified(task,s)],"remaining_count":len(remaining(root,task,cfg,store)),
            "prepass_checks_by_strategy":dict(stats),
            "prior_target_input":({"input_id":prior["input_hash"],"status":prior["status"],
                                   "strategy":prior["strategy"]} if prior else None),
            "shared_generator_installed":(folder(root,task.id)/"generator.py").exists(),
            "setup_status":state.get("setup_result"),"auto_stages_completed":state.get("auto_completed",[])}


def replay_closed_observations(root,task,cfg,deadline,*,include_empty_boundary=False):
    ids=remaining(root,task,cfg)
    if not ids:
        return
    session=session_for(root,task,ids[0],cfg,"manual",deadline,role="setup")
    revision=session.state.get("judge_revision")
    if not revision or not session.available():
        return
    inputs={}
    if include_empty_boundary:
        from evaluation.external import empty_sequence_boundary
        boundary=empty_sequence_boundary(task.statement)
        if boundary:
            inputs[session.store.save_input(task.id,boundary)]=None
    for solution in task.solutions:
        for row in review_rows(session.store,task,solution,limit=2,skip_revision=revision):
            inputs[row["input_hash"]]=None
    if inputs:
        session.benchmark_stage="judge_replay"
        session.call("try_tests",{"inputs":[{"input_id":key} for key in list(inputs)[:16]],
                                  "stop_on_hit":False},origin="auto")


def _process_task(root,task,cfg,quota,request,deadline,notify,*,round_ceiling=None,auto_prepass=False,parallel=None):
    pid=task.id
    state=read_state(root,pid)
    if state["finished"]:
        return "complete"
    # Trusted local/supplied judges can use free probes before paid setup.
    # Unknown validity/comparison requires preparation before those probes.
    supplied_judge=(not isinstance(task,ExternalTask) or
                    ("validator" in task.supplied and
                     (task.judge["comparison"]!="unknown" or "checker" in task.supplied)))
    stages=(("samples","bootstrap","rag","setup","random","targeted") if supplied_judge
            else ("samples","setup","bootstrap","rag","random","targeted"))
    if cfg.get("structural_search") or cfg.get("performance_search"):
        extras=tuple(x for x in ("structural","performance") if cfg.get(x+"_search"))
        pos=stages.index("rag")+1
        stages=stages[:pos]+extras+stages[pos:]
    while state["stage"]!="done":
        if time.monotonic()>=deadline:
            return "deadline"
        if not remaining(root,task,cfg,parallel.store if parallel else None):
            state.update(stage="done",finished=True,stop_reason="all_targets_have_tests")
            save_state(root,pid,state)
            break
        stage=state["stage"]
        if auto_prepass and stage in ("setup","random","targeted"):
            return "prepass_complete"
        # Known judges can check shared proposals before paying for setup.
        # For an unseen judge wait until setup and free probing are complete.
        if (stage=="setup" and supplied_judge) or stage=="targeted":
            # The background factory need not wait for the primary agent.
            # For external tasks it starts only once the validator is available.
            if parallel and parallel.deep:
                parallel.refresh_background(request)
            from .triage import run as shared_first_look
            status=shared_first_look(root,task,cfg,state,quota,request,deadline,notify,parallel)
            if status!="ok":
                return status
            if not remaining(root,task,cfg,parallel.store if parallel else None):
                state.update(stage="done",finished=True,stop_reason="all_targets_have_tests")
                save_state(root,pid,state)
                break
        event(root,pid,"stage_start",stage=stage)
        notify(f"[{pid}] stage: {stage}; remaining {len(remaining(root,task,cfg,parallel.store if parallel else None))}/{len(task.solutions)}")
        if stage=="samples":
            cases=task_samples(task)
            for i in range(0,len(cases),64):
                if time.monotonic()>=deadline:
                    return "deadline"
                auto_call(root,task,cfg,deadline,"try_tests",{"inputs":[{"stdin":x} for x in cases[i:i+64]],"stop_on_hit":False},notify,parallel=parallel)
        elif stage=="setup":
            status=setup(root,task,cfg,state,quota,request,deadline,notify,parallel=parallel)
            if parallel:
                parallel.sync()
            state["setup_result"]=status
            save_state(root,pid,state)
            if status in ("quota_exceeded","api_error","deadline"):
                return status
            if cfg.get("closed_contest"):
                replay_closed_observations(root,task,cfg,deadline,include_empty_boundary=True)
            # A supplied reference is mandatory; a failed generated validator
            # does not make arbitrary inputs valid. Leave repairs to targeted search.
        elif stage=="bootstrap":
            if cfg["bootstrap_tests"]:
                if isinstance(task,ExternalTask):
                    auto_call(root,task,cfg,deadline,"neighbor_search",{"limit":cfg["bootstrap_tests"]},notify,parallel=parallel)
                else:
                    cases=sample_candidates(task,"mixed",cfg["bootstrap_tests"])
                    if cases:
                        auto_call(root,task,cfg,deadline,"try_tests",{"inputs":[{"stdin":x} for x in cases],"stop_on_hit":False},notify,parallel=parallel)
        elif stage=="rag":
            if cfg["rag"] and cfg["rag_tests"]:
                result=auto_call(root,task,cfg,deadline,"rag_replay",
                          {"limit":cfg["rag_tests"],"method":"adapted","stop_on_hit":False},notify,parallel=parallel)
                if result.get("retrieval_error"):
                    raise RuntimeError("enabled RAG replay failed: "+str(result.get("reason")))
        elif stage in ("structural","performance"):
            from .structural_search import bounded_families
            from .performance import search
            left=auto_remaining_seconds(root,task,cfg)
            # Keep some of the shared free-search budget for the performance stage.
            allowance=left*0.45 if stage=="structural" and cfg.get("performance_search") else left
            phase_end=min(deadline,time.monotonic()+allowance)
            # Only the trusted in-process local validator is eligible here.
            # External/generated validators must still run through the ordinary judge.
            accept=task.judge.get("validator") if not isinstance(task,ExternalTask) else None
            cases=bounded_families(task.statement,task_samples(task),performance=stage=="performance",limit=96,accept=accept,deadline=phase_end)
            event(root,pid,"family_pool",stage=stage,candidates=len(cases),families=sorted({f for f,_,_ in cases}),allowance_s=round(allowance,2))
            def check(family,size,stdin):
                result=auto_call(root,task,cfg,phase_end,"try_tests",{"inputs":[{"stdin":stdin}],"stop_on_hit":False},notify,parallel=parallel)
                event(root,pid,stage+"_probe",family=family,size=size,timing=result.get("timing",{}),status=result.get("status"),counts=result.get("counts",{}),verified=result.get("all_verified_solutions",[]))
                return result
            if stage=="structural":
                for family,size,stdin in cases[:32]:
                    if time.monotonic()>=phase_end:break
                    result=check(family,size,stdin)
                    if result.get("status") in ("auto_budget_or_done","budget_exceeded","deadline"):break
            else:
                search(cases,check,limit=24,deadline=phase_end)
        elif stage=="random" and parallel:
            if parallel.deep:
                parallel.refresh_background(request)
            parallel.step()
        elif stage=="random" and not _contest_worker.get():
            while state["generated_requested"]<cfg["random_tests"] and (folder(root,pid)/"generator.py").exists():
                if time.monotonic()>=deadline:
                    return "deadline"
                n=min(cfg["batch"],cfg["random_tests"]-state["generated_requested"])
                result=auto_call(root,task,cfg,deadline,"stress_test",
                                 {"seed":state["seed"],"count":n,"stop_on_hit":False},notify,parallel=parallel)
                if time.monotonic()>=deadline:
                    return "deadline"
                if result["status"] in ("auto_budget_or_done","generator_error","tool_error","invalid_tool_call","budget_exceeded"):
                    event(root,pid,"auto_random_stop",status=result["status"])
                    break
                state["seed"]+=1
                state["generated_requested"]+=n
                save_state(root,pid,state)
        elif stage=="targeted":
            # Round-robin within one task. First give every unsolved solution
            # the same initial ceiling, then one extra round per pass.
            ceilings=range(1,(round_ceiling if round_ceiling is not None else cfg["max_rounds"])+1)
            for ceiling in ceilings:
                if parallel:
                    parallel.round_ceiling=ceiling
                for sid in fair_order(root,remaining(root,task,cfg,parallel.store if parallel else None),
                                      task if cfg.get("shared_triage") else None):
                    if time.monotonic()>=deadline:
                        return "deadline"
                    if sid in state["blocked_solutions"]:
                        continue
                    s=session_for(root,task,sid,cfg,"qwen",deadline,store=parallel.store if parallel else None)
                    if cfg.get("closed_contest") and s.store.compile_failure(task,s.solution):
                        continue
                    if search_rounds(root,sid)>=ceiling or s.state["finished"] or not s.available():
                        continue
                    # Re-evaluate after a sibling was solved by an earlier slice.
                    if solved_or_candidate(s.store,task,s.solution,cfg):
                        continue
                    s.benchmark_context=task_context(root,task,cfg,state,sid,parallel.store if parallel else None)
                    if parallel:
                        s.benchmark_context["parallel"]=parallel.summary()
                        s.min_request_seconds=15
                    s.live_log=notify
                    sq=quota_for(root,pid,cfg,quota,sid)
                    event(root,pid,"target_slice",solution=sid,ceiling=ceiling,rounds_before=s.state["rounds"])
                    prior_judge=s.state.get("judge_revision")
                    result=run_loop(s,quota=sq,chat=parallel.wrap(request,s) if parallel else request,max_rounds=s.state["rounds"]+1,max_tokens=cfg["max_tokens"],
                                    deadline=deadline,allow_rag=cfg["rag"],allow_coverage=cfg["coverage"],
                                    stop_on_candidate=cfg["stop_on_candidate"],allow_diagnostics=cfg.get("diagnostics",False))
                    event(root,pid,"target_result",solution=sid,ceiling=ceiling,
                          status=result["status"],rounds=result["budget"]["rounds"],blocked=sq.blocked)
                    notify(f"{pid} / {sid}: {result['status']} (rounds {result['budget']['rounds']})")
                    if parallel:
                        parallel.observe(s)
                        if parallel.api_error:
                            return "api_error"
                    if result["status"] in ("api_error","deadline"):
                        return result["status"]
                    if cfg.get("closed_contest") and s.state.get("judge_revision")!=prior_judge:
                        replay_closed_observations(root,task,cfg,deadline)
                    # If the target was closed, pending opt-in replays can still
                    # help remaining siblings through the existing automatic budget.
                    if not s.adaptive_enabled and solved_or_candidate(s.store,task,s.solution,cfg):
                        for _ in range(2):
                            if not s.state.get("generator_replay",{}).get("sizes"):
                                break
                            runner=auto_session(root,task,cfg,deadline,parallel=parallel)
                            if runner is None:
                                break
                            replay=s.replay_generator(runner)
                            if replay is None:
                                break
                            event(root,pid,"auto_tool",solution=runner.id,tool="stress_test",
                                  status=replay["status"],checked=replay.get("checked",0),
                                  verified=replay.get("all_verified_solutions",[]))
                    if result["status"]=="quota_exceeded":
                        if not sq.blocked or not sq.blocked.startswith("scope "):
                            return "quota_exceeded"
                        if ":solution:" in sq.blocked:
                            state["blocked_solutions"].append(sid)
                            save_state(root,pid,state)
                        else:
                            state.update(stage="done",finished=True,stop_reason="task_budget")
                            save_state(root,pid,state)
                            return "complete"
            left=remaining(root,task,cfg,parallel.store if parallel else None)
            if parallel and cfg.get("adaptive_search",True) and left:
                # Do not revisit a task on many empty scheduler passes once
                # every primary session is blocked or explicitly finished.
                viable=False
                for target_id in left:
                    if target_id in state["blocked_solutions"]:
                        continue
                    target=session_for(root,task,target_id,cfg,"qwen",deadline,store=parallel.store)
                    if (not target.state["finished"] and target.available()
                            and search_rounds(root,target_id)<cfg["max_rounds"]):
                        viable=True;break
                if not viable:
                    state.update(stage="done",finished=True,stop_reason="no_eligible_primary")
                    save_state(root,pid,state)
                    break
            if left and round_ceiling is not None and round_ceiling<cfg["max_rounds"]:
                state["completed_ceiling"]=round_ceiling
                save_state(root,pid,state)
                return "slice_complete"
            state.update(stage="done",finished=True,stop_reason=(
                "all_targets_have_tests" if not remaining(root,task,cfg,parallel.store if parallel else None) else "rounds_or_target_budget"))
            save_state(root,pid,state)
            break
        if time.monotonic()>=deadline:
            return "deadline"
        if stage in ("samples","bootstrap","rag","structural","performance","random"):
            state.setdefault("auto_completed",[])
            if stage not in state["auto_completed"]:
                state["auto_completed"].append(stage)
        state["stage"]=stages[stages.index(stage)+1]
        save_state(root,pid,state)
        if parallel and stage in ("samples","bootstrap","rag","structural","performance"):
            parallel.sync()
        left=len(remaining(root,task,cfg,parallel.store if parallel else None))
        event(root,pid,"stage_end",stage=stage,remaining=left)
        notify(f"[{pid}] {stage}: complete; remaining {left}/{len(task.solutions)}")
    event(root,pid,"task_end",reason=state.get("stop_reason"),remaining=len(remaining(root,task,cfg,parallel.store if parallel else None)))
    return "complete"


def process_task(root,task,cfg,quota,request,deadline,notify,*,round_ceiling=None,auto_prepass=False,parallel=None,slice_deadline=None):
    if not cfg.get("parallel_search"):
        if not cfg.get("closed_contest"):
            return _process_task(root,task,cfg,quota,request,deadline,notify,round_ceiling=round_ceiling,
                                 auto_prepass=auto_prepass)
        state=read_state(root,task.id)
        start=time.monotonic()
        used=state.get("main_elapsed_s",0)
        end=min(deadline,start+max(0,cfg["task_seconds"]-used))
        def bounded(msgs,**kw):
            kw["_deadline"]=min(end,kw.get("_deadline",end))
            return request(msgs,**kw)
        result=_process_task(root,task,cfg,quota,bounded,end,notify,round_ceiling=round_ceiling,
                             auto_prepass=auto_prepass)
        state=read_state(root,task.id)
        state["main_elapsed_s"]=used+time.monotonic()-start
        if result=="deadline" and end<deadline:
            state.update(stage="done",finished=True,stop_reason="task_deadline")
            result="complete"
        save_state(root,task.id,state)
        return result
    from .parallel import ParallelTask
    parallel=parallel or ParallelTask(root,task,cfg,quota,notify)
    parallel.sync()
    start=time.monotonic()
    used=parallel.state.get("elapsed_s",0.0)
    before=len(parallel.remaining())
    end=min(deadline,start+max(0,cfg["task_seconds"]-used),
            slice_deadline if slice_deadline is not None else deadline)
    parallel.deadline=parallel.search_deadline(start,end)
    if not auto_prepass and parallel.deadline-start>15 and not read_state(root,task.id)["finished"]:
        parallel.state["finalized"]=False
    def bounded(msgs,**kw):
        kw["_deadline"]=min(kw.get("_deadline",parallel.deadline),parallel.deadline)
        return request(msgs,**kw)
    try:
        if not auto_prepass and parallel.deadline>time.monotonic():
            parallel.start_lane(bounded)
        result=_process_task(root,task,cfg,quota,bounded,parallel.deadline,notify,
                             round_ceiling=round_ceiling,auto_prepass=auto_prepass,parallel=parallel)
        state=read_state(root,task.id)
        if not auto_prepass and (state["finished"] or result in ("quota_exceeded","api_error","deadline")):
            # Extra adaptive search is allowed only after normal successful
            # completion, never after quota/API/deadline/interruption.
            parallel.tail(request=bounded if result=="complete" and
                          state.get("stop_reason") not in (("task_deadline",) if parallel.deep else ("task_budget","task_deadline")) else None)
            parallel.finalize(end)
            if not parallel.remaining():
                state=read_state(root,task.id)
                state.update(stage="done",finished=True,stop_reason="all_targets_have_tests")
                save_state(root,task.id,state)
            if parallel.api_error and result=="complete":
                result="api_error"
        if result=="deadline" and end<deadline:
            state=read_state(root,task.id)
            state.update(stage="done",finished=True,stop_reason="task_deadline")
            save_state(root,task.id,state)
            return "complete"
        return result
    finally:
        parallel.close_background()
        if auto_prepass:
            parallel.sync()
        elapsed=time.monotonic()-start
        parallel.state["elapsed_s"]=used+elapsed
        if not auto_prepass and cfg.get("adaptive_search",True):
            left=parallel.remaining()
            evidence=0
            for sid in left:
                for path in (root/"sessions"/"qwen"/sid/"state.json",
                             root/"sessions"/"qwen"/sid/"roles"/"quick"/"state.json"):
                    if path.exists() and json.loads(path.read_text()).get("pending_evidence"):
                        evidence+=1
                        break
            parallel.state["last_paid_slice"]={"closed":max(0,before-len(left)),
                "remaining":len(left),"seconds":round(elapsed,3),"pending_evidence":evidence}
        parallel.save()


def rows_from(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def session_folders(root,mode,sid):
    base=root/"sessions"/mode/sid
    return [base]+sorted((base/"roles").glob("*"))


def write_transcript(root,tasks,cfg):
    """Human-readable chronological excerpts; raw JSONL contains full records."""
    events=[]
    for pid in cfg["targets"]:
        for row in rows_from(root/"tasks"/pid/"background.jsonl"):
            events.append((row.get("at",0),f"Task {pid} | background | {row.get('family','error')}",
                           {k:v for k,v in row.items() if k!="at"}))
        for row in rows_from(root/"tasks"/pid/"triage-responses.jsonl"):
            events.append((row.get("at",0),f"Task {pid} | shared first look",
                           {k:v for k,v in row.items() if k not in ("at","reservation_id")}))
        for row in rows_from(root/"tasks"/pid/"setup-responses.jsonl"):
            events.append((row.get("at",0),f"Task {pid} | setup round {row.get('round')}",
                           {"usage":row.get("usage"),"response":row.get("response")}))
        for row in rows_from(root/"tasks"/pid/"factory-responses.jsonl"):
            events.append((row.get("at",0),f"Task {pid} | background factory {row.get('request')}",
                           {"usage":row.get("usage"),"response":row.get("response")}))
        for sol in tasks[pid].solutions:
            sid=sol["id"]
            for mode in ("manual","qwen"):
                for d in session_folders(root,mode,sid):
                    role=d.name if d.parent.name=="roles" else mode
                    for row in rows_from(d/"rounds.jsonl"):
                        events.append((row.get("at",0),f"{sid} | {role} | model round {row.get('round')}",
                                       {k:v for k,v in row.items() if k not in ("at","reservation_id","round")}))
                    for row in rows_from(d/"trace.jsonl"):
                        events.append((row.get("at",0),f"{sid} | {row.get('origin','manual')} | {row['tool']}",
                                       {k:v for k,v in row.items() if k not in ("at","origin","tool")}))
    for row in rows_from(root/"events.jsonl"):
        events.append((row.get("at",0),f"Task {row['task']} | controller | {row['event']}",
                       {k:v for k,v in row.items() if k not in ("at","task","event")}))
    lines=["# Benchmark timeline","","Chronological model responses, tools and controller decisions.",
           "Long values are shortened here. Full requests and responses are in the raw JSONL files.",""]
    for timestamp,title,value in sorted(events,key=lambda e:e[0]):
        text=json.dumps(value,ensure_ascii=False,indent=2)
        if len(text)>12000:
            text=text[:12000]+"\n[truncated; see raw JSONL]"
        # Use a fence longer than any run of backticks in generated source.
        import re
        fence=chr(96)*max(3,1+max((len(m.group()) for m in re.finditer(r"`+",text)),default=0))
        stamp=time.strftime("%Y-%m-%d %H:%M:%S",time.localtime(timestamp)) if timestamp else "unknown time"
        lines.extend([f"## {stamp} — {title}","",fence+"json",text,fence,""])
    from evaluation.storage import atomic_bytes
    atomic_bytes(root/"timeline.md",("\n".join(lines)+"\n").encode("utf-8"))


def method_attribution(records,solution_id,current_fingerprint):
    """First discoveries in journal order, not order of export selection."""
    def hit(row):
        return row.get("status")=="verified" and row.get("verdict") in SCORING
    rows=[row for row in records if row.get("solution_id")==solution_id]
    history=[row for row in rows if hit(row) and row.get("strategy")!="export_recheck"]
    first_historical=next(iter(history),None)
    current=[row for row in rows if row.get("fingerprint")==current_fingerprint]
    latest={row.get("input_hash"):row for row in current}
    surviving={key for key,row in latest.items()
               if row.get("strategy")=="export_recheck" and hit(row)}
    first_confirmed=next((row for row in history if row.get("input_hash") in surviving
                          and row.get("fingerprint")==current_fingerprint),None)
    return {
        "first_historical_hit_strategy":first_historical.get("strategy") if first_historical else None,
        "first_historical_hit_input_id":first_historical.get("input_hash") if first_historical else None,
        "first_confirmed_after_recheck_strategy":first_confirmed.get("strategy") if first_confirmed else None,
        "first_confirmed_after_recheck_input_id":first_confirmed.get("input_hash") if first_confirmed else None,
        "active_method_contribution":first_confirmed.get("strategy") if first_confirmed else None,
    }


def reverify_run(source_root,target_root,tasks):
    """Recheck old verified local inputs under the current judge in a new directory."""
    source_root=Path(source_root).expanduser().resolve()
    target_root=Path(target_root).expanduser().resolve()
    if not (source_root/"checks.jsonl").is_file():
        raise ValueError("source run must contain checks.jsonl")
    if target_root.exists():
        raise ValueError("reverification target must be a new, non-existing directory")
    try:
        target_root.relative_to(source_root)
    except ValueError:
        pass
    else:
        raise ValueError("reverification target must not be inside the source run")
    source_plan_version=None
    for name in ("benchmark-plan.json","plan.json"):
        path=source_root/name
        if path.is_file():
            plan=json.loads(path.read_text())
            if plan.get("kind") not in (None,"local"):
                raise ValueError("reverify only supports local source runs")
            source_plan_version=plan.get("version")
            break
    source=RunStore(source_root)
    latest={}
    for index,row in enumerate(source.records):
        key=(row.get("problem_id"),row.get("solution_id"),row.get("input_hash"))
        latest[key]=(index,row)
    selected=sorted(
        ((index,row) for index,row in latest.values()
         if row.get("status")=="verified" and row.get("verdict") in SCORING),
        key=lambda item:item[0])
    if not selected:
        raise ValueError("source run has no latest verified inputs to recheck")
    prepared=[]
    provenance=[]
    origins={}
    for row in source.records:
        if row.get("status")=="verified" and row.get("verdict") in SCORING and row.get("strategy")!="export_recheck":
            origins.setdefault((row["solution_id"],row["fingerprint"],row["input_hash"]),row.get("strategy"))
    for _,old in selected:
        pid=old["problem_id"]
        if pid not in tasks or old["solution_id"] not in {s["id"] for s in tasks[pid].solutions}:
            raise ValueError("source run contains a task/solution absent from the current dataset: "+old["solution_id"])
        try:
            stdin=source.read_input(pid,old["input_hash"])
        except (OSError,ValueError) as exc:
            provenance.append({"solution_id":old["solution_id"],"source_input_id":old["input_hash"],
                               "status":"unreadable","reason":type(exc).__name__})
            continue
        strategy=origins.get((old["solution_id"],old["fingerprint"],old["input_hash"]),
                             "reverify")
        prepared.append((dict(old,source_discovery_strategy=strategy),stdin))
    if not prepared:
        raise ValueError("source run has no readable verified inputs to recheck")
    target_root.mkdir(parents=True)
    target_store=RunStore(target_root)
    task_ids=sorted({old["problem_id"] for old,_ in prepared})
    for old,stdin in prepared:
        task=tasks[old["problem_id"]]
        solution=next(s for s in task.solutions if s["id"]==old["solution_id"])
        result=benchmark.check_group(task,stdin,target_store,solution_id=solution["id"],
                                     strategy=old["source_discovery_strategy"],fresh=True)[solution["id"]]
        current=target_store.lookup(task,solution,stdin)
        provenance.append({
            "problem_id":task.id,"solution_id":solution["id"],"source_input_id":old["input_hash"],
            "source_fingerprint":old.get("fingerprint"),"source_strategy":old["source_discovery_strategy"],
            "status":result.get("status"),"verdict":result.get("verdict"),
            "current_fingerprint":current.get("fingerprint") if current else task.fingerprint(solution),
            "current_input_id":current.get("input_hash") if current else old["input_hash"],
        })
    chosen={pid:tasks[pid] for pid in task_ids}
    exported=benchmark.export([tasks[pid] for pid in task_ids],target_store,
                              target_root/"submission.zip")
    write_json(target_root/"submission.report.json",exported)
    for row in provenance:
        if row.get("status")=="unreadable":
            continue
        pid=row["problem_id"]
        solution=next(sol for sol in tasks[pid].solutions if sol["id"]==row["solution_id"])
        final=target_store.cache.get((solution["id"],tasks[pid].fingerprint(solution),row["current_input_id"]),{})
        row["latest_status"]=final.get("status")
        row["export_confirmed"]=final.get("strategy")=="export_recheck" and final.get("status")=="verified"
    metadata={
        "mode":"explicit_reverification_only_no_resume",
        "source_run":str(source_root),"target_run":str(target_root),
        "current_dataset_fingerprint":fingerprint(chosen),
        "source_plan_version":source_plan_version,
        "source_inputs_considered":len(selected),
        "readable_inputs_rechecked":len(prepared),
        "recheck_results":dict(Counter(x.get("status","unreadable") for x in provenance)),
        "inputs":provenance,"export":exported,
        "note":"Old records were not relabeled. Current checks and export rechecks use the current sandbox/judge; source run is unchanged.",
    }
    write_json(target_root/"reverification.json",metadata)
    return metadata


def make_report(root,tasks,cfg,quota,stop):
    root=Path(root)
    store=RunStore(root)
    selected={pid:tasks[pid] for pid in cfg["targets"]}
    report={"stop_reason":stop,"kind":cfg["kind"],"config":cfg,
            "run_usage":quota.scoped_summary(scope_root(root)),"global_quota":quota.summary(),
            "benchmark_quota":quota.benchmark_summary(),
            "tasks":{},"tools":{}}
    if cfg.get("background_llm_percent"):
        report["background_factory_usage"]=quota.scoped_summary(scope_root(root)+":background")
    if cfg.get("run_input_budget"):
        u=report["run_usage"]
        report["run_budget_status"]={"input_limit":cfg["run_input_budget"],"output_limit":cfg["run_output_budget"],"input_left":max(0,cfg["run_input_budget"]-u["input"]),"output_left":max(0,cfg["run_output_budget"]-u["output"]),"legacy_combined_cap_applies":False}
    else:
        report["run_budget_status"]={"legacy_combined_cap_applies":True}
    if cfg.get("closed_contest"):
        from .contest_output import publish_best_effort
        report["best_effort"]=publish_best_effort(root,selected,store)
        bg_path=root/"contest-background.json"
        report["contest_background"]={
            "enabled":cfg["checker_workers"]==2,
            "usage":quota.scoped_summary(scope_root(root)+":background"),
            **(json.loads(bg_path.read_text(encoding="utf-8")) if bg_path.is_file() else {})}
    total=Counter()
    all_tools=Counter()
    all_methods=Counter()
    timeline=[]
    events=rows_from(root/"events.jsonl")
    for pid,task in selected.items():
        state=read_state(root,pid)
        records=[r for r in store.records if r["problem_id"]==pid]
        details={"state":state,"usage":quota.scoped_summary(scope_for(root,pid)),
                 "checks":len(records),"checks_by_strategy":dict(Counter(r["strategy"] for r in records)),
                 "checks_by_status":dict(Counter(r["status"] for r in records)),
                 "compile_failures":[sol["id"] for sol in task.solutions if store.compile_failure(task,sol)],
                 "solutions":{}}
        tools=Counter()
        active_method_contributions=Counter()
        for sol in task.solutions:
            sid=sol["id"]
            good=store.verified(task,sol)
            candidates=eligible_candidates(store,task,sol,latest_only=cfg.get("closed_contest",False))
            status="verified" if good else "candidate" if candidates else "unsolved"
            total[status]+=1
            r=(good or candidates or [{}])[0]
            attribution=method_attribution(records,sid,task.fingerprint(sol))
            solrow={"status":status,"verdict":r.get("verdict"),"input_id":r.get("input_hash"),
                    "input_bytes":r.get("input_bytes"),
                    "best_strategy":next((x.get("strategy") for x in records
                        if x["solution_id"]==sid and x.get("input_hash")==r.get("input_hash")
                        and x.get("fingerprint")==r.get("fingerprint")
                        and x.get("status")==status and x.get("strategy")!="export_recheck"),
                        r.get("strategy")),
                    **attribution,
                    "first_verified_strategy":attribution["first_historical_hit_strategy"],
                    "usage":quota.scoped_summary(scope_for(root,pid)+":solution:"+sid),
                    "quick_usage":quota.scoped_summary(scope_for(root,pid)+":solution:"+sid+":quick") if cfg.get("parallel_search") else {},
                    "checks":sum(x["solution_id"]==sid for x in records),"tools":{}}
            if cfg.get("closed_contest"):
                solrow["pending_review"]=[
                    {"input_id":row["input_hash"],"verdict":row.get("verdict"),
                     "strategy":row["strategy"],"evidence":row.get("evidence",{})}
                    for row in review_rows(store,task,sol)]
            st=Counter()
            for mode in ("manual","qwen"):
                for d in session_folders(root,mode,sid):
                    for tr in rows_from(d/"trace.jsonl"):
                        origin=tr.get("origin","manual")
                        k=origin+":"+tr["tool"]
                        st[k]+=1
                        result=tr.get("result",{})
                        timeline.append((tr.get("at",0),pid,sid,mode,tr.get("round",0),origin,tr["tool"],
                                         result.get("status"),result.get("checked"),tr.get("elapsed_s")))
                    if (d/"state.json").exists():
                        solrow[mode+("_"+d.name if d.parent.name=="roles" else "")+"_state"]=json.loads((d/"state.json").read_text())
            solrow["tools"]=dict(st)
            tools.update(st)
            if solrow["active_method_contribution"]:
                active_method_contributions[solrow["active_method_contribution"]]+=1
            details["solutions"][sid]=solrow
        parallel_path=folder(root,pid)/"parallel.json"
        if cfg.get("parallel_search") and parallel_path.exists():
            details["parallel"]=json.loads(parallel_path.read_text())
        if cfg.get("background_llm_percent"):
            details["background_factory_usage"]=quota.scoped_summary(scope_for(root,pid)+":background")
        setup_events=[e for e in events if e.get("task")==pid and e.get("event")=="install_generator"]
        if setup_events:
            tools["model:install_generator_attempt"]+=len(setup_events)
            tools["model:install_generator"]+=sum(e.get("result",{}).get("status")=="generator_installed" for e in setup_events)
        details["tools"]=dict(tools)
        details["method_contributions_after_recheck"]=dict(active_method_contributions)
        all_tools.update(tools)
        all_methods.update(active_method_contributions)
        report["tasks"][pid]=details
    report["score"]={k:total[k] for k in ("verified","candidate","unsolved")}
    report["method_contributions_after_recheck"]=dict(all_methods)
    report["score"]["total"]=sum(total.values())
    if cfg.get("closed_contest"):
        report["open_review_solutions"]=sum(
            bool(sol["pending_review"]) and sol["status"]!="verified"
            for task in report["tasks"].values() for sol in task["solutions"].values())
    report["tools"]=dict(all_tools)
    archives={}
    for filename in ("submission.report.json","submission.zip.report.json","candidates.zip.report.json"):
        path=root/filename
        if path.exists():
            data=json.loads(path.read_text(encoding="utf-8"))
            archives[filename]={k:v for k,v in data.items() if k in ("zip","count","verified","candidates","failed_rechecks")}
    report["archives"]=archives
    from . import benchmark_metrics
    audit=benchmark_metrics.build(root,selected,report,store,quota,scope_for,events)
    benchmark_metrics.write(root,audit,report)
    report["audit"]={"json":"audit.json","markdown":"audit.md",
                     "current_discovery_methods":audit["current_discovery_methods"],
                     "rag_contributions":audit["rag_contributions"],
                     "background_generator_authors":audit["background_generator_authors"]}
    write_json(root/"report.json",report)
    lines=["# Benchmark report","",
           f"Stop: {stop} | dataset: {cfg['kind']}",
           f"Verified: {total['verified']} / {sum(total.values())}; provisional: {total['candidate']}; unsolved: {total['unsolved']}",
           f"Qwen usage (this run, including reservations): {report['run_usage']['input']} input / {report['run_usage']['output']} output; {report['run_usage']['requests']} requests",
           (f"Explicit run caps: {cfg['run_input_budget']} input / {cfg['run_output_budget']} output; spending is scoped to this run"
            if cfg.get("run_input_budget") else f"All benchmark runs combined: {report['benchmark_quota']['total']} / {report['benchmark_quota']['limit']} tokens; left: {report['benchmark_quota']['left']}"),
           "", "[Compact audit](audit.md) · [Structured metrics](audit.json)",
           "", "## Tool usage","", "| Origin / tool | Calls |","|---|---:|"]
    if "best_effort" in report:
        attempts=report["best_effort"]
        lines[4:4]=[f"Best-effort archive: {attempts['count']}/{attempts['total']} search inputs, "
                    f"{attempts['verified']} verified."]
    if "background_factory_usage" in report:
        u=report["background_factory_usage"]
        lines[5:5]=[f"Background factory: {u['input']} input / {u['output']} output; {u['requests']} requests (cap {cfg['background_llm_percent']}% of configured budget)"]
    lines.extend(f"| {k} | {v} |" for k,v in sorted(all_tools.items()))
    for pid,d in report["tasks"].items():
        lines.extend(["",f"## Task {pid}","",
            f"Stage: {d['state']['stage']}; checks: {d['checks']}; input/output tokens: {d['usage']['input']}/{d['usage']['output']}",
            "", "| Solution | Result | Verdict | First historical hit | First confirmed after recheck | Best strategy | Output tokens | Checks |",
            "|---|---|---|---|---|---|---:|---:|"])
        for sid,r in d["solutions"].items():
            lines.append(f"| {sid} | {r['status']} | {r['verdict'] or '-'} | {r['first_historical_hit_strategy'] or '-'} | {r['first_confirmed_after_recheck_strategy'] or '-'} | {r['best_strategy'] or '-'} | {r['usage']['output']} | {r['checks']} |")
        lines.extend(["","Active method contributions after export recheck: "+
                      (", ".join(f"{k}={v}" for k,v in sorted(d["method_contributions_after_recheck"].items())) or "none"),
                      "Tool calls: "+(", ".join(f"{k}={v}" for k,v in sorted(d["tools"].items())) or "none"),
                      f"Preparation: tasks/{pid}/triage-requests.jsonl, triage-responses.jsonl, setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)"])
    lines.extend(["","## Tool log (all sessions)","",
                  "| Task | Solution | Session | Round | Origin | Tool | Status | Checked | Seconds |",
                  "|---|---|---|---:|---|---|---|---:|---:|"])
    lines.extend("| "+" | ".join("-" if x is None else str(x) for x in row[1:])+" |" for row in sorted(timeline,key=lambda r:r[0]))
    if cfg.get("closed_contest"):
        lines.extend(["","## Independent contest stress","",
                      json.dumps(report["contest_background"],ensure_ascii=False)])
    if archives:
        lines.extend(["","## Export results","",json.dumps(archives,ensure_ascii=False),""])
    lines.extend(["","## Raw logs","",
                  "[timeline.md](timeline.md): readable chronological model responses, tool calls and controller decisions.",
                  "events.jsonl: task stages and scheduler decisions.",
                  "sessions/qwen/<solution>/requests.jsonl: complete model requests.",
                  "sessions/qwen/<solution>/rounds.jsonl: raw model answers, usage, API errors.",
                  "sessions/{qwen,manual}/<solution>/trace.jsonl: tool arguments and bounded results.",
                  "sessions/{qwen,manual}/<solution>/rag-provenance.jsonl: automatic RAG source and target IDs.",
                  "sessions/{qwen,manual}/<solution>/rag-llm-provenance.jsonl: explicitly model-assisted source and target IDs.",
                  "sessions/{qwen,manual}/<solution>/raw-tools.jsonl: exact model tool arguments and full results.",
                  "tasks/<id>/rag-hints.json: bounded historical inputs offered to the model.",
                  "checks.jsonl: each judge result; corpus/<task>/<hash>.in: exact input.",
                  "A provisional candidate is not a verified countertest. No secrets are recorded by the runner."])
    from evaluation.storage import atomic_bytes
    atomic_bytes(root/"report.md",("\n".join(lines)+"\n").encode())
    write_transcript(root,tasks,cfg)
    return report


def execute(root,tasks,cfg,quota,*,wall_seconds=3600,chat=None,notify=print,
            checkpoint_candidates=False):
    root=Path(root)
    if cfg.get("version")!=2:
        raise ValueError("execution requires a version 2 plan; version-1 plans cannot be resumed by this executor")
    if cfg.get("run_input_budget") and quota.run_budget!=(
            scope_root(root),cfg["run_input_budget"],cfg["run_output_budget"]):
        raise ValueError("explicit run budget differs from the benchmark plan")
    old_plan=root/"benchmark-plan.json"
    if old_plan.is_file() and json.loads(old_plan.read_text()).get("version")!=2:
        raise ValueError("version-1 plan cannot be resumed by the version-2 executor; use the original commit for report/export or explicitly reverify into a new run directory")
    if cfg.get("rag"):
        from retrieval.rag import runtime_snapshot
        saved=cfg.get("retrieval_snapshot")
        if not saved or not saved.get("rag_available"):
            raise RuntimeError("RAG is enabled but unavailable in the saved plan; inspect preflight or explicitly create a new --no-rag run")
        current=runtime_snapshot(verify_embedding=True)
        if not current.get("rag_available"):
            raise RuntimeError("RAG is enabled but its lexical index is unavailable: "+str(current.get("lexical_reason")))
        if current.get("resume_fingerprint")!=saved.get("resume_fingerprint"):
            raise ValueError("RAG environment/index changed since planning; restore the recorded index or use a new run directory")
        if current.get("mode")!=saved.get("mode"):
            raise RuntimeError("RAG runtime mode differs from the saved plan; restore dependencies/index or use a new run directory")
    with run_lock(root):
        ledger=root/"quota-ledger.json"
        ledger_value={"path":str(quota.path.resolve())}
        if ledger.exists() and json.loads(ledger.read_text())!=ledger_value:
            raise ValueError("quota ledger changed; resume must use the original persistent quota file")
        plan=root/"benchmark-plan.json"
        if plan.exists():
            previous=json.loads(plan.read_text())
            if previous.get("version")!=2:
                raise ValueError("version-1 plan cannot be resumed by the version-2 executor; use the original commit for report/export or explicitly reverify into a new run directory")
            previous.setdefault("task_total",TASK_TOTAL_DEFAULT)
            if previous.get("retrieval_snapshot")!=cfg.get("retrieval_snapshot"):
                raise ValueError("RAG environment/index changed; restore the recorded index or use a new run directory")
            if previous!=cfg:
                raise ValueError("benchmark plan changed; use a new run directory")
        else:
            if any((root/x).exists() for x in ("plan.json","checks.jsonl","sessions","tasks")):
                raise ValueError("use a new independent benchmark directory")
            write_json(plan,cfg)
        if not ledger.exists():
            write_json(ledger,ledger_value)
        deadline=time.monotonic()+wall_seconds
        cooldown_path=root/"provider-cooldown.json"
        cooldown_until=(json.loads(cooldown_path.read_text())["retry_at"]
                        if cfg.get("closed_contest") and cooldown_path.exists() else 0.0)
        from threading import Lock
        cooldown_lock=Lock()
        def request(msgs,**kw):
            nonlocal cooldown_until
            request_deadline=min(deadline,kw.pop("_deadline",deadline))
            if cfg.get("json_mode",True):
                kw["response_format"]={"type":"json_object"}
            while cfg.get("closed_contest"):
                with cooldown_lock:
                    delay=cooldown_until-time.time()
                if delay<=0:
                    break
                if time.monotonic()+delay>=request_deadline:
                    raise TimeoutError("provider cooldown exceeds request deadline")
                time.sleep(delay)
            try:
                if chat is not None:
                    return chat(msgs,**kw)
                return model.chat(msgs,timeout=max(1,min(600 if model.provider()=="ollama" else 90,request_deadline-time.monotonic())),**kw)
            except Exception as exc:
                if cfg.get("closed_contest") and getattr(exc,"status_code",None)==429:
                    retry_at=error_info(exc).get("retry_at",time.time()+60)
                    with cooldown_lock:
                        cooldown_until=max(cooldown_until,retry_at)
                        write_json(cooldown_path,{"retry_at":cooldown_until})
                    event(root,"-","provider_rate_limited",retry_at=retry_at)
                raise
        controllers={}
        if cfg.get("parallel_search"):
            from .parallel import ParallelTask
            shared=RunStore(root)
            controllers={pid:ParallelTask(root,tasks[pid],cfg,quota,notify,store=shared) for pid in cfg["targets"]}
        live_store=None
        if cfg.get("closed_contest"):
            from .contest_output import ContestOutput, publish_best_effort
            chosen={pid:tasks[pid] for pid in cfg["targets"]}
            live_store=ContestOutput(root,chosen,include_candidates=checkpoint_candidates).store
            publish_best_effort(root,chosen,live_store)
        independent=None
        if live_store is not None and cfg["checker_workers"]==2:
            from .contest_background import ContestBackground
            independent=ContestBackground(root,tasks,cfg,quota,request,deadline,notify,store=live_store)
        def dispatch(pid,**options):
            if pid in controllers:
                options["parallel"]=controllers[pid]
            token=_contest_worker.set(independent) if independent else None
            store_token=_contest_store.set(live_store) if live_store else None
            started=time.monotonic()
            if cfg.get("closed_contest"):
                event(root,pid,"main_slice_started",auto=bool(options.get("auto_prepass")),
                      ceiling=options.get("round_ceiling"))
            try:
                while True:
                    with cooldown_lock:
                        prior_cooldown=cooldown_until
                    result=process_task(root,tasks[pid],cfg,quota,request,deadline,notify,**options)
                    with cooldown_lock:
                        delay=max(0,cooldown_until-time.time())
                        throttled=cooldown_until>prior_cooldown or delay>0
                    if result!="api_error" or not cfg.get("closed_contest") or not throttled:
                        return result
                    if time.monotonic()+delay>=deadline:
                        return "deadline"
                    notify(f"[{pid}] Qwen rate limit; retrying in {delay:.1f}s")
                    time.sleep(delay)
            finally:
                if token is not None:
                    _contest_worker.reset(token)
                if store_token is not None:
                    _contest_store.reset(store_token)
                if cfg.get("closed_contest"):
                    event(root,pid,"main_slice_finished",seconds=round(time.monotonic()-started,3),
                          auto=bool(options.get("auto_prepass")),ceiling=options.get("round_ceiling"))
        stop="complete"
        sequential=cfg.get("task_schedule","passes")=="sequential"
        entered=set()
        slice_limits={}
        def pending_task(pid):
            return not read_state(root,pid)["finished"] or not controllers[pid].state.get("finalized")
        try:
            if sequential:
                # Give each unfinished task one contiguous share of the remaining
                # wall budget. Existing task_seconds remains a hard upper bound.
                # Finishing early leaves more time for later tasks.
                for pid in cfg["targets"]:
                    if not pending_task(pid):
                        continue
                    now=time.monotonic()
                    if now>=deadline:
                        stop="deadline";break
                    left=sum(pending_task(x) for x in cfg["targets"] if x not in entered)
                    slice_end=now+(deadline-now)/max(1,left)
                    entered.add(pid)
                    slice_limits[pid]=slice_end
                    event(root,pid,"scheduler_task",mode="sequential",seconds=round(slice_end-now,3))
                    notify(f"Task {pid} (sequential, share {slice_end-now:.1f}s)")
                    result=dispatch(pid,slice_deadline=slice_end)
                    if result not in ("complete","slice_complete"):
                        stop=result;break
            else:
                # Cover every task with available free probes before any paid work.
                # Missing external judges stop here and are prepared in the paid pass.
                for pid in cfg["targets"]:
                    result=dispatch(pid,auto_prepass=True)
                    if result not in ("complete","prepass_complete"):
                        stop=result
                        break
                # A short pass over every task precedes any deeper paid search.
                # Each task retains its own state; resume reuses received rounds.
                ceilings=[cfg["first_rounds"]]+list(range(cfg["first_rounds"]+1,cfg["max_rounds"]+1))
                for ceiling in (ceilings if stop=="complete" else ()):
                    order=list(cfg["targets"])
                    if controllers and cfg.get("adaptive_search",True) and ceiling>cfg["first_rounds"]:
                        from .adaptive import task_priority
                        rank={pid:i for i,pid in enumerate(order)}
                        order.sort(key=lambda pid:task_priority(controllers[pid].state.get("last_paid_slice",{}),rank[pid]))
                    event(root,"-","scheduler_pass",ceiling=ceiling,order=order)
                    for pid in order:
                        if time.monotonic()>=deadline:
                            stop="deadline"
                            break
                        task_state=read_state(root,pid)
                        if task_state["finished"] or task_state.get("completed_ceiling",0)>=ceiling:
                            continue
                        notify(f"Task {pid} (round ceiling {ceiling})")
                        result=dispatch(pid,round_ceiling=ceiling)
                        if result not in ("complete","slice_complete"):
                            stop=result
                            break
                    # Full report scans all journals. Once per pass is enough;
                    # events/checks remain live after each tool and task.
                    report_start=time.monotonic()
                    make_report(root,tasks,cfg,quota,stop if stop!="complete" else "slice_complete")
                    event(root,"-","report_written",ceiling=ceiling,seconds=round(time.monotonic()-report_start,3))
                    if stop!="complete" or all(read_state(root,pid)["finished"] for pid in cfg["targets"]):
                        break
            if independent and stop=="complete":
                independent.finish(cfg["finalize_seconds"])
        except KeyboardInterrupt:
            stop="interrupted"
        except Exception as exc:
            if independent:
                independent.close()
            event(root,"-","runner_error",type=type(exc).__name__,reason=str(exc)[:400])
            make_report(root,tasks,cfg,quota,"runner_error")
            raise
        finally:
            if independent:
                independent.close()
        if controllers:
            for pid,ctx in controllers.items():
                if sequential and pid not in entered:
                    continue
                if not ctx.state.get("finalized"):
                    started=time.monotonic()
                    end=min(deadline,started+max(0,cfg["task_seconds"]-ctx.state["elapsed_s"]),
                            slice_limits.get(pid,deadline))
                    ctx.deadline=ctx.search_deadline(started,end)
                    ctx.sync()
                    if stop!="interrupted":
                        ctx.tail()
                    else:
                        end=started
                    ctx.finalize(end)
                    ctx.state["elapsed_s"]+=time.monotonic()-started
                    ctx.save()
        return make_report(root,tasks,cfg,quota,stop)


def cli(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="cmd",required=True)
    for name in ("plan","run","report","export","reverify"):
        a=sub.add_parser(name)
        a.add_argument("--run",required=True)
        a.add_argument("--manifest")
        a.add_argument("--trust-manifest-judge",action="store_true")
        if name=="reverify":
            a.add_argument("--source-run",required=True,
                           help="old local run whose historical verified inputs are to be rechecked")
        a.add_argument("--output-budget",type=int,default=200000)
        a.add_argument("--quota-file",help="existing persistent quota ledger; never change it to reset spent tokens")
        if name in ("plan","run"):
            a.add_argument("--run-input-budget",type=int,default=0,help="input token limit scoped to this run directory")
            a.add_argument("--run-output-budget",type=int,default=0,help="output token limit scoped to this run directory")
            a.add_argument("tasks",nargs="*")
            for key,default in DEFAULTS.items():
                if type(default) is int:
                    a.add_argument("--"+key.replace("_","-"),type=int,default=default)
            a.add_argument("--closed-contest",action="store_true",
                           help="use the external judge without requiring validators; add --checker-workers 2 for independent stress")
            a.add_argument("--smart-controller",action="store_true")
            a.add_argument("--legacy-validator",action="store_true",help="use the original generated Python validator setup instead of the declarative engine")
            a.add_argument("--structural-search",action="store_true")
            a.add_argument("--performance-search",action="store_true")
            a.add_argument("--no-rag",action="store_true")
            a.add_argument("--no-coverage",action="store_true")
            a.add_argument("--no-diagnostics",action="store_true",help="disable advisory sanitizer/Python analysis")
            a.add_argument("--text-protocol",action="store_true",help="disable API json_object mode; use a new run directory")
            a.add_argument("--compact-tools",action="store_true",help="experimental smaller model tool catalog; requires a new run")
            a.add_argument("--parallel-search",action="store_true",help="overlap background stress with Qwen roles; new run required")
            a.add_argument("--task-schedule",choices=("auto","sequential","passes"),default="auto",help="auto: sequential with parallel search, legacy global passes otherwise")
            a.add_argument("--strict-only",action="store_true",help="do not stop on provisional candidates")
            a.add_argument("--no-shared-triage",action="store_true",help="use separate initial requests instead of one shared first look")
            a.add_argument("--no-adaptive-search",action="store_true",help="disable adaptive generator/budget policy in parallel search")
            a.add_argument("--no-rag-guidance",action="store_true",help="keep free RAG replay but disable model-assisted historical hints")
        if name=="run":
            a.add_argument("--wall-seconds",type=int,default=3600)
            a.add_argument("--export",action="store_true")
        if name in ("run","export"):
            a.add_argument("--fresh-export",action="store_true",help="local only: explicitly recheck all verified inputs after search, outside search deadline")
            a.add_argument("--include-candidates",action="store_true",
                           help="write separate provisional candidates.zip, never merge into verified ZIP")
    a=p.parse_args(argv)
    root=Path(a.run)
    if getattr(a,"fresh_export",False) and a.manifest:
        p.error("--fresh-export is local only")
    tasks=task_map(a.manifest,a.trust_manifest_judge)
    if a.cmd=="reverify":
        if a.manifest:
            p.error("reverify currently supports local datasets only; external manifests require their original supplied judge")
        result=reverify_run(a.source_run,root,tasks)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return
    if a.cmd!="plan":
        saved_ledger=root/"quota-ledger.json"
        ledger_path=a.quota_file or (json.loads(saved_ledger.read_text())["path"] if saved_ledger.exists() else None)
        limits=(a.run_input_budget,a.run_output_budget) if a.cmd=="run" else (0,0)
        if a.cmd in ("report","export") and (root/"benchmark-plan.json").exists():
            stored=json.loads((root/"benchmark-plan.json").read_text())
            limits=(stored.get("run_input_budget",0),stored.get("run_output_budget",0))
        if any(limits) and not all(cap>0 for cap in limits):
            p.error("specify both explicit run budgets as positive integers")
        qopts={"output_limit":a.output_budget,"run_budget":(scope_root(root),*limits) if all(limits) else None}
        quota=Quota(ledger_path,**qopts) if ledger_path else Quota(**qopts)
    if a.cmd in ("plan","run"):
        opts={k:getattr(a,k) for k,v in DEFAULTS.items() if type(v) is int}
        opts.update(rag=not a.no_rag,coverage=not a.no_coverage,diagnostics=not a.no_diagnostics,
                    json_mode=not a.text_protocol,compact_tools=a.compact_tools,parallel_search=a.parallel_search,stop_on_candidate=not a.strict_only,shared_triage=not a.no_shared_triage,adaptive_search=not a.no_adaptive_search,rag_guidance=not a.no_rag_guidance,structural_search=a.structural_search,performance_search=a.performance_search,smart_controller=a.smart_controller,task_schedule=a.task_schedule)
        opts["constraint_validator"]=not a.legacy_validator
        if a.closed_contest:
            opts["closed_contest"]=True
        if a.run_input_budget or a.run_output_budget:
            if not (a.run_input_budget>0 and a.run_output_budget>0):
                p.error("specify both explicit run budgets as positive integers")
            opts.update(run_input_budget=a.run_input_budget,run_output_budget=a.run_output_budget)
        cfg=config_for(tasks,a.tasks,a.manifest,a.trust_manifest_judge,**opts)
        if a.cmd=="plan":
            print(json.dumps(cfg,ensure_ascii=False,indent=2))
            return
        if a.wall_seconds<1:
            p.error("wall-seconds must be positive")
        result=execute(root,tasks,cfg,quota,wall_seconds=a.wall_seconds,
                       checkpoint_candidates=a.include_candidates,notify=lambda x:print(x,flush=True))
        print("STOP:",result["stop_reason"],"SCORE:",result["score"],"REPORT:",root/"report.md",flush=True)
        if cfg.get("closed_contest"):
            print("BEST-EFFORT ZIP:",root/"best-effort.zip",flush=True)
            return  # All closed archives already checkpointed on this run.
        if not a.export:
            return
    else:
        cfg=json.loads((root/"benchmark-plan.json").read_text())
        if cfg.get("version")!=2:
            p.error("version-1 plan is not resumable/exportable with the version-2 CLI; use its original commit for export or run explicit reverify into a new directory")
        if cfg["dataset_fingerprint"]!=fingerprint({pid:tasks[pid] for pid in cfg["targets"]}) or cfg["kind"]!=("external" if a.manifest else "local"):
            p.error("saved report/export uses a different dataset or sandbox fingerprint; do not disable fingerprints: use the original commit for export or run 'benchmark reverify --source-run OLD --run NEW' to recheck inputs in a separate directory")
        if a.cmd=="report":
            with run_lock(root):
                previous=json.loads((root/"report.json").read_text()) if (root/"report.json").exists() else {}
                result=make_report(root,tasks,cfg,quota,previous.get("stop_reason","incomplete"))
            print(json.dumps({"score":result["score"],"tools":result["tools"],"usage":result["run_usage"]},indent=2))
            print(root/"report.md")
            return
    chosen={pid:tasks[pid] for pid in cfg["targets"]}
    print("VERIFIED ZIP:",export_run(root,chosen,cfg["kind"],fresh=a.fresh_export)["zip"])
    if a.include_candidates and cfg["kind"]=="external":
        print("CANDIDATES ZIP:",export_run(root,chosen,cfg["kind"],True)["zip"])
    with run_lock(root):
        previous=json.loads((root/"report.json").read_text()) if (root/"report.json").exists() else {}
        make_report(root,tasks,cfg,quota,previous.get("stop_reason","incomplete"))


if __name__=="__main__":
    cli()
