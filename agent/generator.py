"""Reusable generator adapter. Source inspection and execution stay in Docker."""
import json
from pathlib import Path
import sandbox

MAX_CODE=24000
MAX_CASES=64
MAX_INPUT=4000000
MODES={"exhaustive","random","boundary","structured","stress"}


def profiles(value):
    """Bounded model-proposed schedules, never proof of legal sizes."""
    if value is None:
        return []
    if not isinstance(value,list) or len(value)>8:
        raise ValueError("profiles must be a list of at most 8 mode/size objects")
    result=[]
    for row in value:
        if not isinstance(row,dict) or set(row)-{"mode","size"}:
            raise ValueError("profile requires only optional mode and size")
        mode=row.get("mode");size=row.get("size")
        if mode is not None and (not isinstance(mode,str) or mode not in MODES):
            raise ValueError("unsupported generator mode")
        if size is not None and (type(size) is not int or not 1<=size<=1000000):
            raise ValueError("profile size must be in 1..1000000")
        item={k:v for k,v in (("mode",mode),("size",size)) if v is not None}
        if item not in result:
            result.append(item)
    return result


def _request(code, **options):
    if not isinstance(code,str) or not 1<=len(code)<=MAX_CODE:
        return {"status":"generator_error","reason":"invalid generator source length"}
    harness=Path(__file__).with_name("generator_harness.py").read_text(encoding="utf-8")
    result=sandbox.run_script(harness,json.dumps(dict(code=code,**options)),timeout_s=8,memory_mb=256)
    if result["status"]!="OK":
        return {"status":"generator_error","execution":result["status"],
                "stderr":(result.get("stderr") or "")[-1000:]}
    try:
        response=json.loads(result["stdout"])
        if not isinstance(response,dict):
            raise ValueError
        return response
    except (ValueError,TypeError,RecursionError):
        return {"status":"generator_error","reason":"generator adapter produced no complete JSON response"}


def inspect_source(code):
    return _request(code,mode="inspect")


def generate(code,seed,count,*,templates=True,size=None,mode=None):
    if type(seed) is not int or not 0<=seed<=2**31-1 or type(count) is not int or not 1<=count<=MAX_CASES:
        return None,{"status":"generator_error","reason":"invalid seed or count"}
    if size is not None and (type(size) is not int or not 1<=size<=1000000):
        return None,{"status":"generator_error","reason":"size must be an integer in 1..1000000"}
    library=Path(__file__).with_name("stress_templates.py").read_text(encoding="utf-8") if templates else None
    options={"size":size} if size is not None else {}
    if mode is not None:
        if not isinstance(mode,str) or mode not in MODES:
            return None,{"status":"generator_error","reason":"unsupported generator mode"}
        options["profile_mode"]=mode
    response=_request(code,mode="generate",seed=seed,count=count,library=library,**options)
    if "cases" not in response:
        return None,response
    cases=response["cases"]
    if not isinstance(cases,list) or not 1<=len(cases)<=count or any(not isinstance(x,str) for x in cases):
        return None,{"status":"generator_error","reason":"invalid adapter case list"}
    try:
        sizes=[len(x.encode("utf-8")) for x in cases]
    except UnicodeError:
        return None,{"status":"generator_error","reason":"invalid UTF-8 generated input"}
    if max(sizes)>MAX_INPUT or sum(sizes)>8_000_000 or not isinstance(response.get("info"),dict):
        return None,{"status":"generator_error","reason":"invalid adapter input size or metadata"}
    return cases,response["info"]


def generate_from_contract(contract,seed,count,*,size=None,mode="random",family="auto"):
    """Generate ready candidate inputs from structured validator constraints.

    Unlike generate(), this path uses trusted generation code, not a model-
    written script. It does not execute validators, solvers, or the judge.
    The controller must submit the returned candidates to ordinary validation.
    """
    from .constraint_stress import generate_report
    try:
        report=generate_report(contract,seed,count,size=size,mode=mode or "random",family=family)
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError,RecursionError) as exc:
        return None,{"status":"generator_error","reason":str(exc)[:400],"validation":"not_run"}
    cases=report.pop("cases")
    report.update(status="generated" if cases else "generator_error",
                  produced=len(cases),unique=len(cases),returned=len(cases),
                  truncated=len(cases)<count,source="validator_contract")
    if not cases:
        report["reason"]="no input constructed within contract and generation limits"
        return None,report
    return cases,report
