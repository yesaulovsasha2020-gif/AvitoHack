"""Shared reusable generator: all submitted code runs inside Docker."""
import json
from pathlib import Path
import sandbox

MAX_CODE=24000
MAX_CASES=64
MAX_INPUT=4000000


def generate(code,seed,count):
    if not isinstance(code,str) or not 1<=len(code)<=MAX_CODE:
        return None,{"status":"generator_error","reason":"invalid generator source length"}
    if type(seed) is not int or not 0<=seed<=2**31-1 or type(count) is not int or not 1<=count<=MAX_CASES:
        return None,{"status":"generator_error","reason":"invalid seed or count"}
    library=Path(__file__).with_name("stress_templates.py").read_text(encoding="utf-8")
    wrapper=("import types as _types\nstress=_types.ModuleType('stress')\n"
             "exec(compile("+repr(library)+",'stress_templates.py','exec'),stress.__dict__)\n"
             "seed="+str(seed)+"\ncount="+str(count)+"\n"
             "exec(compile("+repr(code)+",'generator.py','exec'),globals())\n")
    r=sandbox.run_script(wrapper,timeout_s=8,memory_mb=256)
    if r["status"]!="OK":
        return None,{"status":"generator_error","execution":r["status"],
                     "stderr":(r.get("stderr") or "")[-1000:]}
    try:
        cases=json.loads(r["stdout"])
        if not isinstance(cases,list) or not 1<=len(cases)<=count or any(
            not isinstance(x,str) or len(x.encode("utf-8"))>MAX_INPUT for x in cases):
            raise ValueError
    except (ValueError,TypeError,UnicodeError):
        return None,{"status":"generator_error","reason":"stdout must be JSON array of 1..count valid UTF-8 input strings"}
    return list(dict.fromkeys(cases)),{"status":"generated","requested":count,"unique":len(set(cases))}
