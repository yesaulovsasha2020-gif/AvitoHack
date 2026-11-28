"""Small declarative Code Mode for trusted, local contest tools.

No Python/JS execution, filesystem, network, shell, or dynamic imports from
model data. All judge operations go through the existing Session.call.
"""
import json
import re
import time

ALLOWED_TOOLS = frozenset({
    "find_hash_collision", "find_double_hash_collision", "aggregate_examples",
    "try_test", "try_tests",
})
MAX_STEPS = 4
MAX_BYTES = 32768
MAX_DEPTH = 12
MAX_NODES = 1024
MAX_SECONDS = 12
TERMINAL = frozenset({"verified", "budget_exceeded", "tool_error",
                      "invalid_tool_call", "invalid", "generator_error"})
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,31}\Z")

DESCRIPTION = (
    'Run 1..4 sequential local tool calls, resolving previous results in args. '
    'Allowed: find_hash_collision, find_double_hash_collision, aggregate_examples, try_test, try_tests. '
    'Example {"steps":[{"id":"h","tool":"find_hash_collision","args":{"base":31,"mod":101,"length":5}},'
    '{"id":"t","tool":"try_test","when":{"ref":["h","status"],"equals":"found"},'
    '"args":{"stdin":{"$concat":[{"$ref":["h","strings",0]},"\\n",{"$ref":["h","strings",1]},"\\n"]}}}]}. '
    'Use actual task format and parameters, not example constants. '
    '$ref reads a previous result by id and key/index; $concat joins strings. '
    'No arbitrary code, loops, nested plans, or external access. Each step consumes normal call budget; '
    'stops on verified/budget/error; skipped steps do not consume calls.'
)


class PlanError(ValueError):
    pass


def _bounded(value):
    try:
        raw = json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",",":"))
    except (TypeError, ValueError, RecursionError):
        raise PlanError("invalid JSON value")
    if len(raw) > MAX_BYTES:
        raise PlanError("plan or resolved arguments exceed size limit")
    return value


def _path(path, known):
    if (not isinstance(path,list) or not 1 <= len(path) <= 8
            or not isinstance(path[0],str) or path[0] not in known):
        raise PlanError("reference must start with an earlier step id")
    for item in path[1:]:
        if not (isinstance(item,str) and 1 <= len(item) <= 128
                or type(item) is int and 0 <= item <= 10000):
            raise PlanError("invalid reference path")


def _expression(value, known, count, depth=0):
    count[0] += 1
    if depth > MAX_DEPTH or count[0] > MAX_NODES:
        raise PlanError("expression too complex")
    if isinstance(value,dict):
        if "$ref" in value or "$concat" in value:
            if set(value)=={"$ref"}:
                _path(value["$ref"],known)
                return
            if set(value)=={"$concat"}:
                items=value["$concat"]
                if not isinstance(items,list) or not 1<=len(items)<=64:
                    raise PlanError("concat needs 1..64 expressions")
                for item in items:
                    _expression(item,known,count,depth+1)
                return
            raise PlanError("invalid expression operator")
        for key,item in value.items():
            if not isinstance(key,str) or key.startswith("$"):
                raise PlanError("invalid argument key")
            _expression(item,known,count,depth+1)
    elif isinstance(value,list):
        for item in value:
            _expression(item,known,count,depth+1)
    elif value is not None and type(value) not in (str,int,float,bool):
        raise PlanError("invalid expression value")


def validate(args, enabled=ALLOWED_TOOLS):
    _bounded(args)
    if not isinstance(args,dict) or set(args)!={"steps"}:
        raise PlanError("expected object with steps")
    steps=args["steps"]
    if not isinstance(steps,list) or not 1<=len(steps)<=MAX_STEPS:
        raise PlanError("expected 1..4 steps")
    known=set()
    count=[0]
    for step in steps:
        if not isinstance(step,dict) or not {"id","tool","args"}<=set(step) or set(step)-{"id","tool","args","when"}:
            raise PlanError("invalid step fields")
        key,tool=step["id"],step["tool"]
        if not isinstance(key,str) or not NAME.fullmatch(key) or key in known:
            raise PlanError("step ids must be unique identifiers")
        if not isinstance(tool,str) or tool not in ALLOWED_TOOLS or tool not in enabled:
            raise PlanError("tool is not permitted in Code Mode")
        if not isinstance(step["args"],dict):
            raise PlanError("step args must be an object")
        _expression(step["args"],known,count)
        if "when" in step:
            when=step["when"]
            if not isinstance(when,dict) or set(when)!={"ref","equals"} or type(when["equals"]) not in (str,int,bool,type(None)):
                raise PlanError("invalid when condition")
            _path(when["ref"],known)
        known.add(key)
    return steps


def _read(path, results):
    value=results[path[0]]
    for key in path[1:]:
        if isinstance(value,dict) and isinstance(key,str) and key in value:
            value=value[key]
        elif isinstance(value,list) and type(key) is int and key<len(value):
            value=value[key]
        else:
            raise PlanError("reference path unavailable")
    return value


def _resolve(value,results):
    if isinstance(value,dict):
        if "$ref" in value:
            return _bounded(_read(value["$ref"],results))
        if "$concat" in value:
            parts=[]
            size=0
            for item in value["$concat"]:
                part=_resolve(item,results)
                if not isinstance(part,str):
                    raise PlanError("concat operands must be strings")
                size+=len(part)
                if size>MAX_BYTES:
                    raise PlanError("concat exceeds size limit")
                parts.append(part)
            return _bounded("".join(parts))
        out={}
        for key,item in value.items():
            out[key]=_resolve(item,results)
            _bounded(out)
        return out
    if isinstance(value,list):
        out=[]
        for item in value:
            out.append(_resolve(item,results))
            _bounded(out)
        return out
    return value


def execute(args, call, *, enabled=ALLOWED_TOOLS, available=lambda:True,
            solved=lambda:False, clock=time.monotonic, stop_on_candidate=True):
    """Run only named trusted callbacks; retain results for this plan alone."""
    try:
        steps=validate(args,enabled)
    except PlanError as exc:
        return {"status":"invalid_tool_call","reason":str(exc),"steps":[]}
    results={}
    summaries=[]
    deadline=clock()+MAX_SECONDS
    last=None
    last_tool=None
    for step in steps:
        key,tool=step["id"],step["tool"]
        if solved():
            break
        if not available() or clock()>=deadline:
            return {"status":"budget_exceeded","reason":"plan/session budget","steps":summaries}
        try:
            if "when" in step:
                condition=step["when"]
                value=_read(condition["ref"],results)
                expected=condition["equals"]
                if type(value) is not type(expected) or value!=expected:
                    results[key]={"status":"skipped"}
                    summaries.append({"id":key,"tool":tool,"status":"skipped"})
                    continue
            resolved=_resolve(step["args"],results)
            if not isinstance(resolved,dict):
                raise PlanError("resolved args must be an object")
        except PlanError as exc:
            return {"status":"invalid_tool_call","reason":str(exc),"steps":summaries}
        result=call(tool,resolved)
        if not isinstance(result,dict) or not isinstance(result.get("status"),str):
            return {"status":"tool_error","reason":"invalid callback result","steps":summaries}
        try:
            _bounded(result)
        except PlanError:
            return {"status":"tool_error","reason":"callback result too large","steps":summaries}
        if result["status"]=="verified" and tool not in ("try_test","try_tests"):
            return {"status":"tool_error","reason":"non-judge returned verified","steps":summaries}
        results[key]=result
        last=result
        last_tool=tool
        summaries.append({"id":key,"tool":tool,"status":result["status"]})
        if result["status"] in TERMINAL or (stop_on_candidate and result["status"]=="candidate") or solved():
            break
    if last is None:
        return {"status":"ok","steps":summaries,"reason":"no step executed"}
    # Only the existing judge can return verified. Mathematical found is not WA.
    status=last["status"]
    if status=="found":
        status="ok"
    response={"status":status,"steps":summaries,"last_tool":last_tool}
    # Preserve the actual judge feedback / collision pair, not all intermediate data.
    for field in ("verdict","input_id","input_preview","actual","expected","checked",
                  "counts","requested","produced","unique","unprocessed_unique","invalid_example",
                  "input_format_hint","validation_status","verified_solutions","reason","hashes","strings","method",
                  "attempts","examples","verified_collision","hits","all_verified_solutions",
                  "candidate_count","samples","evidence","cpu_s","stderr","previous_status"):
        if field in last:
            response[field]=last[field]
    return response
