"""Reusable generator adapter. Source inspection and execution stay in Docker."""
import json
from pathlib import Path
import sandbox

MAX_CODE=24000
MAX_CASES=64
MAX_INPUT=4000000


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


def generate(code,seed,count,*,templates=True,size=None):
    if type(seed) is not int or not 0<=seed<=2**31-1 or type(count) is not int or not 1<=count<=MAX_CASES:
        return None,{"status":"generator_error","reason":"invalid seed or count"}
    if size is not None and (type(size) is not int or not 1<=size<=1000000):
        return None,{"status":"generator_error","reason":"size must be an integer in 1..1000000"}
    library=Path(__file__).with_name("stress_templates.py").read_text(encoding="utf-8") if templates else None
    options={"size":size} if size is not None else {}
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
