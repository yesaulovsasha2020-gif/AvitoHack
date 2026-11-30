"""Small model loop. JSON tool protocol works without native tool-call support."""
import json
from pathlib import Path
import time
from .session import TOOLS, dump, trace_append
from .quota import Quota, QuotaExceeded
from . import model
from .protocol import parse_action, contract, completion_content, test_plan
from .api_errors import error_info
from .feedback import compact_attempt, compact_result, compact_prompt_feedback, prompt_rows, MATH
from .search_state import observation,record_round,procedures,plan_feedback,remember_strategy,strategy_context

SYSTEM = Path(__file__).with_name("QWEN_PROMPT.txt").read_text(encoding="utf-8")

def messages(session,feedback=None,*,allow_rag=True,allow_coverage=True,allow_diagnostics=False):
    context=session.context()
    tools=dict(context["tools"])
    if not allow_rag:
        tools.pop("search_examples",None)
        tools.pop("rag_replay",None)
    if not allow_coverage:
        tools.pop("get_coverage",None)
    if not allow_diagnostics:
        tools.pop("diagnose",None)
        tools.pop("analyze_source",None)
    if getattr(session,"compact_tools",False):
        keep={"try_tests","generate_and_test","stress_help","stress_test","budget","get_artifact","history",
              "diagnose","analyze_source"} | MATH
        if getattr(session,"local_gpu",False):
            keep.add("install_judge")
        tools={k:v for k,v in tools.items() if k in keep}
    if hasattr(session,"benchmark_context"):
        for name in ("budget","neighbor_search","rag_replay","analyze_source","try_test"):
            tools.pop(name,None)
    pending=session.state.get("pending_evidence")
    if session.state.get("stalled_rounds",0)>=2 and not pending:
        tools.pop("try_test",None)
        tools.pop("run_solution",None)
    # Keep full problem/source but short recent feedback. No ever-growing
    # chat transcript; history is accessible via the history tool.
    benchmark=hasattr(session,"benchmark_context")
    key="recent_attempts" if benchmark else "recent"
    # Do not let history reads or failed tool calls evict untested evidence.
    rows=prompt_rows(session.trace(1000),2 if benchmark else 3,pending)
    recent=[compact_attempt(row) if benchmark else {"tool":row["tool"],
            "result":compact_result(row["tool"],row["result"])} for row in rows]
    content=dict(problem=context["problem"],tools=tools,budget=context["budget"],
                 output_contract=contract(tools),last_hypothesis=session.state.get("last_hypothesis",""))
    content[key]=recent
    if "judge" in context:
        content["judge"]=context["judge"]
    if context.get("math_hints"):
        content["math_hints"]=context["math_hints"]
    if "generate_and_test" in tools:
        from .stress_catalog import graph_hint
        hint=graph_hint(context["problem"]["statement"])
        if hint:
            content["stress_hint"]=hint
    if "stress_test" in tools:
        saved=session._saved_generator()
        if saved:
            content["reusable_generator"]={k:saved[0].get(k) for k in ("sha256","seed","size","checked_valid","supported_profiles")}
        if hasattr(session,"benchmark_generator"):
            from evaluation.dataset import digest
            content["installed_generator"]={"sha256":digest(session.benchmark_generator),
                "supported_profiles":getattr(session,"benchmark_generator_profiles",None)}
    if hasattr(session,"benchmark_context"):
        progress=dict(session.benchmark_context)
        hints=progress.pop("rag_hints",[])
        shared=progress.pop("rag_shared_first_look",False)
        if allow_rag and getattr(session,"rag_guidance_enabled",False) and hints:
            # One exposure per role/solution, or only on stagnation if a
            # shared first look already saw them. No extra API request.
            seen=session.state.get("rag_hints_seen",False)
            show=not seen and (not shared or session.state.get("stalled_rounds",0)>=2)
            if show:
                content["rag_hints"]=hints
                content["rag_guidance"]="Historical input format is advisory. Adapt the idea to this statement and code; include rag_source_id in try_tests/generate_and_test if actually used. Do not copy old outputs."
            if show or seen:
                for name in ("try_tests","generate_and_test","stress_test"):
                    if name in tools:
                        tools[name]+=" Optional rag_source_id: ID of a historical hint actually used."
                content["output_contract"]=contract(tools)
        content["task_progress"]=progress
    if session.state.get("strategy_history"):
        content["strategy_memory"]=strategy_context(session.state)
    else:
        content["failed_hypotheses"]=session.state.get("failed_hypotheses",[])[-2:]
    if session.state.get("strategy_change_required"):
        content["strategy_change_required"]=session.state["strategy_change_required"]
    if session.state.get("last_test_plan"):
        content["last_test_plan"]=session.state["last_test_plan"]
    selected=procedures(context["problem"],tools)
    if selected:
        content["search_procedures"]=selected
    if pending:
        content["pending_evidence"]=pending
    if session.state.get("stalled_rounds",0)>=2 and not pending:
        content["search_directive"]=(
            "Previous attempts confirmed no failure. Repair invalid input first; otherwise use generate_and_test. "
            "Write Python producing 16-64 diverse VALID cases or enumerate a bounded input family. "
            "Generate constrained instances by construction, and use large structured cases for slow algorithms.")
    if feedback:
        content["protocol_feedback"]=str(feedback)[:500]
    system=SYSTEM
    if getattr(session,"local_gpu",False):
        # Keep the complete problem/source, exact protocol, pending evidence
        # and latest concrete feedback. Remove expensive advisory layers.
        tools={k:v for k,v in tools.items() if k in
               {"try_tests","generate_and_test","install_judge","get_artifact","history"}}
        content["tools"]=tools
        content["output_contract"]=contract(tools)
        for key in ("strategy_memory","search_procedures","math_hints","stress_hint",
                    "last_test_plan","strategy_change_required","failed_hypotheses"):
            content.pop(key,None)
        progress=content.get("task_progress",{})
        compact={k:progress[k] for k in ("validator_contract","generator_policy",
                 "remaining_count","pending_contest_observations","prior_target_result") if k in progress}
        cpu=progress.get("cpu_progress",{})
        compact["cpu_progress"]={k:cpu[k] for k in ("remaining","validator_ready","specialized_active",
                 "specialized_issue","specialized_profiles","specialized_counts","queued") if k in cpu}
        compact["cpu_progress"]["mode_counts"]={k:{x:r.get(x,0) for x in ("checked","valid","invalid","duplicate")}
                 for k,r in cpu.get("modes",{}).items()}
        content["task_progress"]=compact
        content["budget"]={k:v for k,v in content["budget"].items() if k in ("tests_left","calls_left","seconds_left")}
        system=("You test programming-contest solutions against an independently supplied reference. "
                "Return exactly one JSON action using the supplied output_contract. Read the full statement "
                "and target source. Respect input constraints. Prefer one to three complete legal inputs "
                "for try_tests, or a short reusable generator using generate_and_test. A queued generator "
                "has not been checked; CPU workers run it independently. Do not repeat tested inputs or "
                "queued generators. Never invent expected outputs or replace supplied judge components. "
                "Only repair a provisional validator/checker when you can identify a concrete defect.")
    if getattr(session,"role",None)=="quick":
        system += "\nQuick-search role: propose a distinct boundary/structured family or a short parameterized generator. Use current results; avoid repeating tested families. If primary_solution_id matches your target, choose a complementary family. All offered tools remain available."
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
    if getattr(session,"closed_contest",False):
        system += (
            "\nStart with one small input that reaches a concrete bug in this source. "
            "Use one try_tests call with up to three complete new inputs. "
            "If a family is needed, write a short generator that varies a legal boundary. "
            "Continue proposing inputs if validator preparation failed. "
            "Check the input guarantees before interpreting unexpected output. "
            "Use install_judge only when it will resolve a concrete pending result.")
    def artifact_for(i, tool):
        # Persist the actual trace output, not a second, incomplete projection.
        return session._artifact(tool,rows[i]["result"])
    if getattr(session,"smart_controller",False):
        from .controller_policy import compact_context
        content=compact_context(content)
        if session.state.get("static_routing_hints"):
            content["static_routing_hints"]=session.state["static_routing_hints"]
        if session.state.get("math_review_required"):
            content["math_review"]="Check exact equality after hashing before proposing collisions. Use mathematical tools only with verified parameters."
        system+="\nReturn one short action, preferably one concrete try_tests call. Omit optional metadata unless useful. A generator returns complete stdin strings, never solves or reads stdin. Keep generator code short. Change hypothesis if no progress."
    payload=compact_prompt_feedback(content,artifact_for=artifact_for if hasattr(session,"_artifact") else None)
    if getattr(session,"smart_controller",False):
        from .controller_policy import bound_auxiliary
        payload=bound_auxiliary(payload)
    return [{"role":"system","content":system},{"role":"user","content":dump(payload)}]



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
        disabled.update(("search_examples","rag_replay"))
    if not allow_coverage:
        disabled.add("get_coverage")
    if not allow_diagnostics:
        disabled.update(("diagnose","analyze_source"))
    def done():
        return session.solved or (stop_on_candidate and getattr(session,"has_candidate",False))
    while (not done() and session.available() and not session.state["finished"]
           and session.state["rounds"]<max_rounds):
        if getattr(session,"stop_paid",lambda:False)():
            status="api_error"
            break
        if deadline is not None and time.monotonic()+getattr(session,"min_request_seconds",0)>=deadline:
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
        if getattr(session,"smart_controller",False):
            from .controller_policy import route
            route(session,allow_coverage=allow_coverage,allow_rag=allow_rag,deadline=deadline)
            if done():break
            if not session.available():
                status="budget_exceeded";break
        if hasattr(session,"benchmark_context") and hasattr(quota,"remaining"):
            session.benchmark_context["token_budgets"]=quota.remaining()
        if session.state.get("last_api_error",{}).get("retry_at",0)>time.time():
            status="api_error"
            break
        request=messages(session,feedback,allow_rag=allow_rag,allow_coverage=allow_coverage,allow_diagnostics=allow_diagnostics)
        payload=json.loads(request[1]["content"])
        offered_tools=set(payload["tools"])
        try:
            key,cap=quota.reserve(request,max_tokens)
        except QuotaExceeded:
            status="quota_exceeded"
            break
        session.state["api_requests"]=session.state.get("api_requests",0)+1
        if payload.get("rag_hints"):
            session.state["rag_hints_seen"]=True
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
            status="deadline" if deadline is not None and time.monotonic()>=deadline else "api_error"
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
        raw_content,finish_reason=completion_content(response)
        trace_append(session.state_path.parent/"rounds.jsonl",{
            "round":session.state["rounds"],"reservation_id":key,
            "usage": {"input":getattr(usage,"prompt_tokens",None),
                      "output":getattr(usage,"completion_tokens",None)},
            "response":raw_content if isinstance(raw_content,str) else None,
            "finish_reason":finish_reason})
        if hasattr(session,"live_log"):
            session.live_log(f"[{session.id}] Qwen tokens {getattr(usage,'prompt_tokens',None)}/{getattr(usage,'completion_tokens',None)}")
        if done():
            break
        if deadline is not None and time.monotonic()>=deadline:
            status="deadline"
            break
        try:
            if finish_reason=="length":
                raise ValueError("output token limit reached; return a shorter complete JSON action")
            action=parse_action(raw_content, recover=getattr(session,"smart_controller",False))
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
        session.state["last_test_plan"]=test_plan(action)
        if session.state["last_test_plan"]:
            trace_append(session.state_path.parent/"rounds.jsonl",{
                "round":next_round,"test_plan":session.state["last_test_plan"],"advisory":True})
        session.state.pop("protocol_feedback",None)
        if hasattr(session,"live_log"):
            session.live_log(f"[{session.id}] hypothesis: {session.state['last_hypothesis']}")
        session.save()
        if action.get("finish") is True:
            if getattr(session,"smart_controller",False) and not done():
                session.state["hypothesis_exhausted"]=session.state.get("hypothesis_exhausted",0)+1
                session.state["stalled_rounds"]=session.state.get("stalled_rounds",0)+1
                feedback="Previous hypothesis exhausted, not the task. Try a different legal family or a size boundary; provide an executable tool call."
                session.state["protocol_feedback"]=feedback
                session.save()
                continue
            session.state["finished"]=True
            session.save()
            break
        batch_used=False
        outcomes=[]
        for c in action["calls"]:
            if (c["tool"]=="try_test" and "try_test" not in offered_tools
                    and "try_tests" in offered_tools and set(c["args"]) in ({"stdin"},{"input_id"})):
                c={"tool":"try_tests","args":{"inputs":[c["args"]]}}
            if c["tool"] not in session.tools:
                feedback="Unknown tool name; select a tool from the provided list."
                continue
            if c["tool"] in disabled or c["tool"] not in offered_tools:
                feedback="Tool unavailable in this phase. After failed single tests use try_tests, generate_and_test or stress_test."
                continue
            from hashlib import sha256
            key=sha256(dump([c["tool"],c["args"]]).encode()).hexdigest()
            failures=session.state.setdefault("failed_tool_calls",{})
            if key in failures:
                result=dict(failures[key])
                feedback="Repeated identical broken generator call: "+str(result.get("reason","repair required"))[:220]
                trace_append(session.state_path.parent/"rounds.jsonl",{
                    "round":next_round,"repeated_failed_call":c["tool"],"reason":result.get("reason")})
            else:
                session.model_enabled_tools=offered_tools
                try:
                    result=session.call(c["tool"],c["args"],origin="model")
                finally:
                    del session.model_enabled_tools
                if c["tool"]=="generate_and_test" and result.get("status") in ("generator_error","invalid_tool_call") and (result.get("status")=="invalid_tool_call" or result.get("error_type") in
                            ("SyntaxError","TypeError","ValueError","NameError","UnboundLocalError","AssertionError","EOFError")):
                    failures[key]={k:result[k] for k in ("status","reason","error_type","line") if k in result}
                    session.state["failed_tool_calls"]=dict(list(failures.items())[-12:])
            outcomes.append(observation(c["tool"],result))
            if c["tool"] in ("generate_and_test","try_tests") and result.get("checked",0)>1:
                batch_used=True
            if done() or result["status"]=="budget_exceeded":
                break
        if not done() and not getattr(session,"adaptive_enabled",False):
            # No extra model call: a requested, fully accepted generator can be
            # retried at most twice with a new seed and an explicit legal size.
            for _ in range(2):
                if done() or (deadline is not None and deadline-time.monotonic()<8):
                    break
                replay=session.replay_generator()
                if replay is None:
                    break
                outcomes.append(observation("stress_test",replay))
                if replay.get("checked",0)>1:
                    batch_used=True
        if not done():
            if hasattr(session,"benchmark_context"):
                if outcomes:
                    feedback=" ".join(x for x in (feedback,record_round(session.state,outcomes)) if x)
                else:
                    session.state["stalled_rounds"]=session.state.get("stalled_rounds",0)+1
                if feedback:
                    session.state["protocol_feedback"]=feedback
            else:
                session.state.setdefault("failed_hypotheses",[]).append({
                    "hypothesis":session.state["last_hypothesis"],"outcomes":outcomes})
                session.state["failed_hypotheses"]=session.state["failed_hypotheses"][-4:]
                session.state["stalled_rounds"]=0 if batch_used else session.state.get("stalled_rounds",0)+1
            # Store a bounded summary across slices, including technical
            # failures. Never treat an unconfirmed hypothesis as refuted.
            strategy_note=remember_strategy(session.state,outcomes)
            if strategy_note:
                trace_append(session.state_path.parent/"rounds.jsonl",{
                    "round":next_round,"strategy_change_required":session.state.get("strategy_change_required",{})})
                feedback=" ".join(x for x in (strategy_note,feedback) if x)
            # The plan is advisory: no dispatch/validator/quota changes.
            note=plan_feedback(session.state,outcomes)
            if note:
                feedback=" ".join(x for x in (note,feedback) if x)
            if not hasattr(session,"benchmark_context") and any(o.get("tested") for o in outcomes):
                feedback="No failure confirmed on these inputs. They do not disprove the entire hypothesis. "+(feedback or "")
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
    if session.solved and status not in ("api_error","deadline"):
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
