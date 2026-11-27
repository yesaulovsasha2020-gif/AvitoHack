"""Coverage feedback for the LLM; never a correctness verdict."""
import hashlib
import json
from pathlib import Path

MAX_CODE = 256 * 1024
MAX_INPUT = 1024 * 1024
MAX_BATCH = 8
MAX_REPORT = 4 * 1024 * 1024


def _clean_run(run, line_count):
    if not isinstance(run,dict) or run.get("status")!="observed":
        return {"status":"unavailable"}
    def lines(values):
        return {x for x in values if type(x) is int and 1<=x<=line_count}
    try:
        possible=lines(run["lines"])
        hits=lines(run["hit_lines"]) & possible
        branches={}
        for b in run["branches"]:
            key,line,hit=b["id"],b["line"],b["hit"]
            if isinstance(key,str) and len(key)<=128 and type(line) is int and 1<=line<=line_count and type(hit) is bool:
                if key in branches and branches[key]["line"]!=line:
                    raise ValueError("conflicting branch id")
                branches[key]={"id":key,"line":line,"hit":hit or branches.get(key,{}).get("hit",False)}
        if not possible:
            return {"status":"unavailable"}
        return {"status":"observed","lines":sorted(possible),"hit_lines":sorted(hits),
                "branches":list(branches.values()),
                "execution":run.get("execution") if run.get("execution") in ("ok","nonzero_exit","timeout") else "unknown"}
    except (KeyError,TypeError,ValueError):
        return {"status":"unavailable"}


def collect(code, language, inputs, *, per_test_timeout=4, runner=None):
    """Collect per-input coverage through the team's isolated sandbox.

    runner is a trusted dependency injection hook matching sandbox.run_script.
    No unisolated execution fallback. Coverage overhead is NOT judge timing.
    """
    aliases={"cpp":"cpp","c++":"cpp","python":"python","py":"python","python3":"python"}
    lang=aliases.get(language.lower()) if isinstance(language,str) else None
    if not lang or not isinstance(code,str) or len(code.encode("utf-8"))>MAX_CODE:
        raise ValueError("unsupported language or code size")
    if not isinstance(inputs,(list,tuple)) or not 1<=len(inputs)<=MAX_BATCH:
        raise ValueError("provide 1..8 test inputs")
    if any(not isinstance(x,str) or len(x.encode("utf-8"))>MAX_INPUT for x in inputs):
        raise ValueError("invalid input or input too large")
    if not isinstance(per_test_timeout,(int,float)) or not 0<per_test_timeout<=8:
        raise ValueError("per_test_timeout must be 0..8 seconds")
    if runner is None:
        try:
            from sandbox import run_script
            runner=run_script
        except ImportError:
            return {"status":"unavailable","reason":"Merge feature/sandbox first","runs":[]}
    script=Path(__file__).with_name("harness.py").read_text(encoding="utf-8")
    request=json.dumps({"code":code,"language":lang,"inputs":list(inputs),"per_test_timeout":per_test_timeout})
    try:
        raw=runner(script,request,timeout_s=min(120,35+len(inputs)*(per_test_timeout+5)),memory_mb=768)
        if raw.get("status")!="OK":
            return {"status":"unavailable","reason":"sandbox coverage run failed","runs":[]}
        stdout=raw.get("stdout","")
        if len(stdout)>MAX_REPORT:
            return {"status":"unavailable","reason":"oversized report","runs":[]}
        parsed=json.loads(stdout)
        if parsed.get("status")!="ok" or len(parsed.get("runs",[]))!=len(inputs):
            return {"status":"unavailable","reason":"no complete coverage batch","runs":[]}
        n=len(code.splitlines())
        return {"status":"ok","runs":[_clean_run(x,n) for x in parsed["runs"]]}
    except (OSError,ValueError,TypeError,AttributeError,NotImplementedError):
        return {"status":"unavailable","reason":"coverage backend unavailable","runs":[]}


class CoverageTracker:
    """One tracker per exact source + language; use only advisory feedback."""
    def __init__(self,code,language):
        self.code=code
        self.language=language
        self.source_id=hashlib.sha256((language+"\0"+code).encode()).hexdigest()
        self.lines=set()
        self.hits=set()
        self.branches={}
        self.branch_hits=set()
        self.observed=0

    def update(self, run):
        run=_clean_run(run,len(self.code.splitlines()))
        if run["status"]!="observed":
            return {"new_lines":0,"new_branches":0}
        lines=set(run["hit_lines"])
        taken={b["id"] for b in run["branches"] if b["hit"]}
        new={"new_lines":len(lines-self.hits),"new_branches":len(taken-self.branch_hits)}
        self.lines.update(run["lines"])
        self.hits.update(lines)
        self.branches.update({b["id"]:b["line"] for b in run["branches"]})
        self.branch_hits.update(taken)
        self.observed+=1
        return new

    def feedback(self,max_items=12):
        """Compact missing branch/line hints, bounded by item count."""
        if not 1<=max_items<=30:
            raise ValueError("max_items must be 1..30")
        source=self.code.splitlines()
        hit_branch_lines={self.branches[k] for k in self.branch_hits if k in self.branches}
        missing=sorted((k for k in self.branches if k not in self.branch_hits),
                       key=lambda k:(self.branches[k] not in hit_branch_lines,self.branches[k],k))
        hints=[{"line":self.branches[k],"branch_id":k,"code":source[self.branches[k]-1].strip()[:160]} for k in missing[:max_items]]
        return {"observed_runs":self.observed,"lines_hit":len(self.hits),"lines_total":len(self.lines),
                "branches_hit":len(self.branch_hits),"branches_total":len(self.branches),
                "missing_branches":hints,"missing_lines":sorted(self.lines-self.hits)[:max_items]}
