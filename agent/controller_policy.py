"""Conservative automatic tool routing; all discoveries require normal judge."""
import time
from .structural_search import source_hints
from .structured import mixed_neighbors


def compact_context(payload):
    """Keep exact problem/source and pending evidence; bound auxiliary state."""
    import json
    out=dict(payload)
    progress=dict(out.get("task_progress",{}))
    for key in ("sibling_search","first_look_feedback","prepass_checks_by_strategy"):
        val=progress.get(key)
        if val is not None and len(json.dumps(val,ensure_ascii=False))>800:
            if isinstance(val,list):progress[key]=val[:2]
            elif isinstance(val,dict):progress[key]={k:v for k,v in list(val.items())[:5] if len(json.dumps(v,ensure_ascii=False))<300}
            if len(json.dumps(progress.get(key),ensure_ascii=False))>800:progress.pop(key,None)
    if "task_progress" in out:out["task_progress"]=progress
    if not out.get("pending_evidence"):
        for key in ("strategy_memory","failed_hypotheses"):
            val=out.get(key)
            if isinstance(val,list):out[key]=val[-2:]
        if isinstance(out.get("rag_hints"),list):out["rag_hints"]=out["rag_hints"][:2]
    return out


def route(session,*,allow_coverage,allow_rag,deadline=None):
    """One bounded pass per target. Coverage novelty guides mutations, not scoring."""
    if session.state.get("auto_policy_done") or not session.available():return
    if deadline is not None and deadline-time.monotonic()<46:return
    session.state["auto_policy_done"]=True;session.save()
    hints=source_hints(session.problem["code"])
    session.state["static_routing_hints"]=hints;session.save()
    if "hash_or_modulo" in hints and session.math_hints:
        session.state["math_review_required"]=True;session.save()
    if not callable(session.task.judge.get("validator")):return
    fp=session.task.fingerprint(session.solution)
    rows=[r for r in reversed(session.store.records) if r.get("solution_id")==session.id and r.get("fingerprint")==fp and r.get("status")=="passed" and r.get("input_bytes",0)<=4096]
    ids=list(dict.fromkeys(r["input_hash"] for r in rows))[:3]
    if deadline is not None:
        ids=ids[:max(0,min(3,int((deadline-time.monotonic()-37)//9)))]
    if not ids:return
    if allow_coverage and "get_coverage" in session.tools and session.budget()["tests_left"]>=len(ids):
        cov=session.call("get_coverage",{"inputs":[{"input_id":i} for i in ids]},origin="auto")
        novel=sorted(cov.get("novelty",[]),key=lambda x:x.get("new_branches",0)*2+x.get("new_lines",0),reverse=True)
        if novel and (novel[0].get("new_branches",0) or novel[0].get("new_lines",0)) and session.available() and not session.solved and (deadline is None or deadline-time.monotonic()>10):
            seed=session.store.read_input(session.task.id,novel[0]["input_id"])
            validator=session.task.judge["validator"]
            candidates=mixed_neighbors(seed,lambda x: validator(x) and not session.store.lookup(session.task,session.solution,x),limit=4)
            if candidates:session.call("try_tests",{"inputs":[{"stdin":x} for x in candidates],"stop_on_hit":False},origin="auto")
    elif allow_rag and "search_examples" in session.tools and session.available() and not session.state.get("rag_hints_seen"):
        session.call("search_examples",{},origin="auto")


def finite_precheck(task,store,solution,stdin):
    """Local-only prescreen. Unknown and provisional results are not cached as passes."""
    previous=store.lookup(task,solution,stdin)
    if previous and previous.get("status") in ("passed","invalid"):
        return "duplicate"
    validator=task.judge.get("validator")
    if callable(validator) and not validator(stdin):
        return "invalid"
    return None
