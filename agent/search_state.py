"""Small bounded observation memory. Preparatory evidence is not a failed test."""
import hashlib
import json

MATH={"find_hash_collision","find_double_hash_collision","aggregate_examples"}
JUDGE={"try_test","try_tests","generate_and_test","stress_test","neighbor_search","rag_replay"}


def observation(tool,result):
    actual=result.get("last_tool",tool) if tool=="code_mode" else tool
    prepared=None
    if actual in MATH and (result.get("status")=="found" or result.get("verified_collision") or result.get("examples")):
        prepared={k:result[k] for k in ("strings","hashes","parameters","base","mod","examples") if k in result}
        if not prepared and result.get("artifact"):
            prepared=result["artifact"]
    if actual in ("diagnose","analyze_source"):
        reports=result.get("reports",[result])
        findings=[{"input_id":r.get("input_id"),"findings":r["findings"]} for r in reports if r.get("findings")]
        if findings:
            prepared=findings
    counts=result.get("counts") or {}
    tested=actual in JUDGE and (result.get("status") in ("passed","candidate","verified") or
                              any(counts.get(k,0) for k in ("passed","candidate","verified")))
    value={"tool":tool,"status":result.get("status"),"counts":counts,"tested":bool(tested)}
    if prepared:
        raw=json.dumps(prepared,ensure_ascii=True,sort_keys=True,separators=(",",":"))
        value["evidence_id"]=hashlib.sha256((actual+raw).encode()).hexdigest()
    return value


def record_round(state,outcomes):
    """Return controller feedback; never changes a judge verdict or token budget."""
    tested=any(o.get("tested") for o in outcomes)
    known=state.get("seen_preparations",[])
    fresh=[o for o in outcomes if o.get("evidence_id") and o["evidence_id"] not in known]
    if fresh and not tested:
        state["seen_preparations"]=(known+[o["evidence_id"] for o in fresh])[-8:]
        state["preparation_rounds"]=state.get("preparation_rounds",0)+1
        state["pending_evidence"]={"status":"prepared","tool":fresh[-1]["tool"],
                                   "evidence_id":fresh[-1]["evidence_id"]}
        # Credit at most two consecutive preparation rounds. Normal round,
        # call, deadline and token limits are unchanged even while preparing.
        if state["preparation_rounds"]<=2:
            state["stalled_rounds"]=0
        else:
            state["stalled_rounds"]=state.get("stalled_rounds",0)+1
        return "Evidence prepared, not yet a counterexample. Use the actual fragments/findings to construct valid stdin and check it with the ordinary judge. Avoid more preparation before checking."
    state["stalled_rounds"]=state.get("stalled_rounds",0)+1
    if tested:
        state.pop("pending_evidence",None)
        state["preparation_rounds"]=0
        failed=state.setdefault("failed_hypotheses",[])
        failed.append({"hypothesis":state.get("last_hypothesis",""),"status":"tested_no_hit",
                       "outcomes":[{k:o.get(k) for k in ("tool","status","counts")} for o in outcomes]})
        state["failed_hypotheses"]=failed[-4:]
        return "No counterexample confirmed on the checked inputs. Those inputs do not disprove the entire hypothesis. Change the input family or use a more specific hypothesis; avoid duplicates."
    if state.get("pending_evidence"):
        return "Prepared evidence still awaits ordinary judge verification. Read missing artifact data if needed, then test valid stdin. Repeating the same preparation is not progress."
    return "No new test evidence. Repair invalid tool arguments or generator code, or choose a concrete valid input family."


def procedures(problem,tools):
    """Load only relevant short procedures; no extra model call or skill engine."""
    selected={}
    if "diagnose" in tools:
        language=problem.get("language")
        if language=="cpp":
            selected["cpp_runtime"]="Use UBSan for arithmetic/undefined behavior and ASan for memory errors. Choose a valid input reaching the suspicious line; recheck ordinary execution."
        elif language=="python":
            selected["python_runtime"]="Use AST hints to choose a suspicious operation, then dev-mode traceback on valid input. Python dev-mode does not detect general logical errors."
    if MATH.intersection(tools):
        selected["math_fragments"]="Extract actual hash parameters, arithmetic, alphabet and allowed lengths. A verified_collision proves only hash equality; serialize complete valid stdin and ask the ordinary judge."
    if "stress_test" in tools:
        selected["shared_generator"]="Reuse the installed generator with new seeds before rewriting it. Mix small boundary/exhaustive families with valid large structures for complexity bugs."
    return selected
