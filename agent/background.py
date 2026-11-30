"""Opt-in long-lived generator factory. The controller still owns every judge call."""
import time
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Thread

from . import adaptive
from .generator import MAX_CODE
from .protocol import completion_content
from .quota import BENCHMARK_TOTAL_LIMIT, QuotaExceeded
from .session import dump, trace_append
from .setup_protocol import parse_setup

MIN_REQUEST_SECONDS=30
REFRESH_SECONDS=45
EMPTY_REFRESH_SECONDS=10


def runner_for(ctx):
    for sid in ctx.remaining():
        runner=ctx.session(sid)
        if not runner.available():
            continue
        if (hasattr(runner,"generated") and not ctx.cfg.get("closed_contest") and not
                (ctx.task.supplied.get("validator") or runner.generated.get("validator"))):
            continue
        return runner
    return None


def cooldown(ctx):
    active=any(not p.get("stopped") for p in ctx.state["profiles"].values())
    return REFRESH_SECONDS if active else EMPTY_REFRESH_SECONDS


def allowed(ctx):
    if ctx.cfg.get("closed_contest") and ctx.state.get("factory_requests",0)>=4:
        return False
    return (ctx.deep and not ctx.api_error and not ctx.state.get("factory_api_error")
            and not ctx.state.get("factory_budget_blocked")
            and ctx.state["attempted"]<ctx.cfg["background_tests"]
            and ctx.deadline-time.monotonic()>=MIN_REQUEST_SECONDS
            and bool(ctx.remaining())
            and (len(ctx.state["sources"])<ctx.source_limit
                 or adaptive.source_victim(ctx.state) is not None))


def factory_quota(ctx):
    from .bench import ScopedQuota, scope_root, scope_for
    percent=ctx.cfg["background_llm_percent"]
    root=scope_root(ctx.root); task=scope_for(ctx.root,ctx.task.id)
    caps={k:ctx.cfg["task_"+k] for k in ("input","output","total")}
    sub={k:v*percent//100 for k,v in caps.items()}
    explicit=ctx.quota.run_budget
    if explicit:
        run_caps={"input":explicit[1]*percent//100,"output":explicit[2]*percent//100}
    else:
        run_caps={"total":BENCHMARK_TOTAL_LIMIT*percent//100,
                  "output":ctx.quota.output_limit*percent//100}
    return ScopedQuota(ctx.quota,{root:{},task:caps,root+":background":run_caps,
                                 task+":background":sub})


def messages(ctx):
    from .bench import task_samples
    system=(
        "Write one reusable generator for differential testing of ONE programming contest task. "
        "Return only complete JSON: {\"generator\":\"Python source\",\"profiles\":[{\"mode\":\"random\",\"size\":5}]}. "
        "Define generate(seed,count,size=None,mode='random') returning 1..count complete valid stdin strings. "
        "Profiles are optional; only declare legal sizes/modes supported by your function. "
        "Use random.Random(seed); vary seed, do not repeat fixed prefixes. For exhaustive use seed as the start rank "
        "and count as batch length. Prefer many cheap small inputs, a tiny domain exhaustive enumeration, "
        "special structures, or boundary values on small inputs. Only stress profiles should be large. "
        "Follow every constraint, invariant and input format; do not generate output, reference code, validators, "
        "or run external programs. No files or network. Input validity comes from the statement. "
        "Include required empty rows and preserve counts and invariants for each complete stdin. "
        "Do not repeat already tried families. Return short complete executable code. "
        "Available modes: random, exhaustive, structured, boundary, stress. "
        "Optional preloaded helpers: stress.array(n,lo,hi,kind,seed), stress.permutation(n,kind,seed), "
        "stress.edges(n,m,kind,seed), stress.strings(n,alphabet,seed), stress.exhaustive(n,values,limit). "
        "Serialize complete stdin yourself; helpers return fragments."
    )
    summary=ctx.summary()
    # Include aggregate coverage of all families, not full test history.
    all_profiles=list(ctx.state["profiles"].values())
    for retired in ctx.state.get("retired",{}).values():
        all_profiles.extend(retired.get("profiles",{}).values())
    coverage={}
    for p in all_profiles:
        mode=p.get("params",{}).get("mode","random")
        row=coverage.setdefault(mode,{"profiles":0,"valid":0,"hits":0})
        row["profiles"]+=1
        row["valid"]+=p.get("counts",{}).get("valid",0)
        row["hits"]+=len(p.get("hits",[]))
        if ctx.cfg.get("closed_contest"):
            row["unknown"]=row.get("unknown",0)+p.get("counts",{}).get("unknown",0)
            row["distinct_observations"]=row.get("distinct_observations",0)+p.get("novel_observations",0)
            row["elapsed_s"]=round(row.get("elapsed_s",0)+p.get("elapsed_s",0),2)
    # Later requests may focus on one unresolved program, but never include oracle source.
    n=ctx.state.get("factory_requests",0)
    residual=[s for s in ctx.task.solutions if s["id"] in ctx.remaining()]
    payload={"statement":ctx.task.statement,"samples":[x[:800] for x in task_samples(ctx.task)[:2]],
             "remaining":[s["id"] for s in residual],
             "coverage":coverage,"recent_profiles":summary["profiles"],
             "previous_factory_error":ctx.state.get("factory_error"),
             "seconds_left":int(max(0,ctx.deadline-time.monotonic())),
             "next_family":min(adaptive.DEEP_WEIGHTS,
                 key=lambda mode:(coverage.get(mode,{}).get("profiles",0)/adaptive.DEEP_WEIGHTS[mode],
                                  -adaptive.DEEP_WEIGHTS[mode]))}
    from .constraint_validator import load_contract
    contract=load_contract(ctx.root,ctx.task)
    if contract:
        payload["validator_contract"]=contract
    if n and residual:
        target=residual[(n-1)%len(residual)]
        payload["focus"]={"id":target["id"],"language":target["language"],
                          "source_excerpt":target["code"][:2400]}
    return [{"role":"system","content":system},{"role":"user","content":dump(payload)}]


def start(ctx,request):
    if getattr(ctx,"_factory_job",None) is not None or request is None or not allowed(ctx) or runner_for(ctx) is None:
        return False
    if time.time()-ctx.state.get("factory_last_at",0)<cooldown(ctx):
        return False
    from . import model
    q=factory_quota(ctx)
    msgs=messages(ctx)
    try:
        key,cap=q.reserve(msgs,min(1200,ctx.cfg["max_tokens"]))
    except QuotaExceeded:
        ctx.state["factory_budget_blocked"]=q.blocked or "quota"
        ctx._record_event("factory_budget",reason=ctx.state["factory_budget_blocked"])
        ctx.save()
        return False
    ctx.state["factory_last_at"]=time.time()
    ctx.state["factory_requests"]=ctx.state.get("factory_requests",0)+1
    ctx.save()
    number=ctx.state["factory_requests"]
    trace_append(ctx.folder/"factory-requests.jsonl",{"request":number,"reservation_id":key,
                 "messages":msgs,"max_tokens":cap})
    ctx.notify(f"[{ctx.task.id}] background generator request {number} (max {cap} output tokens)")
    request_end=min(ctx.deadline,time.monotonic()+(90 if model.provider()=="ollama" else 45))
    if ctx.cfg.get("closed_contest"):
        future=Future()
        def ask():
            if not future.set_running_or_notify_cancel():
                return
            try:
                result=request(msgs,max_tokens=cap,stream=False,_deadline=request_end)
            except BaseException as exc:
                future.set_exception(exc)
            else:
                future.set_result(result)
        Thread(target=ask,name="contest-generator-llm",daemon=True).start()
    else:
        pool=getattr(ctx,"_factory_pool",None)
        if pool is None:
            pool=ctx._factory_pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix="stress-llm")
        future=pool.submit(request,msgs,max_tokens=cap,stream=False,_deadline=request_end)
    ctx._factory_job=(future,q,key,number)
    return True


def collect(ctx,*,wait=False,accept=True):
    """Only the controller consumes responses, changes state or runs the judge."""
    job=getattr(ctx,"_factory_job",None)
    if job is None:
        return False
    future,q,key,number=job
    if not wait and not future.done():
        return False
    try:
        response=future.result()
    except Exception as exc:
        q.settle(key)
        ctx.state["factory_api_error"]=type(exc).__name__
        ctx._record_event("factory_api_error",reason=type(exc).__name__)
        ctx.save()
        return True
    finally:
        ctx._factory_job=None
    usage=getattr(response,"usage",None)
    q.settle(key,usage)
    content,finish=completion_content(response)
    trace_append(ctx.folder/"factory-responses.jsonl",{"request":number,"response":content,
                 "finish_reason":finish,"usage":{"input":getattr(usage,"prompt_tokens",None),
                 "output":getattr(usage,"completion_tokens",None)}})
    if not accept or not ctx.remaining() or time.monotonic()>=ctx.deadline:
        return True
    try:
        if finish=="length":
            raise ValueError("truncated response: return shorter complete code")
        value=parse_setup(content,generator_only=True)
        if set(value)-{"generator","profiles"} or not value.get("generator"):
            raise ValueError("return generator source and optional profiles only")
        source=value["generator"]
        if len(source)>MAX_CODE:
            raise ValueError("generator too long")
        changed=ctx.register(source,schedule=value.get("profiles"),
                             author={"role":"background_factory","request":number},seed=0)
        if changed:
            ctx.state.pop("factory_error",None)
        else:
            ctx.state["factory_error"]="Source/profile already known or queued; propose a different family."
        ctx._record_event("factory_result",request=number,registered=changed)
    except (ValueError,TypeError,SyntaxError) as exc:
        ctx.state["factory_error"]=str(exc)[:240]
        ctx._record_event("factory_result",request=number,error=ctx.state["factory_error"])
    ctx.save()
    return True


def refresh(ctx,request):
    """Compatibility path when only one API slot is allowed."""
    if not start(ctx,request):
        return False
    future=ctx._factory_job[0]
    while not future.done() and ctx.safe_step():
        pass
    return collect(ctx,wait=True)


def pump(ctx,request=None):
    """Nonblocking two-slot factory; no join on the primary-response path."""
    completed=collect(ctx)
    started=start(ctx,request) if request is not None else False
    return completed or started


def close(ctx):
    """Drain only at a task boundary, account late responses, never apply them."""
    try:
        collect(ctx,wait=True,accept=False)
    finally:
        pool=getattr(ctx,"_factory_pool",None)
        if pool is not None:
            pool.shutdown(wait=True)
            ctx._factory_pool=None


def end_contest_request(ctx):
    """Finish accounting without waiting for an in-flight network request."""
    job=getattr(ctx,"_factory_job",None)
    if job is None or collect(ctx,accept=False):
        return
    future,quota,key,number=job
    future.cancel()
    quota.settle(key)
    ctx._factory_job=None
    ctx._record_event("factory_usage_uncertain",request=number)


def tail(ctx,request=None):
    """Continue until solved, deadline, or genuine exhaustion of useful work."""
    while time.monotonic()<ctx.deadline and ctx.remaining():
        if ctx.state["attempted"]>=ctx.cfg["background_tests"]:
            break
        if ctx.cfg["parallel_llms"]>=2:
            pump(ctx,request)
        elif request is not None and refresh(ctx,request):
            continue
        if ctx.safe_step():
            continue
        if getattr(ctx,"_factory_job",None) is not None:
            time.sleep(min(.02,max(0,ctx.deadline-time.monotonic())))
            continue
        if request is None or not allowed(ctx) or runner_for(ctx) is None:
            break
        # A failed/duplicate proposal may leave no runnable generator. Give
        # the next affordable request its cooldown, without a busy spin.
        wait=cooldown(ctx)-(time.time()-ctx.state.get("factory_last_at",0))
        if wait<=0:
            break
        time.sleep(min(1,wait,max(0,ctx.deadline-time.monotonic())))
