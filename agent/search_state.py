"""Small bounded observation memory. Preparatory evidence is not a failed test."""
import hashlib
import json

MATH={"find_hash_collision","find_double_hash_collision","aggregate_examples",
      "math_operation","hashmap_attack","hash_preimage"}
JUDGE={"try_test","try_tests","generate_and_test","stress_test","neighbor_search","rag_replay"}


def observation(tool,result):
    actual=tool
    prepared=None
    if actual in MATH and (result.get("status")=="found" or result.get("verified_collision") or result.get("examples")):
        prepared={k:result[k] for k in ("strings","hashes","parameters","base","mod","examples") if k in result}
        if not prepared and result.get("artifact"):
            prepared=result["artifact"]
    if actual in {"math_operation","hashmap_attack","hash_preimage"} and result.get("status") in (
            "ok","found","no_inverse","no_solution","all_pairs"):
        # A successful bounded computation prepares evidence, not a judge hit.
        # Artifact identity is stable across compact feedback/history.
        if result.get("artifact"):
            prepared=result["artifact"]
        else:
            prepared={k:v for k,v in result.items() if k not in ("budget","next_action","advisory")}
    if actual in ("diagnose","analyze_source"):
        reports=result.get("reports",[result])
        findings=[{"input_id":r.get("input_id"),"findings":r["findings"]} for r in reports if r.get("findings")]
        if findings:
            prepared=findings
    counts=result.get("counts") or {}
    tested=actual in JUDGE and (result.get("status") in ("passed","candidate","verified") or
                              any(counts.get(k,0) for k in ("passed","candidate","verified")))
    # A rejected provisional validator is not evidence that the program ran.
    if ("valid" in counts and not counts["valid"] and counts.get("invalid",0)
            and not counts.get("unknown",0)):
        tested=False
    value={"tool":tool,"status":result.get("status"),"counts":counts,"tested":bool(tested)}
    if actual in JUDGE:
        value["check_attempt"]=True
        if result.get("error_type")=="AssertionError" and result.get("status")=="generator_error":
            value["generator_assertion_failed"]=True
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
        return "No failure confirmed on these inputs. They do not disprove the entire hypothesis. Change the input family or use a more specific hypothesis; avoid duplicates."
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
    if {"find_hash_collision","find_double_hash_collision","aggregate_examples","hash_preimage"}.intersection(tools):
        selected["math_fragments"]="Match actual encoding, hash parameters, alphabet and lengths. A mathematical match is not a judge verdict; serialize valid stdin."
    if "math_operation" in tools:
        selected["number_theory"]="Compute exact integer constraints; choose legal solutions from the returned progression. No_solution applies only to the supplied equation."
    if "hashmap_attack" in tools:
        selected["bucket_model"]="Use only the actual local container assumptions and legal key range. A fixed synthetic bucket collision does not establish real resizing behavior or CPU TLE."
    if "stress_test" in tools:
        selected["shared_generator"]="Reuse the installed generator with new seeds before rewriting it. Mix small boundary/exhaustive families with valid large structures for complexity bugs."
    return selected


def plan_feedback(state, outcomes):
    """Bounded textual comparison, not semantic trigger/complexity analysis.

    Never infer input dimensions from arbitrary stdin, and never award a verdict
    from model metadata. Remember only recent attempted checking families.
    """
    attempts=[o for o in outcomes if o.get("check_attempt")]
    if not attempts:
        return ""
    if not any(o.get("tested") for o in attempts):
        # A broken serializer/assertion has not tested this hypothesis/family.
        if any(o.get("generator_assertion_failed") for o in attempts):
            return "Generator assertion failed; its tests were not run. Repair the boundary or choose a legal trigger."
        if any(o.get("counts",{}).get("invalid") or o.get("status") in
               ("generator_error","invalid_tool_call","tool_error") for o in attempts):
            return "No valid program check established. Repair the complete stdin or generator while preserving the intended legal trigger and scale; do not replace boundary cases with tiny ones just to repair serialization."
        return ""
    plan=state.get("last_test_plan",{})
    hypothesis=state.get("last_hypothesis","")
    def norm(text):
        return " ".join(text.casefold().split()) if isinstance(text,str) else ""
    family=norm(plan.get("test_family",""))
    previous=state.get("recent_test_plans",[])
    repeated=False
    for row in previous:
        old=row.get("plan",{})
        same_hypothesis=bool(norm(hypothesis) and norm(hypothesis)==norm(row.get("hypothesis","")))
        same_trigger=all(norm(plan.get(k,"")) and norm(plan[k])==norm(old.get(k,""))
                         for k in ("fault_line","failure_type","trigger"))
        if (same_hypothesis or same_trigger) and (not family or family==norm(old.get("test_family",""))):
            repeated=True
            break
    state["recent_test_plans"]=(previous+[{"hypothesis":hypothesis,"plan":dict(plan)}])[-4:]
    notes=[]
    if any(o.get("generator_assertion_failed") for o in attempts):
        notes.append("Generator assertion failed; its tests were not run. Repair the boundary or choose a legal trigger.")
    if plan.get("failure_type")=="complexity" and any(o.get("tested") for o in attempts):
        notes.append("If only tiny cases were checked, next use legal boundary/large sizes and a worst-case structure.")
    if repeated:
        notes.append("Repeated hypothesis without a new test_family; change the input family or approach.")
    return " ".join(notes)


def _words(text):
    import re
    # Bounded deterministic comparison, not semantic proof of equivalence.
    return set(re.findall(r"[a-z0-9_]+",str(text).casefold()))-{
        "the","a","an","to","of","in","is","it","and","when","for","that","with",
        "may","can","could","incorrectly","algorithm","because","causing","this"}


def _similar(a,b):
    if not a or not b:
        return False
    if str(a).casefold().strip()==str(b).casefold().strip():
        return True
    aa,bb=_words(a),_words(b)
    return bool(len(aa & bb)>=4 and len(aa & bb)/max(len(aa),len(bb),1)>=0.65)


def remember_strategy(state,outcomes):
    """Bounded, persistent search memory. Misses are not proofs of correctness."""
    from collections import Counter
    plan=state.get("last_test_plan") or {}
    hypothesis=str(state.get("last_hypothesis",""))[:300]
    history=state.setdefault("strategy_history",[])
    counts=Counter()
    for o in outcomes:
        counts.update({k:v for k,v in (o.get("counts") or {}).items() if type(v) is int})
    tested=any(o.get("tested") for o in outcomes)
    prepared=any(o.get("evidence_id") for o in outcomes)
    status=("tested_no_hit" if tested else "prepared" if prepared else "no_valid_evidence")
    row={"hypothesis":hypothesis,"plan":{k:str(v)[:120] for k,v in plan.items()},
         "status":status,"attempts":1,"counts":{k:counts[k] for k in
         ("valid","invalid","duplicate","passed","verified","candidate") if counts[k]},
         "round":state.get("rounds",0)}
    match=None
    for old in reversed(history):
        op=old.get("plan",{})
        same_trigger=all(plan.get(k) and _similar(plan[k],op.get(k,"")) for k in
                         ("fault_line","failure_type","trigger"))
        fam,ofam=plan.get("test_family"),op.get("test_family")
        same_family=(not fam or not ofam or _similar(fam,ofam))
        if (_similar(hypothesis,old.get("hypothesis","")) or same_trigger) and same_family:
            match=old
            break
    if match is not None:
        row["attempts"]=match.get("attempts",1)+1
        merged=Counter(match.get("counts",{})); merged.update(row["counts"])
        row["counts"]=dict(merged)
        history.remove(match)
    history.append(row)
    state["strategy_history"]=history[-8:]
    if row["attempts"]>=2 and status!="prepared":
        state["strategy_change_required"]={"hypothesis":hypothesis,"attempts":row["attempts"],
            "status":status,"instruction":("Switch to a different suspected operation or genuinely new input family. Do not repeat this strategy without new evidence."
                if status=="tested_no_hit" else "No valid evidence yet. Repair the exact technical error once or use concrete try_tests instead of repeating the same broken strategy.")}
        return state["strategy_change_required"]["instruction"]
    state.pop("strategy_change_required",None)
    return ""


def strategy_context(state):
    result=[]
    for row in state.get("strategy_history",[])[-3:]:
        plan=row.get("plan",{})
        result.append({"hypothesis":row.get("hypothesis","")[:160],
            "plan":{k:str(plan[k])[:limit] for k,limit in
                    (("fault_line",48),("failure_type",24),("trigger",80),("test_family",80)) if k in plan},
            "status":row.get("status"),"attempts":row.get("attempts"),"counts":row.get("counts",{})})
    return result


def sibling_memory(root,task,sid,store,current_role='main'):
    from pathlib import Path
    from collections import defaultdict
    verified=defaultdict(list)
    summaries=[]
    for solution in task.solutions:
        other=solution["id"]
        hits=store.verified(task,solution)
        if other!=sid and hits:
            hit=hits[0]
            verified[hit["input_hash"]].append(other)
            continue
        base=Path(root)/"sessions"/"qwen"/other
        for role,path in (("main",base/"state.json"),("quick",base/"roles"/"quick"/"state.json")):
            if other==sid and role==current_role:
                continue
            try:
                state=json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                continue
            if state.get("rounds",0):
                h=state.get("strategy_history",[])
                summaries.append({"solution":other,"role":role,"rounds":state["rounds"],
                    "last_hypothesis":str(state.get("last_hypothesis",""))[:130],
                    "last_status":h[-1]["status"] if h else "unknown"})
    # Group shared hits; keep a compact view and give precedence to this
    # target's alternate-role history. Full evidence remains on disk.
    summaries.sort(key=lambda r:(r["solution"]!=sid,-r["rounds"],r["solution"],r["role"]))
    return {"verified_inputs":[{"input_id":k,"solutions":v} for k,v in list(verified.items())[:3]],
            "related_search":summaries[:3]}
