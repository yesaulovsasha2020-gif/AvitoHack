"""Replay genuine historical countertests with the target's independent judge.

No generated solutions, no model calls, no problem-ID-specific adaptation.
Source task and hack IDs are retained for every proposed input.
"""
import argparse
import collections
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
import time
from pathlib import Path

from evaluation.dataset import load_task, examples, digest
from evaluation.storage import RunStore, atomic_bytes
from evaluation.benchmark import check_group, summary
from retrieval.rag import CountertestSearch
from .night import run_lock
from .structured import mixed_neighbors


def adapt(text, samples):
    """Only lightweight format transformations learned from public samples."""
    tokens=text.split()
    if not tokens or len(tokens)>4096:
        return
    seen={text}
    def shapes(sample):
        return [len(row.split()) for row in sample.splitlines() if row.strip()]
    def reflow(items,shape):
        if len(items)!=sum(shape):
            return None
        pos=0
        out=[]
        for n in shape:
            out.append(" ".join(items[pos:pos+n]))
            pos+=n
        return "\n".join(out)+"\n"
    variants=[]
    # Remove a wrapper count of one, split a batch of fixed-size cases,
    # or reshape tokens into the line layout of a public example.
    for sample in samples:
        shape=shapes(sample)
        if not shape:
            continue
        width=sum(shape)
        variants.append(reflow(tokens,shape))
        if tokens[0]=="1":
            variants.append(reflow(tokens[1:],shape))
        if len(tokens[0])<=6 and tokens[0].isdigit():
            count=int(tokens[0])
            if 1<=count<=64 and len(tokens)==1+count*width:
                for i in range(count):
                    variants.append(reflow(tokens[1+i*width:1+(i+1)*width],shape))
        if shape[0]==1 and len(shape)>1 and all(n==shape[1] for n in shape[1:]):
            # Counted homogeneous records: reflow an existing count or add
            # one if the source is just a sequence of complete records.
            w=shape[1]
            if len(tokens[0])<=6 and tokens[0].isdigit():
                n=int(tokens[0])
                if 1<=n<=1000 and len(tokens)==1+n*w:
                    variants.append(reflow(tokens,[1]+[w]*n))
            if 0<len(tokens)<=1000*w and len(tokens)%w==0:
                n=len(tokens)//w
                variants.append(reflow([str(n)]+tokens,[1]+[w]*n))
    # A counted homogeneous body can be reshaped from historical records
    # even when the historical input used a different leading record count.
    for sample in samples[:4]:
        shape=shapes(sample)
        if len(shape)>2 and shape[0]==1 and len(set(shape[1:]))==1:
            width=shape[1]
            if tokens[0].isdigit() and 0<len(tokens)-1<=1000*width and (len(tokens)-1)%width==0:
                count=(len(tokens)-1)//width
                variants.append(reflow([str(count)]+tokens[1:],[1]+[width]*count))
    for value in variants:
        if value is not None and value not in seen:
            seen.add(value)
            yield value


def historical(searcher,statement,top_k=10,per_task=40,max_chars=8192):
    """Sample across length quantiles, not just the shortest tests."""
    ranked=searcher.search(statement,top_k=top_k,tests_per_task=1,max_chars=max_chars)
    groups=[]
    for task in ranked:
        if task["ranking_score"]<=0:
            continue
        rows=searcher.db.execute(
            "SELECT id,verdict,input FROM hacks WHERE task_id=? AND length(input) BETWEEN 1 AND ? ORDER BY length(input),id",
            (task["id"],max_chars)).fetchall()
        unique={}
        for row in rows:
            unique.setdefault(row["input"],dict(row))
        rows=list(unique.values())
        n=len(rows)
        if not n:
            continue
        # Interleave shortest and evenly distributed length ranks.
        idx=list(dict.fromkeys(list(range(min(8,n)))+
              [round(i*(n-1)/max(1,per_task-1)) for i in range(per_task)]))
        idx=idx[:per_task]
        groups.append((task,[rows[i] for i in idx]))
    # Rank-first round robin so a single task cannot monopolize proposals.
    records=[]
    for i in range(max((len(g) for _,g in groups),default=0)):
        for t,g in groups:
            if i<len(g):
                records.append(dict(source_task=t["id"],source_title=t["title"],
                                    ranking_score=t["ranking_score"],hack_id=g[i]["id"],
                                    source_verdict=g[i]["verdict"],input=g[i]["input"]))
    return records,[{"id":t["id"],"title":t["title"],"score":t["ranking_score"],
                     "sampled_hacks":len(g),"input_spec":str(t.get("input_spec",""))[:300]} for t,g in groups]


def select(records,samples,validate,method,limit=24):
    valid=[]
    seen=set()
    examined=accepted=0
    direct=[]
    transformed=[]
    for record in records:
        text=record["input"]
        if text in seen:
            continue
        seen.add(text)
        examined+=1
        if validate(text):
            direct.append(dict(record,kind="direct",candidate=text))
    accepted=len(direct)
    if method!="direct":
        for record in records:
            for candidate in adapt(record["input"],samples):
                if candidate in seen:
                    continue
                seen.add(candidate)
                if validate(candidate):
                    transformed.append(dict(record,kind="adapted",candidate=candidate))
    if method=="direct":
        valid=direct[:limit]
    else:
        # Equal proposal budget; reserve space for adapted inputs.
        valid=direct[:limit//2]+transformed[:limit-len(direct[:limit//2])]
        valid+=(direct[limit//2:])[:max(0,limit-len(valid))]
    if method=="mutated":
        # Separate budget for variations from genuine accepted RAG seeds.
        seeds=valid[:max(1,limit//2)]
        valid=list(seeds)
        used={r["candidate"] for r in valid}
        for i,record in enumerate(seeds):
            quota=(limit-len(valid))//(len(seeds)-i)
            if quota<1:
                continue
            def accept(x):
                return x not in used and x not in seen and validate(x)
            cases=mixed_neighbors(record["candidate"],accept,quota)
            used.update(cases)
            valid.extend(dict(record,kind="mutated",candidate=x) for x in cases)
        # Fill any unused allowance with other valid historical cases.
        for record in direct+transformed:
            if len(valid)>=limit:
                break
            if record["candidate"] not in used:
                valid.append(record)
                used.add(record["candidate"])
    return valid,dict(unique_retrieved=examined,direct_valid=accepted,
                      adapted_valid=len(transformed),selected=len(valid),
                      selected_by_kind=dict(collections.Counter(r["kind"] for r in valid)))


_SEARCHER=None
_CACHE=collections.OrderedDict()
# SQLite connection, embedder and cache all belong to one retrieval thread.
_RETRIEVAL=ThreadPoolExecutor(max_workers=1,thread_name_prefix="rag-retrieval")


def _retrieve_owned(statement,top_k=10,per_task=40):
    """Called only on the dedicated retrieval thread."""
    global _SEARCHER
    key=(statement,top_k,per_task)
    if key not in _CACHE:
        if _SEARCHER is None:
            _SEARCHER=CountertestSearch()
        _CACHE[key]=historical(_SEARCHER,statement,top_k,per_task)
        if len(_CACHE)>16:
            _CACHE.popitem(last=False)
    _CACHE.move_to_end(key)
    return _CACHE[key]


def prefetch(statement,top_k=10,per_task=40):
    """Queue retrieval without occupying a CPU judge worker."""
    return _RETRIEVAL.submit(_retrieve_owned,statement,top_k,per_task)


def retrieved_for(statement,top_k=10,per_task=40):
    """All callers share one serialized retrieval owner, not one SQLite thread."""
    return prefetch(statement,top_k,per_task).result()


def plausible_layout(text,samples):
    """Cheap layout filter, NOT a validator. External judges check each input."""
    rows=[r.split() for r in text.splitlines() if r.strip()]
    if not rows:
        return False
    shape=[len(r) for r in rows]
    for sample in samples:
        ref=[r.split() for r in sample.splitlines() if r.strip()]
        rs=[len(r) for r in ref]
        if shape==rs:
            return True
        if not ref or len(ref)<2 or shape[0]!=rs[0]:
            continue
        # A leading count and homogeneous rows, or parallel vectors.
        for h in range(min(2,len(rows[0]),len(ref[0]))):
            a,b=rows[0][h],ref[0][h]
            if not (a.isdigit() and b.isdigit() and len(a)<=6 and len(b)<=6):
                continue
            n,m=int(a),int(b)
            if n<1 or m<1:
                continue
            if len(rows)-1==n and len(ref)-1==m and len(set(shape[1:]+rs[1:]))==1:
                return True
            if len(rows)==len(ref) and all(x==n for x in shape[1:]) and all(x==m for x in rs[1:]):
                return True
    return False


def session_replay(session,args,start):
    """Bounded real replay. For external tasks, no host execution of judge scripts."""
    from .session import ToolInputError, trace_append
    limit=args.get("limit",12)
    mode=args.get("method","adapted")
    if set(args)-{"limit","method","stop_on_hit"} or type(limit) is not int or not 1<=limit<=64:
        raise ToolInputError("invalid replay limit")
    if mode not in ("direct","adapted","mutated"):
        raise ToolInputError("invalid replay method")
    task=session.task
    validator=task.judge.get("validator")
    trusted_local=callable(validator)
    if trusted_local:
        samples=examples(task)
    else:
        if ("validator" not in task.supplied and "validator" not in session.generated
                and not getattr(session,"closed_contest",False)):
            return {"status":"unavailable","reason":"install an input validator first"}
        samples=[row["stdin"] for row in task.samples]
        if not samples:
            return {"status":"unavailable","reason":"no official input examples for layout filtering"}
        validator=lambda x:plausible_layout(x,samples)
    try:
        records,ranked=retrieved_for(task.statement)
    except (OSError,RuntimeError,ImportError,sqlite3.Error) as exc:
        return {"status":"unavailable","reason":type(exc).__name__,"retrieval_error":True}
    revision=session.state.get("judge_revision")
    def accept(x):
        old=session.store.lookup(task,session.solution,x)
        if old is not None and (trusted_local or old.get("evidence",{}).get("judge_revision")==revision):
            return False
        return validator(x)
    limit=min(limit,session.budget()["tests_left"])
    selected,stats=select(records,samples,accept,mode,limit)
    if not selected:
        return {"status":"unavailable","reason":"no new compatible historical inputs","stats":stats}
    # Keep the original and the adapted test even if a later check times out.
    provenance=session.state_path.parent/"rag-provenance.jsonl"
    for row in selected:
        source_id=session.store.save_input(task.id,row["input"])
        target_id=session.store.save_input(task.id,row["candidate"])
        trace_append(provenance,{k:v for k,v in row.items() if k not in ("input","candidate")}|
                     {"source_input_id":source_id,"target_input_id":target_id})
    result=session._batch([{"stdin":r["candidate"]} for r in selected],args.get("stop_on_hit",True),"rag_replay",start)
    result["retrieval_stats"]=stats
    result["layout_only_filter"]=not trusted_local
    return result


def run(root,ids,method,limit=24,top_k=10,per_task=40):
    root=Path(root)
    with run_lock(root):
        if (root/"checks.jsonl").exists():
            raise ValueError("use a new run directory")
        store=RunStore(root)
        searcher=CountertestSearch()
        start=time.monotonic()
        tasks=[]
        details={}
        for pid in ids:
            task=load_task(pid)
            tasks.append(task)
            records,ranked=historical(searcher,task.statement,top_k,per_task)
            selected,stats=select(records,examples(task),task.judge["validator"],method,limit)
            provenance=[]
            for row in selected:
                text=row["candidate"]
                results=check_group(task,text,store,strategy="rag_replay:"+row["kind"],unsolved_only=True)
                provenance.append({k:v for k,v in row.items() if k not in ("input","candidate")}|
                    {"source_input_hash":digest(row["input"]),"target_input_hash":digest(text),
                     "source_input":row["input"],"target_input":text,
                     "hits":[sid for sid,r in results.items() if r["status"]=="verified"]})
                if all(store.verified(task,s) for s in task.solutions):
                    break
            score=summary([task],store)
            details[str(pid)]=dict(stats,ranked=ranked,solved=score["solved"],provenance=provenance)
            print(json.dumps({"task":pid,"method":method,**stats,"solved":score["solved"]},ensure_ascii=False),flush=True)
        result=summary(tasks,store)
        result.update(method=method,search_mode=searcher.mode,elapsed_s=round(time.monotonic()-start,2),
                      proposed_limit_per_task=limit,executed_checks=len(store.records),details=details)
        atomic_bytes(root/"rag-report.json",json.dumps(result,ensure_ascii=False,indent=2).encode())
        return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run",required=True)
    p.add_argument("--method",choices=("direct","adapted","mutated"),required=True)
    p.add_argument("--limit",type=int,default=24)
    p.add_argument("--top-k",type=int,default=10)
    p.add_argument("--per-task",type=int,default=40)
    p.add_argument("tasks",nargs="*",default=[str(i) for i in range(1,11)])
    a=p.parse_args()
    if not 1<=a.limit<=64 or not 1<=a.top_k<=30 or not 1<=a.per_task<=100:
        p.error("invalid limits")
    result=run(a.run,a.tasks,a.method,a.limit,a.top_k,a.per_task)
    print(json.dumps({k:v for k,v in result.items() if k not in ("tasks","details")}),flush=True)


if __name__=="__main__":
    main()
