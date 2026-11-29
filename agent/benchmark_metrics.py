"""Automatic benchmark audit from actual persisted checks, quotas and traces.

Judge rows count per solution; background attempts count inputs. Tool elapsed
times can overlap model HTTP time. RAG source attribution is explicitly
declared by the model or recorded by automatic replay, never inferred.
"""
from collections import Counter, defaultdict
import json
from pathlib import Path

from evaluation.storage import SCORING, atomic_bytes
from .search_state import _similar


def rows(path):
    if not path.exists():return []
    result=[]
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row=json.loads(line)
            if isinstance(row,dict):result.append(row)
        except ValueError:
            continue
    return result


def _counter():
    return {"calls":0,"elapsed_s":0.0,"checked":0,"counts":Counter(),"statuses":Counter(),"errors":Counter()}


def _add_tool(data,tr):
    r=tr.get("result") or {}
    data["calls"]+=1
    data["elapsed_s"]+=tr.get("elapsed_s") or 0
    data["checked"]+=r.get("checked") or 0
    data["counts"].update({k:v for k,v in (r.get("counts") or {}).items() if type(v) is int})
    status=str(r.get("status","unknown"))
    data["statuses"][status]+=1
    if status in ("generator_error","tool_error","invalid_tool_call","unavailable","budget_exceeded"):
        label=str(r.get("error_type") or r.get("reason") or status)[:180]
        data["errors"][label]+=1


def _finish_tools(data):
    for entry in data.values():
        entry["elapsed_s"]=round(entry["elapsed_s"],3)
    return dict(data)


def _phase_usage(task_details,quota,scope):
    fields=("input","output","requests","uncertain")
    def sum_roles(key):
        return {k:sum(s.get(key,{}).get(k,0) for s in task_details["solutions"].values()) for k in fields}
    phases={"setup":quota.scoped_summary(scope+":setup"),"shared_triage":quota.scoped_summary(scope+":triage"),
            "main":sum_roles("usage"),"quick":sum_roles("quick_usage")}
    phases["unclassified"]={k:max(0,task_details["usage"].get(k,0)-sum(v.get(k,0) for v in phases.values())) for k in fields}
    return phases,quota.scoped_summary(scope+":adaptive") if "parallel" in task_details else {k:0 for k in fields}


def _time_by_stage(events):
    starts={}
    totals=Counter()
    for e in events:
        kind=e.get("event")
        if kind=="stage_start":
            starts[("stage",e.get("stage"))]=e.get("at",0)
        elif kind=="stage_end":
            key=("stage",e.get("stage"))
            if key in starts:totals[str(key[1])]+=max(0,e.get("at",0)-starts.pop(key))
        elif kind=="target_slice":
            starts[("target",e.get("solution"),e.get("ceiling"))]=e.get("at",0)
        elif kind=="target_result":
            key=("target",e.get("solution"),e.get("ceiling"))
            if key in starts:totals["targeted_slices"]+=max(0,e.get("at",0)-starts.pop(key))
        elif kind=="triage_start":
            starts[("triage",)]=e.get("at",0)
        elif kind in ("triage_end","triage_api_error","triage_invalid_response"):
            key=("triage",)
            if key in starts:totals["shared_triage"]+=max(0,e.get("at",0)-starts.pop(key))
    return {k:round(v,3) for k,v in totals.items()}


def _background(details):
    p=details.get("parallel",{})
    profiles=p.get("profiles",{})
    meta=p.get("source_meta",{})
    out={}
    for k,row in profiles.items():
        out[k[:12]]={"profile":k,"source":row.get("source"),"author":meta.get(row.get("source"),{}),
                      "counts":row.get("counts",{}),"steps":row.get("steps",0),
                      "hits":row.get("hits",[]),"stop_reason":row.get("stopped"),
                      "seconds":row.get("elapsed_s"),"raw_duplicates":row.get("raw_duplicates",0)}
    for source,entry in p.get("retired",{}).items():
        for k,row in entry.get("profiles",{}).items():
            out[k[:12]]={"profile":k,"source":source,"author":entry.get("meta",{}),
                          "counts":row.get("counts",{}),"steps":row.get("steps",0),
                          "hits":row.get("hits",[]),"stop_reason":row.get("stopped"),"retired":True,
                          "seconds":row.get("elapsed_s"),"raw_duplicates":row.get("raw_duplicates",0)}
    return {"attempted":p.get("attempted",0),"counts":p.get("counts",{}),
            "finite_attempted":p.get("finite_attempted"),"generator_errors":p.get("generator_errors",0),
            "refresh_requests":p.get("refresh_requests",0),"guided_requests":p.get("guided_requests",0),
            "profiles":out}


def _round_metrics(path):
    counts=Counter()
    seen=[]
    for row in rows(path):
        if row.get("repeated_failed_call"):counts["skipped_identical_broken_calls"]+=1
        if row.get("strategy_change_required"):counts["strategy_change_directives"]+=1
        if row.get("api_error"):counts["api_errors"]+=1
        raw=row.get("response")
        if not isinstance(raw,str):continue
        counts["responses"]+=1
        if row.get("finish_reason")=="length":counts["truncated_responses"]+=1
        try:value=json.loads(raw)
        except ValueError:continue
        if not isinstance(value,dict):continue
        h=value.get("hypothesis")
        if not isinstance(h,str) or not h.strip():continue
        family=str(value.get("test_family",""))
        counts["hypotheses"]+=1
        if any(_similar(h,old) and (not family or not old_family or _similar(family,old_family)) for old,old_family in seen):
            counts["repeated_hypotheses_heuristic"]+=1
        seen.append((h,family))
    return counts


def _hit_method(row,auto_rag,llm_rag,background):
    method=row.get("strategy","unknown")
    key=row["input_hash"]
    author={}
    role="unknown"
    if method.startswith("auto:"):
        role="automatic"
    elif method.startswith("model:targeted_quick:"):
        role="quick"
    elif method.startswith("model:targeted:"):
        role="main"
    elif method.startswith("model:triage:"):
        role="shared_triage"
    elif method.startswith("model:setup:"):
        role="setup"
    if ":background:" in method:
        label=method.split(":background:",1)[1].split(":",1)[0]
        author=background["profiles"].get(label,{}).get("author",{})
        role="background"
    evidence=None
    rag_kind=None
    if method.endswith(":rag_llm"):
        evidence=llm_rag.get((key,method)) or llm_rag.get((key,None))
        rag_kind=(evidence or {}).get("kind","llm_tagged")
    elif "rag_replay" in method:
        evidence=auto_rag.get(key)
        rag_kind=(evidence or {}).get("kind","automatic_unspecified")
        if rag_kind in ("direct","adapted","mutated"):rag_kind="automatic_"+rag_kind
    return {"method":method,"role":role,"generator_author":author or None,"rag_kind":rag_kind,
            "rag_source":({k:evidence.get(k) for k in ("source_id","source_task","source_title","hack_id",
                                                       "source_input_id","target_input_id","kind","source_type","source_verdict") if k in evidence}
                          if evidence else None)}


def probe_funnel(records, rag_ids, background_rows, bootstrap_ids=()):
    """Distinct exact inputs per method. Execution requires a recorded runner result."""
    proposed = {"rag": set(rag_ids), "bootstrap": set(bootstrap_ids), "stress": set()}
    for batch in background_rows:
        proposed["stress"].update(batch.get("inputs", []))
    judged = {name: {} for name in proposed}
    for row in records:
        strategy = row.get("strategy", "")
        if not strategy.startswith("auto:"):
            continue
        if ":background:" in strategy:
            name = "stress"
        elif strategy.endswith(":rag_replay"):
            name = "rag"
        elif ":bootstrap:" in strategy:
            name = "bootstrap"
        else:
            continue
        key = row["input_hash"]
        proposed[name].add(key)
        judged[name][key, row["solution_id"]] = row

    funnel = {}
    for name, latest in judged.items():
        valid, executed, confirmed = set(), set(), set()
        for (key, sid), row in latest.items():
            evidence = row.get("evidence", {})
            if evidence.get("validity") in ("trusted_validator", "official_sample", "provisional_validator"):
                valid.add(key)
            if (row.get("execution") or {}).get("status"):
                executed.add(key)
            if row.get("status") == "verified" and row.get("verdict") in SCORING:
                confirmed.add(sid)
        funnel[name] = dict(observed_inputs=len(proposed[name]), accepted_inputs=len(valid),
                            executed_inputs=len(executed), verified_solutions=len(confirmed))
    return funnel


def build(root,tasks,report,store,quota,scope_for,events):
    root=Path(root)
    result={"version":1,"tasks":{},"tools":{},"current_discovery_methods":{},
            "current_discovery_roles":{},"rag_contributions":{},"background_generator_authors":{},
            "round_metrics":{},"usage_by_phase":{}}
    tools=defaultdict(_counter)
    all_methods=Counter();all_roles=Counter();all_rag=Counter();all_authors=Counter()
    all_rounds=Counter();phase_total=defaultdict(Counter)
    task_events=defaultdict(list)
    for e in events:task_events[e.get("task")].append(e)
    wall=[e["at"] for e in events if type(e.get("at")) in (float,int)]
    result["observed_wall_seconds"]=round(max(wall)-min(wall),3) if wall else None
    result["report_seconds"]=round(sum(e.get("seconds",0) for e in events if e.get("event")=="report_written"),3)
    records_by_task=defaultdict(list)
    for row in store.records:records_by_task[row.get("problem_id")].append(row)
    for pid,details in report["tasks"].items():
        task=tasks[pid];recs=records_by_task[pid]
        phases,extra=_phase_usage(details,quota,scope_for(root,pid))
        for phase,v in phases.items():phase_total[phase].update(v)
        bg=_background(details)
        local_tools=defaultdict(_counter)
        auto_rag={};llm_rag={};round_metrics=Counter();calls_by_role=Counter()
        bootstrap_ids=set()
        for sol in task.solutions:
            sid=sol["id"]
            for mode in ("qwen","manual"):
                base=root/"sessions"/mode/sid
                for d in [base]+sorted((base/"roles").glob("*")):
                    role="quick" if d.parent.name=="roles" else "main" if mode=="qwen" else "manual"
                    for tr in rows(d/"trace.jsonl"):
                        name=str(tr.get("tool","unknown"))
                        origin=str(tr.get("origin","manual"))
                        key=origin+":"+role+":"+name
                        _add_tool(local_tools[key],tr);_add_tool(tools[key],tr)
                    for batch in rows(d/"bootstrap-proposals.jsonl"):
                        bootstrap_ids.update(batch["inputs"])
                    for x in rows(d/"rag-provenance.jsonl"):
                        if x.get("target_input_id"):auto_rag.setdefault(x["target_input_id"],x)
                    for x in rows(d/"rag-llm-provenance.jsonl"):
                        if x.get("target_input_id"):
                            llm_rag.setdefault((x["target_input_id"],x.get("strategy")),x)
                            llm_rag.setdefault((x["target_input_id"],None),x)
                    if mode=="qwen":
                        counts=_round_metrics(d/"rounds.jsonl")
                        st=details["solutions"][sid].get("qwen_quick_state" if role=="quick" else "qwen_state",{})
                        counts["protocol_errors"]+=st.get("protocol_errors",0)
                        round_metrics.update(counts)
                        calls_by_role[role]+=st.get("api_requests",0)
        hints_path=root/"tasks"/pid/"rag-hints.json"
        hints={}
        if hints_path.exists():
            try:hints=json.loads(hints_path.read_text())
            except ValueError:pass
        hits=[];methods=Counter();roles=Counter();rag=Counter();authors=Counter()
        for sol in task.solutions:
            sid=sol["id"];fp=task.fingerprint(sol)
            surviving={r["input_hash"] for r in store.verified(task,sol)}
            if not surviving:continue
            # First actual discovery whose input still survives under the
            # current fingerprint; export attribution remains separate.
            row=next((x for x in recs if x["solution_id"]==sid and x.get("fingerprint")==fp
                      and x.get("input_hash") in surviving and x.get("status")=="verified"
                      and x.get("verdict") in SCORING and x.get("strategy")!="export_recheck"),None)
            if row is None:
                row=next((x for x in recs if x["solution_id"]==sid and x.get("fingerprint")==fp
                          and x.get("input_hash") in surviving and x.get("status")=="verified"
                          and x.get("verdict") in SCORING),None)
            if row is None:continue
            a=_hit_method(row,auto_rag,llm_rag,bg)
            a.update(solution=sid,input_id=row["input_hash"],verdict=row.get("verdict"),
                     export_confirmed=store.cache.get((sid,fp,row["input_hash"]),{}).get("strategy")=="export_recheck")
            hits.append(a);methods[a["method"]]+=1;roles[a["role"]]+=1
            if a["rag_kind"]:rag[a["rag_kind"]]+=1
            if a["role"]=="background":authors[(a["generator_author"] or {}).get("role","unattributed")]+=1
        all_methods.update(methods);all_roles.update(roles);all_rag.update(rag);all_authors.update(authors)
        all_rounds.update(round_metrics)
        setup_events=[e for e in task_events[pid] if e.get("event")=="install_generator"]
        result["tasks"][pid]={
            "stop_reason":details["state"].get("stop_reason"),"checks":len(recs),
            "unique_inputs":len({r.get("input_hash") for r in recs}),
            "stage_seconds":_time_by_stage(task_events[pid]),
            "probe_funnel":probe_funnel(recs,auto_rag,rows(root/"tasks"/pid/"background.jsonl"),bootstrap_ids),
            "task_elapsed_seconds":details.get("parallel",{}).get("elapsed_s"),
            "usage_by_phase":phases,"adaptive_usage_subset":extra,
            "tools":_finish_tools(local_tools),"round_metrics":dict(round_metrics),
            "setup_attempts":len(setup_events),
            "setup_installed":sum(e.get("result",{}).get("status")=="generator_installed" for e in setup_events),
            "rag_hints":{"status":hints.get("status","not_prepared"),"count":len(hints.get("hints",[])),
                         "source_ids":[x["source_id"] for x in hints.get("hints",[])]},
            "rag_proposals":{"automatic":len(auto_rag),"llm_tagged":len({k[0] for k in llm_rag})},
            "current_discoveries":hits,"methods":dict(methods),"roles":dict(roles),"rag_contributions":dict(rag),
            "background_generator_authors":dict(authors),"background":bg}
    result.update(tools=_finish_tools(tools),current_discovery_methods=dict(all_methods),
                  current_discovery_roles=dict(all_roles),rag_contributions=dict(all_rag),
                  background_generator_authors=dict(all_authors),round_metrics=dict(all_rounds),
                  usage_by_phase={k:dict(v) for k,v in phase_total.items()},
                  checks=len([r for r in store.records if r.get("problem_id") in report["tasks"]]),
                  unique_task_inputs=len({(r.get("problem_id"),r.get("input_hash")) for r in store.records if r.get("problem_id") in report["tasks"]}))
    return result


def write(root,audit,report):
    root=Path(root)
    atomic_bytes(root/"audit.json",(json.dumps(audit,ensure_ascii=False,indent=2)+"\n").encode())
    score=report["score"]
    lines=["# Benchmark audit","",f"Verified: {score['verified']}/{score['total']} | Stop: {report['stop_reason']}",
           f"Checks: {audit['checks']} | Unique task inputs: {audit['unique_task_inputs']}",
           f"Observed wall seconds: {audit['observed_wall_seconds']} | Completed report work: {audit['report_seconds']} s",
           "", "## Token usage (ledger, including uncertain reservations)","",
           "| Phase | Requests | Input | Output | Uncertain |","|---|---:|---:|---:|---:|"]
    for phase,v in audit["usage_by_phase"].items():
        lines.append(f"| {phase} | {v['requests']} | {v['input']} | {v['output']} | {v['uncertain']} |")
    lines+=["","Adaptive usage is a subset of quick usage, not extra tokens.",
            "", "## Current verified discovery attribution",""]
    for label,key in [("Mechanisms","current_discovery_methods"),("Roles","current_discovery_roles"),
                      ("RAG variants","rag_contributions"),("Background generator authors","background_generator_authors")]:
        lines.append(label+": "+(", ".join(f"{k}={v}" for k,v in sorted(audit[key].items())) or "none"))
    lines+=["","## Tasks","",
            "| Task | Verified | Input | Output | Checks | Unique inputs | Background attempts | Stop |",
            "|---|---:|---:|---:|---:|---:|---:|---|"]
    for pid,d in audit["tasks"].items():
        usage=report["tasks"][pid]["usage"]
        lines.append(f"| {pid} | {len(d['current_discoveries'])} | {usage['input']} | {usage['output']} | {d['checks']} | {d['unique_inputs']} | {d['background']['attempted']} | {d['stop_reason'] or '-'} |")
    lines += ["", "## Automatic search on external tasks", "",
              "| Task | Method | Observed inputs | Accepted inputs (incl. provisional) | Executed inputs | Verified solutions seen by method |",
              "|---|---|---:|---:|---:|---:|"]
    for pid, task in audit["tasks"].items():
        for method, counts in task["probe_funnel"].items():
            lines.append(f"| {pid} | {method} | {counts['observed_inputs']} | {counts['accepted_inputs']} | {counts['executed_inputs']} | {counts['verified_solutions']} |")
    lines += ["", "Distinct input hashes from stored checks, RAG provenance and stress batches. "
              "Unlogged proposals are excluded. Execution can precede validation. Final export is reported separately."]
    lines+=["","## Tool efficiency","",
            "| Origin / role / tool | Calls | Seconds | Checked inputs | Errors / unavailable |",
            "|---|---:|---:|---:|---:|"]
    for name,d in sorted(audit["tools"].items(),key=lambda x:-x[1]["elapsed_s"]):
        lines.append(f"| {name} | {d['calls']} | {d['elapsed_s']:.3f} | {d['checked']} | {sum(d['errors'].values())} |")
    lines+=["","## Search discipline","",", ".join(f"{k}={v}" for k,v in sorted(audit["round_metrics"].items())) or "none",
            "", "## Interpretation","",
            "Check rows are per solution; background attempts and tool checked inputs are separate counts. "
            "Elapsed tool time may overlap HTTP time. Stage seconds are matched event intervals, not a proof of idle time. "
            "Hypothesis repetition is a textual heuristic, not semantic proof. RAG-assisted inputs are explicitly source-tagged by the model; untagged inspiration is not attributed. "
            "Current discovery attribution uses surviving verified inputs, not necessarily the exported selection; report.json retains separate export-rechecked attribution.",
            "", "Full per-task stats, source provenance, generator author, stop reasons and errors: audit.json.",
            "Raw exact model tool arguments/results: raw-tools.jsonl in each session. Automatic input bytes remain in corpus and background logs."]
    atomic_bytes(root/"audit.md",("\n".join(lines)+"\n").encode())
