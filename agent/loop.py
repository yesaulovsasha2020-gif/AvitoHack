"""Small model loop. JSON tool protocol works without native tool-call support."""
import json
from pathlib import Path
import time
from .session import TOOLS, dump, bounded, trace_append
from .quota import Quota, QuotaExceeded
from . import model
from .protocol import parse_action, contract
from .api_errors import error_info

SYSTEM = Path(__file__).with_name("QWEN_PROMPT.txt").read_text(encoding="utf-8")

def messages(session,feedback=None,*,allow_rag=True,allow_coverage=True,allow_diagnostics=False):
    context=session.context()
    tools=dict(context["tools"])
    if not allow_rag:
        tools.pop("search_examples",None)
        tools.pop("search_bugs",None)
        tools.pop("rag_replay",None)
    if not allow_coverage:
        tools.pop("get_coverage",None)
    if not allow_diagnostics:
        tools.pop("diagnose",None)
        tools.pop("analyze_source",None)
    if session.state.get("stalled_rounds",0)>=2:
        tools.pop("try_test",None)
        tools.pop("run_solution",None)
    # Keep full problem/source but short recent feedback. No ever-growing
    # chat transcript; history is accessible via the history tool.
    recent=[]
    for r in context["recent"][-3:]:
        recent.append({"tool":r["tool"],"result":bounded(r["result"],2800)})
    content=dict(problem=context["problem"],tools=tools,budget=context["budget"],
                 recent=recent,output_contract=contract(tools),last_hypothesis=session.state.get("last_hypothesis",""))
    if "judge" in context:
        content["judge"]=context["judge"]
    if hasattr(session,"benchmark_context"):
        content["task_progress"]=session.benchmark_context
        content["recent_attempts"]=[{"tool":r["tool"],"args":bounded(r.get("args") or {},500),
                                      "result":bounded(r["result"],900)} for r in session.trace(4)]
        # Avoid repeating complete tool results in the request.
        content.pop("recent",None)
    content["failed_hypotheses"]=session.state.get("failed_hypotheses",[])[-4:]
    if session.state.get("stalled_rounds",0)>=2:
        content["search_directive"]=(
            "Previous single-input attempts failed. Use generate_and_test now. "
            "Write Python producing 16-64 diverse VALID cases or enumerate a bounded input family. "
            "Generate constrained instances by construction, and use large structured cases for slow algorithms.")
    if feedback:
        content["protocol_feedback"]=str(feedback)[:500]
    system=SYSTEM
    if hasattr(session,"benchmark_context"):
        system += ("\nAnalyze the actual submitted code carefully before selecting a tool. "
                   "State a concrete faulty invariant or line and predict the failure. "
                   "The controller chooses the next unsolved submission. Task preparation "
                   "and shared automatic tests have already been attempted. Do not recreate "
                   "a provided reference or repeat completed searches. Focus on the current solution; "
                   "prefer systematic families, especially for complexity bugs. "
                   "Inspect arbitrary constants, commented-out checks, missing constraint checks, "
                   "integer division and loop bounds. Verify algebraic equivalence before blaming formulas. "
                   "Stay within every stated input bound. If a hypothesis fails, choose another suspicious line. "
                   "Keep hypotheses concise and return JSON immediately, with no prose before it.")
    if context["problem"].get("judge_mode")=="external":
        if hasattr(session,"benchmark_context") and "oracle" in context.get("judge",{}).get("supplied_components",[]):
            system += (
                "\nThe organizer's correct reference is already installed. Do NOT write a new "
                "oracle or attempt to change the supplied reference. If missing or incorrect, "
                "repair only the input validator or semantic checker with install_judge. "
                "Use tokens comparison only for unique outputs. Generated validation/checking "
                "is provisional; never claim an unreviewed candidate is verified.")
        else:
            system += (
                "\nExternal task: a trusted evaluator may be absent. Use install_judge to propose "
                "an isolated validator and independent oracle(s), and if necessary a semantic checker. "
                "Generated judge outputs are provisional evidence, not proof. For a unique-output "
                "problem you may propose tokens comparison. Prefer independently designed oracles "
                "that do not copy the target code. When you have a reproducible candidate with "
                "strong evidence, you may finish even if verified is impossible. Do not claim "
                "a candidate is verified. For multiple valid outputs use semantic checker.")
    return [{"role":"system","content":system},{"role":"user","content":dump(content)}]



def prime_diagnostics(session):
    """One bounded diagnostic pass per target, before its first model response."""
    if session.state.get("auto_diagnostics"):
        return
    session.state["auto_diagnostics"]=True
    session.save()
    if "analyze_source" in session.tools and session.available():
        session.call("analyze_source",{},origin="auto")
    if not session.available():
        return
    fp=session.task.fingerprint(session.solution)
    rows=[r for r in reversed(session.store.records) if r["solution_id"]==session.id
          and r["fingerprint"]==fp and r["status"]=="passed" and r["input_bytes"]<=4096]
    if rows:
        item={"input_id":rows[0]["input_hash"]}
    elif session.problem.get("judge_mode")=="external" and session.task.samples:
        item={"stdin":session.task.samples[0]["stdin"]}
    else:
        from evaluation.dataset import examples
        samples=examples(session.task)
        if not samples or len(samples[0].encode("utf-8"))>4096:
            return
        item={"stdin":samples[0]}
    session.call("diagnose",{"inputs":[item]},origin="auto")


def run_loop(session,*,quota=None,chat=None,max_rounds=10,max_tokens=1200,
             deadline=None,allow_rag=True,allow_coverage=True,stop_on_candidate=False,allow_diagnostics=False):
    """Run Qwen (or injected test backend) through exactly the manual tools."""
    quota=quota if quota is not None else Quota()
    chat=chat if chat is not None else model.chat
    feedback=session.state.get("protocol_feedback")
    status="not_found"
    flags={"allow_rag":allow_rag,"allow_coverage":allow_coverage}
    if allow_diagnostics:
        flags["allow_diagnostics"]=True
    if "experiment_flags" in session.state and session.state["experiment_flags"]!=flags:
        raise ValueError("experiment flags changed; choose another run directory")
    session.state["experiment_flags"]=flags
    session.save()
    disabled=set()
    if not allow_rag:
        disabled.update(("search_examples","search_bugs","rag_replay"))
    if not allow_coverage:
        disabled.add("get_coverage")
    if not allow_diagnostics:
        disabled.update(("diagnose","analyze_source"))
    def done():
        return session.solved or (stop_on_candidate and getattr(session,"has_candidate",False))
    while (not done() and session.available() and not session.state["finished"]
           and session.state["rounds"]<max_rounds):
        if deadline is not None and time.monotonic()>=deadline:
            status="deadline"
            break
        if allow_diagnostics:
            prime_diagnostics(session)
            if not session.available():
                status="budget_exceeded"
                break
            if deadline is not None and time.monotonic()>=deadline:
                status="deadline"
                break
        if hasattr(session,"benchmark_context") and hasattr(quota,"remaining"):
            session.benchmark_context["token_budgets"]=quota.remaining()
        if session.state.get("last_api_error",{}).get("retry_at",0)>time.time():
            status="api_error"
            break
        request=messages(session,feedback,allow_rag=allow_rag,allow_coverage=allow_coverage,allow_diagnostics=allow_diagnostics)
        offered_tools=set(json.loads(request[1]["content"])["tools"])
        try:
            key,cap=quota.reserve(request,max_tokens)
        except QuotaExceeded:
            status="quota_exceeded"
            break
        session.state["api_requests"]=session.state.get("api_requests",0)+1
        next_round=session.state["rounds"]+1
        session.save()
        if hasattr(session,"benchmark_context"):
            trace_append(session.state_path.parent/"requests.jsonl",{
                "round":next_round,"request":session.state["api_requests"],"reservation_id":key,"max_tokens":cap,
                "messages":request})
        if hasattr(session,"live_log"):
            session.live_log(f"[{session.id}] Qwen round {next_round} (max {cap} output tokens)")
        try:
            response=chat(request,max_tokens=cap,stream=False)
        except Exception as exc:
            quota.settle(key)
            status="api_error"
            session.state["last_api_error"]=error_info(exc)
            session.save()
            trace_append(session.state_path.parent/"rounds.jsonl",{
                "round":next_round,"request":session.state["api_requests"],"reservation_id":key,
                "api_error":session.state["last_api_error"]})
            break
        usage=getattr(response,"usage",None)
        quota.settle(key,usage)
        session.state["rounds"]=next_round
        session.state.pop("last_api_error",None)
        session.save()
        try:
            raw_content=response.choices[0].message.content
        except (AttributeError,IndexError):
            raw_content=None
        trace_append(session.state_path.parent/"rounds.jsonl",{
            "round":session.state["rounds"],"reservation_id":key,
            "usage": {"input":getattr(usage,"prompt_tokens",None),
                      "output":getattr(usage,"completion_tokens",None)},
            "response":raw_content[:40000] if isinstance(raw_content,str) else None})
        if hasattr(session,"live_log"):
            session.live_log(f"[{session.id}] Qwen tokens {getattr(usage,'prompt_tokens',None)}/{getattr(usage,'completion_tokens',None)}")
        finish_reason=getattr(response.choices[0],"finish_reason",None) if getattr(response,"choices",None) else None
        try:
            if finish_reason=="length":
                raise ValueError("output token limit reached; return a shorter complete JSON action")
            action=parse_action(raw_content)
        except (ValueError,TypeError,AttributeError,IndexError) as exc:
            feedback="Protocol error: "+str(exc)[:240]+". Use output_contract exactly; keep the next action short."
            if hasattr(session,"live_log"):
                session.live_log(f"[{session.id}] {feedback}")
            session.state["protocol_errors"]=session.state.get("protocol_errors",0)+1
            session.state["protocol_feedback"]=feedback
            if hasattr(session,"benchmark_context"):
                session.state["stalled_rounds"]=session.state.get("stalled_rounds",0)+1
            session.save()
            continue
        feedback=None
        if action.get("_protocol_repairs"):
            trace_append(session.state_path.parent/"rounds.jsonl",{
                "round":next_round,"protocol_repairs":action["_protocol_repairs"]})
        session.state["last_hypothesis"]=str(action.get("hypothesis",""))[:500]
        session.state.pop("protocol_feedback",None)
        if hasattr(session,"live_log"):
            session.live_log(f"[{session.id}] hypothesis: {session.state['last_hypothesis']}")
        session.save()
        if action.get("finish") is True:
            session.state["finished"]=True
            session.save()
            break
        batch_used=False
        outcomes=[]
        for c in action["calls"]:
            if c["tool"] not in session.tools:
                feedback="Unknown tool name; select a tool from the provided list."
                continue
            if c["tool"] in disabled or c["tool"] not in offered_tools:
                feedback="Tool unavailable in this phase. After failed single tests use try_tests, generate_and_test or stress_test."
                continue
            result=session.call(c["tool"],c["args"],origin="model")
            outcomes.append({"tool":c["tool"],"status":result["status"],"counts":result.get("counts")})
            if c["tool"] in ("generate_and_test","try_tests") and result.get("checked",0)>1:
                batch_used=True
            if done() or result["status"]=="budget_exceeded":
                break
        if not done():
            if hasattr(session,"benchmark_context"):
                failed=session.state.setdefault("failed_hypotheses",[])
                failed.append({"hypothesis":session.state["last_hypothesis"],"outcomes":outcomes})
                session.state["failed_hypotheses"]=failed[-4:]
                if outcomes:
                    feedback=("No counterexample confirmed. Change the hypothesis instead of repeating it. "
                              "Passed inputs only rule out those inputs. Invalid or duplicate inputs are not progress.")
                if feedback:
                    session.state["protocol_feedback"]=feedback
                session.state["stalled_rounds"]=session.state.get("stalled_rounds",0)+1
            else:
                session.state.setdefault("failed_hypotheses",[]).append({
                    "hypothesis":session.state["last_hypothesis"],"outcomes":outcomes})
                session.state["failed_hypotheses"]=session.state["failed_hypotheses"][-4:]
                session.state["stalled_rounds"]=0 if batch_used else session.state.get("stalled_rounds",0)+1
            if feedback:
                session.state["protocol_feedback"]=feedback
            external=session.problem.get("judge_mode")=="external"
            ready=not external or "validator" in session.task.supplied or "validator" in session.generated
            if (session.state["stalled_rounds"]>=2 and not session.state.get("auto_neighbors")
                and "neighbor_search" in session.tools and session.available() and ready):
                session.state["auto_neighbors"]=True
                session.save()
                session.call("neighbor_search",{"limit":24},origin="auto")
            if (not done() and session.state["stalled_rounds"]>=3
                and allow_rag and ready and not session.state.get("auto_rag_replay")
                and "rag_replay" in session.tools and session.available()):
                session.state["auto_rag_replay"]=True
                session.save()
                session.call("rag_replay",{"limit":12,"method":"adapted"},origin="auto")
            if (not done() and session.state["stalled_rounds"]>=3 and
                allow_rag and not session.state.get("auto_rag") and session.available()):
                session.state["auto_rag"]=True
                session.save()
                session.call("search_examples",{},origin="auto")
            if (not done() and session.state["stalled_rounds"]>=4 and
                allow_coverage and not session.state.get("auto_coverage") and session.available()):
                session.state["auto_coverage"]=True
                session.save()
                fp=session.task.fingerprint(session.solution)
                candidates=[r for r in reversed(session.store.records)
                            if r["solution_id"]==session.id and r["fingerprint"]==fp
                            and r["status"]=="passed" and r["input_bytes"]<=1024*1024]
                if candidates:
                    session.call("get_coverage",{"inputs":[{"input_id":candidates[0]["input_hash"]}]},origin="auto")
            session.save()
    if session.solved:
        status="verified"
    elif status=="not_found" and getattr(session,"has_candidate",False):
        status="candidate"
    elif status=="not_found" and hasattr(session,"benchmark_context") and session.state["finished"]:
        status="model_finished"
    elif status=="not_found" and hasattr(session,"benchmark_context") and session.available() and session.state["rounds"]>=max_rounds:
        status="round_slice_complete"
    elif status=="not_found" and (not session.available() or session.state["rounds"]>=max_rounds):
        status="budget_exceeded"
    return dict(solution_id=session.id,status=status,budget=session.budget(),
                quota=quota.summary())
