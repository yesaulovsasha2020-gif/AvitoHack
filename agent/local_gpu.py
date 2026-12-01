"""One local model request stream and independent CPU contest-input workers.

Uses the same isolated judge, generator registry and durable result journal as
agent.bench. This mode is deliberately separate from the API-budget scheduler.
"""
import argparse
import asyncio
from collections import Counter
import fcntl
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Lock, Thread
import time
from types import SimpleNamespace
import uuid


class TokenAccounting:
    """Track real usage, with no total/input/output/task token quota."""
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self.rows = {}

    def _log(self, row):
        from .session import trace_append
        trace_append(self.path, row)

    def reserve(self, messages, max_tokens, *, scopes=None):
        key = uuid.uuid4().hex
        self.rows[key] = {"id":key,"status":"reserved","scopes":list(scopes or {}),
                          "input":0,"output":0,"requested_output":max_tokens}
        self._log(dict(self.rows[key]))
        return key,max_tokens

    def settle(self,key,usage=None):
        row=self.rows[key]
        if row["status"]!="reserved":
            raise ValueError("request already settled")
        row.update(status="settled" if usage is not None else "uncertain",
                   input=int(getattr(usage,"prompt_tokens",0) or 0),
                   output=int(getattr(usage,"completion_tokens",0) or 0))
        self._log(dict(row))

    def _summary(self, rows):
        rows=list(rows)
        return {"input":sum(r["input"] for r in rows),"output":sum(r["output"] for r in rows),
                "requests":len(rows),"uncertain":sum(r["status"]!="settled" for r in rows),
                "enforced":False}

    def summary(self):
        return self._summary(self.rows.values())

    def scoped_summary(self,scope):
        return self._summary(r for r in self.rows.values() if scope in r["scopes"])


def resolve_backend(backend, model, context):
    """Select a running local backend without loading two models onto one GPU."""
    import httpx
    with httpx.Client(trust_env=False,timeout=2) as client:
        try:
            r=client.get("http://127.0.0.1:18766/health")
            cuda_ready=r.status_code==200 and r.json().get("status")=="ok"
        except (httpx.HTTPError,ValueError,TypeError):
            cuda_ready=False
        if backend=="auto":
            backend="llama" if cuda_ready else "ollama"
        if backend=="llama":
            if not cuda_ready:
                raise ValueError("Dedicated llama.cpp server is not ready (localhost:18766)")
            r=client.get("http://127.0.0.1:18766/v1/models")
            r.raise_for_status()
            available=r.json()["data"]
            if not available:
                raise ValueError("Dedicated server has no loaded model")
            chosen=next((x for x in available if model in [x.get("id"),*x.get("aliases",[])]),None) if model else available[0]
            if chosen is None:
                raise ValueError("Requested model is not loaded by the dedicated server")
            context=min(context,int(chosen.get("meta",{}).get("n_ctx",context)))
            return backend,chosen["id"],context
        if cuda_ready:
            raise ValueError("Dedicated GPU server is active; use --backend llama or stop it before using Ollama")
        r=client.get("http://127.0.0.1:11434/api/tags")
        r.raise_for_status()
        name=model or "avitohack-qwen35:4b"
        if name not in {x.get("name",x.get("model")) for x in r.json().get("models",[])}:
            raise ValueError("Requested local Ollama model is not installed")
        return backend,name,context


def preparation_seconds(seconds, available, tasks, rate):
    """Spend more time on preparation when decode is slow, preserving search time."""
    if seconds<120:
        # Keep small injected integration tests short.
        return min(available,seconds*.18)
    estimate=max(90,min(360,35+2100/max(3,rate)))
    return min(available*.5,max(seconds*.18,tasks*estimate))


class LocalModel:
    """A single streaming localhost connection, with a monotonic wall deadline."""
    def __init__(self, backend="ollama", model=None, context=8192, rate=14, thinking=True):
        self.backend=backend
        self.model=model or ("avitohack-qwen35:4b" if backend=="ollama" else "qwen3.5:4b-q4_K_M")
        self.context=context
        self.rate=rate
        self.prompt_rate=80.0
        self.thinking=thinking
        self.lock=Lock()
        self.last_metrics={}

    def preflight(self,deadline):
        # Warm the same model and verify its JSON protocol before spending
        # individual task time on setup. This request is unrelated to tasks.
        started=time.monotonic()
        response=self.request([{"role":"user","content":
            'Return only this JSON object: {"ok":true}'}],
            max_tokens=64,deadline=deadline,thinking=False)
        choice=response.choices[0]
        actual=json.loads(choice.message.content)
        if actual!={"ok":True} or choice.finish_reason=="length":
            raise ValueError("local model did not return a complete JSON object")
        return {"elapsed_s":round(time.monotonic()-started,3),"decode_tokens_per_s":round(self.rate,2),
                "prompt_tokens_per_s":round(self.prompt_rate,2),"usage":vars(response.usage) if response.usage else {},
                **self.last_metrics}

    def request(self,messages,*,max_tokens,deadline,**kwargs):
        if not self.lock.acquire(blocking=False):
            raise RuntimeError("concurrent local model request forbidden")
        try:
            return asyncio.run(self._request(messages,max_tokens,deadline,kwargs.get("thinking",self.thinking),kwargs.get("response_schema")))
        finally:
            self.lock.release()

    async def _request(self,messages,max_tokens,deadline,thinking,response_schema=None):
        import httpx
        left=deadline-time.monotonic()
        if left<=3:
            raise TimeoutError("local model deadline")
        cap=min(max_tokens,max(1,int((left-3)*self.rate*.95)),self.context-512)
        timeout=httpx.Timeout(max(1,left),connect=min(3,left))
        content=[]; reasoning=[]; usage=None; finish=None
        if self.backend=="ollama":
            url="http://127.0.0.1:11434/api/chat"
            body={"model":self.model,"messages":messages,"stream":True,"format":"json",
                  "think":thinking,"keep_alive":"15m",
                  "options":{"num_ctx":self.context,"num_predict":cap,
                             "temperature":0.3,"top_p":0.95,"top_k":20,"presence_penalty":0.0,"num_thread":4}}
        else:
            url="http://127.0.0.1:18766/v1/chat/completions"
            body={"model":self.model,"messages":messages,"stream":True,
                  "max_tokens":cap,"response_format":{"type":"json_object"},
                  "stream_options":{"include_usage":True},
                  "temperature":0.3,"top_p":0.95,
                  "chat_template_kwargs":{"enable_thinking":thinking}}
        if response_schema is not None:
            if self.backend=="ollama":
                body["format"]=response_schema
            else:
                body["response_format"]={"type":"json_schema","json_schema":{
                    "name":"validator_spec","strict":True,"schema":response_schema}}
        # Wall timeout covers prompt ingestion as well as a stalled stream.
        async with asyncio.timeout(left):
            async with httpx.AsyncClient(trust_env=False,timeout=timeout) as client:
                self.last_metrics={}
                if self.backend=="llama":
                    # Count the actual formatted prompt locally, not by guessing
                    # from characters. Never silently truncate a task statement.
                    base="http://127.0.0.1:18766"
                    async def measure(enable_thinking):
                        formatted=await client.post(base+"/apply-template",json={
                            "messages":messages,"chat_template_kwargs":{"enable_thinking":enable_thinking}})
                        formatted.raise_for_status()
                        tokens=await client.post(base+"/tokenize",json={"content":formatted.json()["prompt"]})
                        tokens.raise_for_status()
                        prompt_count=len(tokens.json()["tokens"])
                        room=self.context-prompt_count-64
                        if room<128:
                            raise ValueError("local model context has insufficient space for a complete response")
                        left=deadline-time.monotonic()
                        prompt_time=min(left*.4,prompt_count/max(10,self.prompt_rate))
                        return prompt_count,min(max_tokens,room,max(1,int((left-3-prompt_time)*self.rate*.95)))
                    prompt_count,cap=await measure(thinking)
                    # The dedicated server's thinking budget is 1024 tokens.
                    # If the physical request window cannot hold thinking plus
                    # a useful JSON answer, avoid spending it entirely thinking.
                    # This threshold can be adjusted for other local servers.
                    reserve=int(os.environ.get("AVITOHACK_LLAMA_THINK_RESERVE","1024"))
                    if thinking and cap<reserve+256:
                        thinking=False
                        body["chat_template_kwargs"]["enable_thinking"]=False
                        prompt_count,cap=await measure(False)
                        self.last_metrics["short_window_no_thinking"]=True
                    body["max_tokens"]=cap
                    self.last_metrics.update(prompt_tokens_estimate=prompt_count,request_cap=cap,
                                             thinking=thinking)
                async with client.stream("POST",url,json=body) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if not line:
                            continue
                        if self.backend=="llama":
                            if not line.startswith("data:"):
                                continue
                            line=line[5:].strip()
                            if line=="[DONE]":
                                break
                        row=json.loads(line)
                        if row.get("error"):
                            raise RuntimeError("local backend reported an error")
                        if self.backend=="ollama":
                            message=row.get("message",{})
                            content.append(message.get("content") or "")
                            reasoning.append(message.get("thinking") or "")
                            if row.get("done"):
                                finish=row.get("done_reason") or "stop"
                                usage=SimpleNamespace(prompt_tokens=row.get("prompt_eval_count",0),
                                                      completion_tokens=row.get("eval_count",0))
                                if row.get("eval_duration",0)>0 and row.get("eval_count",0)>=16:
                                    measured=1e9*row["eval_count"]/row["eval_duration"]
                                    self.rate=max(1,min(100,0.35*self.rate+0.65*measured))
                                if row.get("prompt_eval_duration",0)>0 and row.get("prompt_eval_count",0)>=16:
                                    measured=1e9*row["prompt_eval_count"]/row["prompt_eval_duration"]
                                    self.prompt_rate=max(10,min(1000,0.5*self.prompt_rate+0.5*measured))
                                break
                        else:
                            for choice in row.get("choices",[]):
                                delta=choice.get("delta",{})
                                content.append(delta.get("content") or "")
                                reasoning.append(delta.get("reasoning_content") or "")
                                finish=choice.get("finish_reason") or finish
                            if row.get("usage"):
                                usage=SimpleNamespace(**row["usage"])
                            timings=row.get("timings",{})
                            if isinstance(timings,dict):
                                speed=timings.get("predicted_per_second")
                                prompt_speed=timings.get("prompt_per_second")
                                if isinstance(speed,(int,float)) and speed>0:
                                    self.rate=max(1,min(100,0.35*self.rate+0.65*speed))
                                if isinstance(prompt_speed,(int,float)) and prompt_speed>0:
                                    self.prompt_rate=max(10,min(1000,0.5*self.prompt_rate+0.5*prompt_speed))
        if finish is None:
            raise RuntimeError("local model response incomplete")
        return SimpleNamespace(choices=[SimpleNamespace(
            finish_reason="length" if finish=="length" else finish,
            message=SimpleNamespace(content="".join(content),reasoning_content="".join(reasoning)))],
            usage=usage)


class TaskLane:
    """Owned by at most one CPU worker at a time; no model client."""
    MODES=("random","structured","boundary","exhaustive","stress")

    def __init__(self, root, task, cfg, quota, store, deadline, stop, notify):
        from .parallel import ParallelTask
        self.ctx=ParallelTask(root,task,dict(cfg,parallel_search=True,background_llm_percent=0),
                              quota,notify,store=store)
        self.ctx.deadline=deadline
        self.ctx.cancel=stop
        self.ctx._stress_owner=True
        self.inbox=Queue(maxsize=16)
        self.lock=Lock()
        self.snapshot={}
        self.samples_cursor=0
        self.bootstrap_revision=object()
        self.rag_future=None
        self.validator_ready=False
        self.revision=None
        self.rag_phase=0
        self.contract=None
        self.modes={m:{"batches":0,"checked":0,"valid":0,"invalid":0,
                      "duplicate":0,"seconds":0.0,"seed":0 if m=="exhaustive" else i*100003,"empty":0}
                    for i,m in enumerate(self.MODES)}
        self.turn=0
        self.error=None
        self.last_log=0

    def submit(self,sid,proposal):
        try:
            self.inbox.put_nowait((sid,proposal))
            from .session import trace_append
            trace_append(self.ctx.folder/"local-generator-proposals.jsonl",{"solution":sid,**proposal})
            return True
        except Full:
            return False

    def publish(self):
        ctx=self.ctx
        registry=ctx.summary()
        info={"remaining":len(ctx.remaining()),"validator_ready":self.validator_ready,
              "contract_available":self.contract is not None,
              "specialized_profiles":registry.get("profiles",[]),
              "specialized_issue":registry.get("last_issue"),
              "rag_phase":self.rag_phase,"specialized_active":sum(not p.get("stopped") for p in ctx.state["profiles"].values()),
              "specialized_sources":len(ctx.state["sources"]),"queued":self.inbox.qsize(),
              "specialized_queued":len(ctx.state.get("queued",[])),
              "specialized_checks":ctx.state["attempted"],"specialized_counts":dict(ctx.state["counts"]),
              "modes":{k:dict(v) for k,v in self.modes.items()},"error":self.error}
        with self.lock:
            self.snapshot=info

    def read(self):
        with self.lock:
            return dict(self.snapshot)

    def drain(self):
        while True:
            try: sid,p=self.inbox.get_nowait()
            except Empty: return
            self.ctx.register(p["source"],p.get("templates",True),p.get("schedule"),
                              author={"role":"local_gpu","solution":sid},seed=p.get("seed",0))

    def _batch(self,runner,cases,label):
        if not cases:
            return {}
        prev=runner.benchmark_stage
        runner.benchmark_stage="background:"+label
        try:
            return runner.call("try_tests",{"inputs":[{"stdin":s} for s in cases],
                                            "stop_on_hit":False},origin="auto")
        finally:
            runner.benchmark_stage=prev

    def choose_mode(self):
        # Explore every family, then favor legal, novel, cheap cases. Keep
        # a nonzero exploration share; no hit alone never retires a family.
        available=[(k,v) for k,v in self.modes.items() if v["empty"]<3 and not v.get("exhausted")]
        if not available:
            return None
        untried=[k for k,v in available if v["batches"]==0]
        if untried:
            return untried[0]
        if self.turn%5==0:
            return min(available,key=lambda kv:(kv[1]["batches"],kv[0]))[0]
        def priority(item):
            k,v=item
            efficiency=(v["valid"]+1)/(v["seconds"]+0.25)
            novelty=(v["valid"]+1)/(v["checked"]+2)
            return efficiency*novelty/(1+v["batches"]*0.04)
        return max(available,key=priority)[0]

    def contract_step(self,runner):
        from .generator import generate_from_contract
        mode=self.choose_mode()
        if mode is None:
            return False
        row=self.modes[mode]
        start=time.monotonic()
        count=1 if mode=="stress" else 4
        cases,info=generate_from_contract(self.contract,row["seed"],count,mode=mode)
        row["seed"]=(row["seed"]+count)%(2**31)
        row["batches"]+=1
        if not cases:
            row["empty"]+=1
            if mode=="exhaustive":
                row["exhausted"]=True
            row["seconds"]+=time.monotonic()-start
            return False
        if self.ctx.cancel.is_set() or time.monotonic()>=self.ctx.deadline:
            return False
        result=self._batch(runner,cases,"contract:"+mode)
        counts=result.get("counts",{})
        checked=result.get("checked",0)
        row["checked"]+=checked
        for key in ("valid","invalid","duplicate"):
            row[key]+=counts.get(key,0)
        row["seconds"]+=time.monotonic()-start
        if mode=="exhaustive":
            row["empty"]=0
            domain=info.get("domain_size")
            if isinstance(domain,str) and domain.isdecimal() and row["seed"]>=int(domain):
                row["exhausted"]=True
        else:
            row["empty"]=0 if counts.get("valid") else row["empty"]+1
        return bool(checked)

    def step(self):
        from .constraint_validator import load_contract
        ctx=self.ctx
        ids=ctx.remaining()
        if not ids:
            return False
        runner=next((ctx.session(sid) for sid in ids if ctx.session(sid).available()),None)
        if runner is None:
            return False
        if ctx.cfg.get("rag") and self.rag_future is None:
            from .rag_replay import prefetch
            self.rag_future=prefetch(ctx.task.statement)
        samples=[s["stdin"] for s in ctx.task.samples]
        if self.samples_cursor<len(samples):
            batch=samples[self.samples_cursor:self.samples_cursor+4]
            result=self._batch(runner,batch,"samples")
            # Move only across consumed inputs, including cached duplicates.
            self.samples_cursor+=result.get("checked",0)
            return bool(result.get("checked",0))
        self.validator_ready=("validator" in ctx.task.supplied or "validator" in runner.generated)
        if not self.validator_ready:
            return False
        revision=runner.state.get("judge_revision")
        if self.revision!=revision or self.turn==0:
            if self.revision!=revision:
                self.rag_phase=0
                for mode,row in self.modes.items():
                    row["empty"]=0
                    if mode=="exhaustive":
                        row["seed"]=0
                        row.pop("exhausted",None)
                for profile in ctx.state["profiles"].values():
                    if profile.get("stopped") in ("invalid_or_error","no_valid_progress","duplicate_only","low_valid_yield"):
                        profile["stopped"]=None
                        profile["window"]=[]
                        profile["smoke"]=0
                ctx.save()
            self.revision=revision
            self.contract=load_contract(ctx.root,ctx.task)
        self.drain()
        self.turn+=1
        if self.bootstrap_revision!=revision:
            self.bootstrap_revision=revision
            prev=runner.benchmark_stage
            runner.benchmark_stage="background:bootstrap"
            try:
                result=runner.call("neighbor_search",{"limit":24},origin="auto")
                ctx._record_event("local_bootstrap",result={k:result.get(k) for k in ("status","checked","counts","reason")})
            finally:
                runner.benchmark_stage=prev
            return True
        if (ctx.cfg.get("rag") and self.rag_future is not None and self.rag_future.done()
                and self.rag_phase<4 and self.turn%3!=0):
            phase=self.rag_phase
            self.rag_phase+=1
            prev=runner.benchmark_stage
            runner.benchmark_stage="background:rag"
            try:
                result=runner.call("rag_replay",{"limit":16,"method":"adapted" if phase%2==0 else "mutated",
                                                 "stop_on_hit":False},origin="auto")
                ctx._record_event("local_rag",phase=phase,result={k:result.get(k) for k in ("status","checked","counts","reason")})
            finally:
                runner.benchmark_stage=prev
            return True
        # Universal engine remains available throughout the run. Alternate
        # it with the existing adaptive multi-source registry/finite search.
        if self.contract and self.turn%5 in (0,1,2):
            if self.contract_step(runner):
                return True
        if ctx.safe_step():
            return True
        return bool(self.contract and self.contract_step(runner))


class CpuPool:
    """Work queue with exclusive task ownership, across GPU task switches."""
    def __init__(self,root,tasks,cfg,quota,store,deadline,workers,notify):
        self.stop=Event()
        self.deadline=deadline
        self.ready=Queue()
        self.notify=notify
        self.lanes={pid:TaskLane(root,task,cfg,quota,store,deadline,self.stop,notify)
                    for pid,task in tasks.items()}
        for pid in self.lanes:
            self.ready.put(pid)
        self.threads=[Thread(target=self.worker,name=f"local-cpu-{i}",daemon=True)
                      for i in range(min(workers,len(tasks)))]
        for thread in self.threads:
            thread.start()

    def submit(self,pid,sid,proposal):
        return self.lanes[pid].submit(sid,proposal)

    def snapshot(self,pid):
        return self.lanes[pid].read()

    def worker(self):
        from sandbox.runner import Sandbox, local_worker
        with Sandbox() as pool:
            while not self.stop.is_set() and time.monotonic()<self.deadline:
                try: pid=self.ready.get(timeout=.1)
                except Empty: continue
                lane=self.lanes[pid]
                try:
                    with local_worker(pool,self.stop,self.deadline):
                        worked=lane.step()
                    lane.publish()
                    if not worked:
                        self.stop.wait(.04)
                except Exception as exc:
                    lane.error=type(exc).__name__+": "+str(exc)[:160]
                    lane.publish()
                    self.stop.wait(.2)
                finally:
                    self.ready.put(pid)

    def close(self,deadline):
        self.stop.set()
        for thread in self.threads:
            thread.join(max(0,deadline-time.monotonic()))
        return all(not t.is_alive() for t in self.threads)


def specialized_request(root,task,sid,contract,snapshot,model,quota,cfg,deadline,max_tokens,cpu):
    from . import bench
    from .protocol import completion_content, decode_object, check_depth
    from .generator import profiles, MAX_CODE
    from .session import trace_append
    target=next(s for s in task.solutions if s["id"]==sid)
    messages=[{"role":"system","content":
        "Create one compact reusable Python input generator for this programming contest task. "
        "Return only JSON with generator (Python source) and optional profiles (list of mode/size objects). "
        "Define generate(seed,count,size=None,mode='random') returning complete valid stdin strings. "
        "Use a genuinely different structured or boundary family informed by the given source and CPU results. "
        "Respect all statement constraints and the advisory validator contract. Never produce expected output, "
        "a validator, or a reference solution. Use random.Random(seed). No files or network. "
        "Optional stress helpers: array, permutation, edges, points, decimal_string, prefix_strings. "
        "Use at most 8 profiles, and only legal sizes. Keep the generator concise."},
        {"role":"user","content":json.dumps({"statement":task.statement,
            "samples":[s["stdin"] for s in task.samples[:2]],"validator_contract":contract,
            "target":{"id":sid,"language":target["language"],"code":target["code"]},
            "cpu_progress":snapshot},ensure_ascii=False)}]
    q=bench.quota_for(root,task.id,cfg,quota,"specialized")
    key,cap=q.reserve(messages,max_tokens)
    path=bench.folder(root,task.id)/"local-specialized.jsonl"
    trace_append(path,{"event":"request","messages":messages,"reservation_id":key})
    try:
        response=model.request(messages,max_tokens=cap,deadline=deadline)
    except Exception as exc:
        q.settle(key)
        trace_append(path,{"event":"error","type":type(exc).__name__})
        return False
    q.settle(key,getattr(response,"usage",None))
    content,finish=completion_content(response)
    try:
        if finish=="length" or not content:
            raise ValueError("incomplete generator response")
        raw,repairs=decode_object(content)
        check_depth(raw)
        source=raw.get("generator")
        if not isinstance(source,str) or not 1<=len(source)<=MAX_CODE:
            raise ValueError("missing generator source")
        schedule=profiles(raw.get("profiles"))
        accepted=cpu.submit(task.id,sid,{"source":source,"templates":True,"schedule":schedule,"seed":0})
        trace_append(path,{"event":"response","response":content,"queued":accepted})
        return accepted
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        trace_append(path,{"event":"rejected","response":content,"reason":str(exc)[:200]})
        return False


def run(root,tasks,*,seconds=3600,workers=3,backend=None,rag=True,max_tokens=4096,
        setup_tokens=4096,notify=print,finalize_seconds=None):
    """Run a new external manifest. The injected backend supports offline tests."""
    from . import bench
    from .contest_output import ContestOutput
    from .contest import summarize
    from .launch import write_json
    from .constraint_validator import load_contract
    from .loop import run_loop
    from .session import trace_append
    from sandbox.runner import Sandbox, local_worker
    root=Path(root)
    if seconds<1 or not 1<=workers<=8 or not tasks or max_tokens<1 or not 1<=setup_tokens<=4096:
        raise ValueError("invalid local run limits")
    if any("oracle" not in t.supplied for t in tasks.values()):
        raise ValueError("local GPU mode requires an independently supplied reference for each task")
    start=time.monotonic()
    final=start+seconds
    reserve=min(180,max(1,seconds*.05)) if finalize_seconds is None else finalize_seconds
    if not 0<=reserve<seconds:
        raise ValueError("invalid finalization reserve")
    deadline=final-reserve
    root.mkdir(parents=True,exist_ok=True)
    if (root/"local-plan.json").exists() or (root/"checks.jsonl").exists():
        raise ValueError("use a new independent local run directory")
    rag_info=None
    if rag:
        try:
            from retrieval.rag import runtime_snapshot
            rag_info=runtime_snapshot(verify_embedding=True)
            rag=bool(rag_info.get("rag_available"))
        except (OSError,ValueError,RuntimeError,ImportError) as exc:
            rag=False;rag_info={"reason":str(exc)[:180]}
        if not rag: notify("RAG unavailable; continuing without retrieval")
    cfg=dict(bench.DEFAULTS,local_gpu=True,closed_contest=True,parallel_search=False,
             parallel_llms=1,background_llm_percent=0,checker_workers=1,random_tests=0,
             structural_search=True,performance_search=True,shared_triage=False,
             rag=rag,rag_guidance=False,compact_tools=True,coverage=False,diagnostics=False,
             stop_on_candidate=True,setup_rounds=5,setup_output=setup_tokens,max_tokens=max_tokens,
             max_tests=10000,max_calls=1000,max_time=3600,auto_seconds=3600,
             task_seconds=3600,background_tests=10000,background_batch=4,
             targets=list(tasks),finalize_seconds=reserve)
    write_json(root/"local-plan.json",{"mode":"local_gpu","seconds":seconds,"workers":workers,
              "max_tokens_per_request":max_tokens,"setup_tokens_per_request":setup_tokens,
              "rag":rag,"rag_snapshot":rag_info,"targets":list(tasks),"token_quota":None,
              "model":getattr(backend,"model","injected")})
    output=ContestOutput(root,tasks,include_candidates=True)
    store=output.store
    quota=TokenAccounting(root/"local-token-usage.jsonl")
    model=backend or LocalModel()
    token=bench._contest_store.set(store)
    cpu=None
    result={"stop_reason":"complete"}
    calls=Counter()
    factory_at={}
    blocked=set()
    factory_requests=Counter()
    consecutive_model_errors=0
    preparation_retries=set()
    main_stop=Event()
    try:
        if isinstance(model,LocalModel):
            notify("Checking local model before task preparation")
            try:
                result["model_preflight"]=model.preflight(min(deadline,time.monotonic()+75))
            except Exception as exc:
                result.update(stop_reason="model_preflight_error",model_error=type(exc).__name__+": "+str(exc)[:160])
                notify("Local model preflight failed: "+result["model_error"])
                return result
            notify("Local model ready: "+str(round(model.rate,1))+" estimated decode tokens/s")
        cpu=CpuPool(root,tasks,cfg,quota,store,deadline,workers,notify)
        with Sandbox() as main_pool, local_worker(main_pool,main_stop,deadline):
            # Early preparation pass: CPU lanes can work immediately after
            # each validator is installed while GPU prepares the next one.
            setup_budget=preparation_seconds(seconds,max(0,deadline-time.monotonic()),len(tasks),
                                             getattr(model,"rate",14))
            setup_end=min(deadline,time.monotonic()+setup_budget)
            result["setup_budget_s"]=round(setup_budget,3)
            notify(f"Initial judge preparation budget: {setup_budget:.1f}s (shared, adaptive to model speed)")
            for i,(pid,task) in enumerate(tasks.items()):
                if time.monotonic()>=setup_end:
                    break
                remaining=max(1,len(tasks)-i)
                setup_deadline=min(setup_end,time.monotonic()+max(2,(setup_end-time.monotonic())/remaining))
                state=bench.read_state(root,pid)
                state["stage"]="setup"
                bench.save_state(root,pid,state)
                notify(f"[{pid}] local validator preparation")
                request_deadline=setup_deadline-(5 if seconds>=120 else 0)
                status=bench.setup(root,task,cfg,state,quota,
                    lambda msgs,**kw:model.request(msgs,deadline=request_deadline,**kw),
                    setup_deadline,notify)
                state["setup_result"]=status
                state["stage"]="targeted"
                bench.save_state(root,pid,state)
                trace_append(root/"local-events.jsonl",{"task":pid,"event":"setup","status":status})
            while time.monotonic()<deadline-3:
                options=[]
                for pid,task in tasks.items():
                    ids=bench.remaining(root,task,cfg,store)
                    for sid in ids:
                        if sid not in blocked and not store.compile_failure(task,next(s for s in task.solutions if s["id"]==sid)):
                            options.append((calls[pid],calls[sid],pid,sid))
                if not options:
                    break
                _,_,pid,sid=min(options)
                task=tasks[pid]
                slice_end=min(deadline,time.monotonic()+max(20,min(180,(deadline-time.monotonic()))))
                session=bench.session_for(root,task,sid,cfg,"qwen",slice_end,store=store)
                if session.state["finished"] or not session.available():
                    blocked.add(sid)
                    continue
                ready=("validator" in task.supplied or "validator" in session.generated)
                checker_ready=("checker" in task.supplied or "checker" in session.generated
                               or task.judge["comparison"]=="tokens" or session.generated.get("comparison")=="tokens")
                if ((not ready or not checker_ready) and pid not in preparation_retries and seconds>=120
                        and deadline-time.monotonic()>120):
                    state=bench.read_state(root,pid)
                    if state.get("setup_rounds",0)<cfg["setup_rounds"] and state.get("setup_requests",0)<cfg["setup_rounds"]+1:
                        preparation_retries.add(pid)
                        retry_end=min(deadline-10,time.monotonic()+max(90,min(300,
                            40+2100/max(3,getattr(model,"rate",14)))))
                        notify(f"[{pid}] retrying incomplete judge preparation before targeted work")
                        status=bench.setup(root,task,cfg,state,quota,
                            lambda msgs,**kw:model.request(msgs,deadline=retry_end-5,**kw),
                            retry_end,notify)
                        state["setup_result"]=status
                        bench.save_state(root,pid,state)
                        trace_append(root/"local-events.jsonl",{"task":pid,"event":"setup_retry","status":status})
                        calls[pid]+=1
                        continue
                session.local_gpu=True
                session.defer_generation=True
                session.adaptive_enabled=True
                session.background_submit=lambda p,pid=pid,sid=sid:cpu.submit(pid,sid,p)
                session.tools.pop("stress_test",None)
                trusted_validator="validator" in task.supplied
                if trusted_validator and checker_ready:
                    session.tools.pop("install_judge",None)
                else:
                    session.tools["install_judge"]=(
                        'Repair provisional judge metadata only: {"validator_spec":{...},'
                        '"validator":"Python source","checker":"Python semantic checker",'
                        '"comparison":"tokens or unknown"}. Use one validator format, only include changed fields. '
                        'Never replace supplied components. Repair only a concrete missing guarantee or checker.')
                session.state.update(auto_neighbors=True,auto_rag=True,auto_rag_replay=True)
                snap=cpu.snapshot(pid)
                state=bench.read_state(root,pid)
                session.benchmark_context=bench.task_context(root,task,cfg,state,sid,store)
                session.benchmark_context["cpu_progress"]=snap
                contract=load_contract(root,task)
                if contract:
                    session.benchmark_context["validator_contract"]=contract
                # An optional factory occupies the same GPU stream. Only
                # request one when the task has seen a targeted round and
                # currently has no runnable/queued specialized profile.
                active=snap.get("specialized_active",0)+snap.get("queued",0)+snap.get("specialized_queued",0)
                if (ready and calls[pid]>0 and not active
                        and len(bench.remaining(root,task,cfg,store))>=2
                        and time.monotonic()-factory_at.get(pid,-1e9)>120
                        and deadline-time.monotonic()>45
                        and factory_requests[pid]*3<=calls[pid]):
                    factory_at[pid]=time.monotonic()
                    factory_requests[pid]+=1
                    notify(f"[{pid}] local GPU specialized generator; CPU workers continue")
                    specialized_request(root,task,sid,contract,snap,model,quota,cfg,slice_end,
                                        max_tokens,cpu)
                    calls[pid]+=1
                    continue
                if ready and not active:
                    session.benchmark_context["generator_policy"]="If useful, propose a small reusable generator via generate_and_test; CPU workers will run it. Prefer a complementary family, not generic random inputs."
                session.save()
                q=bench.quota_for(root,pid,cfg,quota,sid)
                notify(f"[{sid}] local GPU round {session.state['rounds']+1}; CPU workers continue")
                status=run_loop(session,quota=q,
                    chat=lambda msgs,**kw:model.request(msgs,deadline=slice_end,**kw),
                    max_rounds=session.state["rounds"]+1,max_tokens=max_tokens,deadline=slice_end,
                    allow_rag=False,allow_coverage=False,allow_diagnostics=False,
                    stop_on_candidate=True)
                calls[pid]+=1;calls[sid]+=1
                trace_append(root/"local-events.jsonl",{"task":pid,"solution":sid,
                             "event":"model_round","status":status["status"]})
                if status["status"]=="api_error":
                    consecutive_model_errors+=1
                    notify("Local model request failed; rotating to another task")
                    if consecutive_model_errors>=3:
                        result["stop_reason"]="local_model_error"
                        notify("Three consecutive model errors; CPU lanes continue")
                        break
                    main_stop.wait(min(2,max(0,deadline-time.monotonic())))
                else:
                    consecutive_model_errors=0
            # If the GPU is done, let active CPU lanes use the remaining search
            # window. Never join at individual task boundaries.
            while cpu and time.monotonic()<deadline and any(bench.remaining(root,t,cfg,store) for t in tasks.values()):
                # Without any usable validator, CPU stress must not run targets.
                if result["stop_reason"]=="local_model_error":
                    if not any("validator" in t.supplied or cpu.snapshot(pid).get("validator_ready")
                               for pid,t in tasks.items()):
                        break
                time.sleep(min(.25,max(0,deadline-time.monotonic())))
    except KeyboardInterrupt:
        result["stop_reason"]="interrupted"
    finally:
        main_stop.set()
        if cpu:
            result["cpu_cleanup_complete"]=cpu.close(final)
            result["cpu"]={pid:cpu.snapshot(pid) for pid in tasks}
        result["preparation"]={pid:{"status":bench.read_state(root,pid).get("setup_result","not_started"),
                                    **bench.read_state(root,pid).get("judge_preparation",{})}
                               for pid in tasks}
        bench._contest_store.reset(token)
        # Incremental strict/candidate ZIPs are already durable. Best-effort
        # is deliberately NOT generated: unknown/rejected inputs are not valid.
        result.update(score=summarize(tasks,store),usage=quota.summary(),
                      archive_coverage={"verified":len(output.strict),
                                        "candidates":len(output.provisional),
                                        "unverified":len(output.unverified),
                                        "unique":len(set(output.strict)|set(output.provisional)|set(output.unverified))},
                      judge_metadata={pid:{"supplied_validator":"validator" in task.supplied,
                                           "supplied_checker":"checker" in task.supplied,
                                           "declared_comparison":task.judge["comparison"],
                                           "trusted":task.trusted}
                                      for pid,task in tasks.items()},
                      specialized_requests=dict(factory_requests),
                      elapsed_s=round(time.monotonic()-start,3))
        if time.monotonic()>=deadline and result["stop_reason"]=="complete":
            result["stop_reason"]="deadline"
        write_json(root/"local-report.json",result)
        notify("STOP: "+result["stop_reason"]+" SCORE: "+json.dumps({k:v for k,v in result["score"].items() if k!="solutions"}))
    return result


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    source=parser.add_mutually_exclusive_group()
    source.add_argument("--manifest",type=Path)
    source.add_argument("--task-folder",type=Path,default=None)
    parser.add_argument("--run",type=Path)
    parser.add_argument("--seconds",type=int,default=3600)
    parser.add_argument("--workers",type=int,default=2)
    parser.add_argument("--backend",choices=("auto","ollama","llama"),default="auto")
    parser.add_argument("--model")
    parser.add_argument("--context",type=int,default=8192)
    parser.add_argument("--max-tokens",type=int,default=4096)
    parser.add_argument("--setup-tokens",type=int,default=4096)
    parser.add_argument("--no-thinking",action="store_true")
    parser.add_argument("--no-rag",action="store_true")
    parser.add_argument("--reviewed-fixtures",action="store_true",
                        help="use existing reviewed judge metadata only for exact bundled fixtures (not a blind benchmark)")
    parser.add_argument("--rag-home",type=Path)
    parser.add_argument("tasks",nargs="*")
    args=parser.parse_args(argv)
    if not 1<=args.seconds<=86400 or not 1<=args.workers<=8 or not 2048<=args.context<=65536:
        parser.error("invalid seconds/workers/context")
    if not 1<=args.max_tokens<=args.context or not 1<=args.setup_tokens<=4096:
        parser.error("invalid per-request generation limits")
    if args.rag_home:
        os.environ["AVITOHACK_RETRIEVAL_HOME"]=str(args.rag_home.expanduser().resolve())
    elif (Path.home()/"avitohack-rag-expanded"/"index"/"codehacks.sqlite").is_file():
        os.environ.setdefault("AVITOHACK_RETRIEVAL_HOME",str(Path.home()/"avitohack-rag-expanded"))
    # Restrict CPU-only retrieval and numerical libraries in this process,
    # leaving CPU cores available for local inference and isolated judging.
    os.environ.setdefault("AVITOHACK_EMBED_THREADS","1")
    os.environ["OPENBLAS_NUM_THREADS"]="1"
    os.environ["OMP_NUM_THREADS"]="1"
    from .launch import manifest_from_folder,write_json
    from evaluation.external import load_manifest
    root=args.run or Path("results")/("local-gpu-"+time.strftime("%Y%m%d-%H%M%S"))
    manifest=args.manifest
    if manifest is None:
        folder=args.task_folder or Path("data/problems")
        manifest=root/"local-manifest.json"
        data=manifest_from_folder(folder,2,256,include_reference=True)
        if args.reviewed_fixtures:
            from evaluation.reviewed_manifest import attach_reviewed_fixtures
            matched=attach_reviewed_fixtures(data)
            print("Reviewed fixtures:",",".join(matched) or "none",flush=True)
        write_json(manifest,data)
    elif args.reviewed_fixtures:
        parser.error("--reviewed-fixtures requires numbered task folders, not --manifest")
    tasks=load_manifest(manifest,trust_judge=True)
    if args.tasks:
        if len(set(args.tasks))!=len(args.tasks) or any(t not in tasks for t in args.tasks):
            parser.error("unknown or repeated task ID")
        tasks={t:tasks[t] for t in args.tasks}
    # Prevent two local-mode processes from sharing the GPU request stream.
    lock_path=Path.home()/".cache"/"avitohack-local-gpu.lock"
    lock_path.parent.mkdir(parents=True,exist_ok=True)
    with lock_path.open("a") as lock:
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: parser.error("another local GPU run already owns the model")
        try:
            selected,name,context=resolve_backend(args.backend,args.model,args.context)
        except Exception as exc:
            parser.error("local backend preflight: "+str(exc)[:200])
        model=LocalModel(selected,name,context,thinking=not args.no_thinking)
        print("Backend:",selected,"context:",context,flush=True)
        print("Run directory:",root,flush=True)
        result=run(root,tasks,seconds=args.seconds,workers=args.workers,backend=model,
            rag=not args.no_rag,max_tokens=args.max_tokens,setup_tokens=args.setup_tokens,
            notify=lambda message:print(message,flush=True))
        if result.get("stop_reason")=="model_preflight_error":
            raise SystemExit(2)


if __name__=="__main__":
    main()
