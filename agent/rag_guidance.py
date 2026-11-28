"""Bounded model-assisted RAG hints; no new model requests and no judge changes."""
import json
import re
from pathlib import Path

from evaluation.dataset import digest, examples
from evaluation.storage import atomic_bytes
from .session import dump, trace_append

MAX_HINTS=3
MAX_INPUT_CHARS=560
MAX_PROMPT_CHARS=2100
MIN_STRUCTURE_SCORE=0.35


def _kind(token):
    if re.fullmatch(r"[+-]?[0-9]+",token):return "int"
    if re.fullmatch(r"[+-]?(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?",token):return "float"
    return "word"


def layout(text):
    rows=[r.split() for r in text.splitlines() if r.strip()]
    if not rows:return None
    head=rows[0]
    widths=[len(r) for r in rows[1:]]
    kinds=tuple(sorted({_kind(x) for r in rows for x in r}))
    count_fields=[]
    for i,x in enumerate(head[:3]):
        if not x.isdigit() or len(x)>6:continue
        n=int(x)
        if n>0 and n==len(rows)-1:
            count_fields.append((i,"rows"))
        if widths and n>0 and all(w==n for w in widths):
            count_fields.append((i,"width"))
    return {"header_width":len(head),"header_types":tuple(_kind(x) for x in head[:12]),
            "body_widths":tuple(sorted(set(widths)))[:8],"types":kinds,
            "count_fields":tuple(count_fields),"single_line":len(rows)==1}


def similarity(a,b):
    if not a or not b:return 0.0
    return (0.25*(a["header_width"]==b["header_width"])+
            0.15*(a["header_types"]==b["header_types"])+
            0.2*(a["body_widths"]==b["body_widths"])+
            0.15*(a["types"]==b["types"])+
            0.1*(a["single_line"]==b["single_line"])+
            0.15*bool(set(a["count_fields"])&set(b["count_fields"])))


def choose(records,ranked,samples):
    """Select complete inputs by semantic retrieval rank AND sample structure.

    A layout match is only a hint, never a validator. Preserve the exact
    historical input and avoid passing old expected outputs to the model.
    """
    refs=[layout(s) for s in samples if s and len(s)<=16000]
    metadata={str(row["id"]):row for row in ranked}
    order={str(row["id"]):i for i,row in enumerate(ranked)}
    candidates=[]
    seen=set()
    for row in records:
        text=row.get("input")
        if not isinstance(text,str) or not text.strip() or len(text)>MAX_INPUT_CHARS:continue
        source=str(row["source_task"])
        h=digest(text)
        if (source,h) in seen:continue
        seen.add((source,h))
        structure=max((similarity(layout(text),r) for r in refs),default=0)
        rank=1/(1+0.25*order.get(source,20))
        verdict=str(row.get("source_verdict","unknown"))
        known_verdict=verdict.upper() in ("WA","RE","TLE","MLE","PE","WRONG_ANSWER",
            "RUNTIME_ERROR","TIME_LIMIT_EXCEEDED","MEMORY_LIMIT_EXCEEDED","PRESENTATION_ERROR")
        # No sample structure -> semantic-only suggestions remain possible.
        # With known sample layout, avoid weakly compatible snippets.
        if refs and structure<MIN_STRUCTURE_SCORE:
            continue
        score=0.6*structure+0.4*rank+0.08*known_verdict
        meta=metadata.get(source,{})
        hint={"source_id":"r_"+digest(dump([source,row["hack_id"],h]))[:16],
              "source_task":source,"hack_id":row["hack_id"],
              "title":str(row.get("source_title",""))[:90],
              "source_verdict":verdict[:40],
              "source_type":"historical_failure" if known_verdict else "historical_test",
              "structure_score":round(structure,2),
              "input_spec":str(meta.get("input_spec",""))[:190],
              "input":text,"source_input_id":h}
        candidates.append((score,hint))
    candidates.sort(key=lambda x:(-x[0],x[1]["source_id"]))
    result=[];used=set();inputs=set()
    for _,hint in candidates:
        if hint["source_task"] in used or hint["source_input_id"] in inputs:continue
        if len(dump(public(result+[hint])))>MAX_PROMPT_CHARS:continue
        result.append(hint);used.add(hint["source_task"]);inputs.add(hint["source_input_id"])
        if len(result)>=MAX_HINTS:break
    return result


def public(hints):
    return [{k:v for k,v in row.items() if k not in ("source_input_id","hack_id","source_task")} for row in hints]


def hint_path(root,pid):
    return Path(root)/"tasks"/str(pid)/"rag-hints.json"


def load(root,pid):
    path=hint_path(root,pid)
    if not path.exists():return []
    try:
        value=json.loads(path.read_text(encoding="utf-8"))
        return value.get("hints",[]) if isinstance(value,dict) else []
    except (OSError,ValueError):
        return []


def prepare(root,task,store):
    path=hint_path(root,task.id)
    if path.exists():return load(root,task.id)
    from .rag_replay import retrieved_for
    try:
        records,ranked=retrieved_for(task.statement)
        samples=[x["stdin"] for x in task.samples] if hasattr(task,"supplied") else examples(task)
        hints=choose(records,ranked,samples)
        for hint in hints:
            source_id=store.save_input(task.id,hint["input"])
            if source_id!=hint["source_input_id"]:raise ValueError("historical input hash mismatch")
        value={"status":"ok" if hints else "no_hints","hints":hints}
    except (OSError,ValueError,RuntimeError,ImportError) as exc:
        # Optional guidance must never disable the ordinary search.
        hints=[];value={"status":"unavailable","reason":type(exc).__name__,"hints":[]}
    except Exception as exc:
        hints=[];value={"status":"unavailable","reason":type(exc).__name__,"hints":[]}
    atomic_bytes(path,(dump(value)+"\n").encode())
    return hints


def resolve(session,source_id):
    from .session import ToolInputError
    if not getattr(session,"rag_guidance_enabled",False) or not isinstance(source_id,str):
        raise ToolInputError("RAG source is unavailable; use an offered historical source_id")
    row=next((x for x in load(session.store.root,session.task.id) if x["source_id"]==source_id),None)
    if row is None:
        raise ToolInputError("unknown historical source_id; use an offered RAG hint")
    try:
        source=session.store.read_input(session.task.id,row["source_input_id"])
    except (OSError,ValueError):
        raise ToolInputError("historical source input is missing or corrupted") from None
    if source!=row["input"]:
        raise ToolInputError("historical source input is missing or corrupted")
    return row


def provenance(session,stdin,strategy):
    row=getattr(session,"_rag_source",None)
    if not row:return
    key=session.store.save_input(session.task.id,stdin)
    trace_append(session.state_path.parent/"rag-llm-provenance.jsonl",{
        "source_id":row["source_id"],"source_task":row["source_task"],"hack_id":row["hack_id"],
        "source_title":row.get("title"),"source_type":row.get("source_type"),"source_verdict":row.get("source_verdict"),
        "source_input_id":row["source_input_id"],"target_input_id":key,
        "kind":"llm_adapted" if key!=row["source_input_id"] else "llm_replay",
        "solution_id":session.id,"round":session.state.get("rounds",0),
        "role":getattr(session,"role",None) or session.mode,
        "strategy":session.check_strategy(strategy),"advisory":True})
