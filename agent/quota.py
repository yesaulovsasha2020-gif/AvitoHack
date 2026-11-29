"""Conservative persistent Qwen quota accounting; no live API requests here."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import time
import uuid

from evaluation.storage import atomic_bytes

DEFAULT_PATH = Path.home()/".local/state/avitohack/night-quota.json"
OUTPUT_LIMIT = 200_000
BENCHMARK_TOTAL_LIMIT = 400_000
INPUT_LIMIT = 1_997_645
INPUT_HOUR = 450_000
OUTPUT_HOUR = 500_000
TASK_TOTAL_DEFAULT = 35_000
TASK_INPUT_DEFAULT = 60_000
TASK_OUTPUT_DEFAULT = 20_000
TEAM_CLOSED_STAGE_INPUT_TARGET = 500_000
TEAM_CLOSED_STAGE_OUTPUT_TARGET = 500_000


def budget_profile():
    """Report configured local caps separately from the team's announced target."""
    return {
        "configured_enforcement": {
            "development_output_total": OUTPUT_LIMIT,
            "benchmark_input_plus_output_total": BENCHMARK_TOTAL_LIMIT,
            "global_input_total": INPUT_LIMIT,
            "hourly_input": INPUT_HOUR,
            "hourly_output": OUTPUT_HOUR,
            "per_task_total_default": TASK_TOTAL_DEFAULT,
            "per_task_input_default": TASK_INPUT_DEFAULT,
            "per_task_output_default": TASK_OUTPUT_DEFAULT,
        },
        "team_closed_stage_target": {
            "input": TEAM_CLOSED_STAGE_INPUT_TARGET,
            "output": TEAM_CLOSED_STAGE_OUTPUT_TARGET,
        },
        "team_target_enforced_by_this_harness": False,
        "quota_history_reset": False,
        "note": ("The listed historical caps apply to development and benchmark runs without explicit budgets. "
                 "Explicit benchmark budgets use only that run and its configured scopes. "
                 "Provider limits and traffic from other team members are outside this accounting."),
    }




class QuotaExceeded(RuntimeError):
    pass


class Quota:
    """Reserve before sending. Uncertain/failed requests retain reservations.

    A lock and a separate atomic state file cover all run dirs/processes using
    this path. This tracks Night only; other team traffic is not observable.
    """
    def __init__(self,path=DEFAULT_PATH,*,output_limit=OUTPUT_LIMIT,clock=time.time,run_budget=None):
        self.path=Path(path).expanduser()
        self.path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.lock=self.path.with_suffix(".lock")
        if type(output_limit) is not int or not 1<=output_limit<=OUTPUT_LIMIT:
            raise ValueError("output budget must be 1..200000")
        self.output_limit=output_limit
        self.clock=clock
        self.run_budget=run_budget
        if run_budget is not None:
            scope,inp,out=run_budget
            if (not scope.startswith("benchmark:") or
                    any(type(cap) is not int or cap<1 for cap in (inp,out))):
                raise ValueError("invalid explicit run budget")

    @contextmanager
    def _locked(self):
        fd=os.open(self.lock,os.O_CREAT|os.O_RDWR,0o600)
        with os.fdopen(fd,"r+") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            state=json.loads(self.path.read_text()) if self.path.exists() else {"requests":[]}
            yield state
            atomic_bytes(self.path,json.dumps(state,separators=(",",":")).encode())

    def _totals(self,state):
        now=self.clock()
        rows=state["requests"]
        hourly=[r for r in rows if now-r["at"]<3600]
        return {"input":sum(r["input"] for r in rows),
                "output":sum(r["output"] for r in rows),
                "input_hour":sum(r["input"] for r in hourly),
                "output_hour":sum(r["output"] for r in hourly),
                "requests":len(rows),"uncertain":sum(r["status"]!="settled" for r in rows)}

    def summary(self):
        with self._locked() as state:
            sums=self._totals(state)
        return dict(sums,output_limit=self.output_limit,
                    output_left=max(0,self.output_limit-sums["output"]),
                    input_left=max(0,INPUT_LIMIT-sums["input"]),
                    input_hour_left=max(0,INPUT_HOUR-sums["input_hour"]))

    def reserve(self,messages,max_tokens,*,scopes=None):
        if type(max_tokens) is not int or max_tokens<1:
            raise ValueError("invalid max_tokens")
        # No local exact model tokenizer: reserve serialized UTF-8 bytes plus
        # framing margin. Actual usage replaces this estimate when available.
        size=len(json.dumps(messages,ensure_ascii=False).encode("utf-8"))
        estimate=size+512
        # Run-wide reservations use the full byte bound. For a task
        # scope use a deliberately padded estimate calibrated against actual
        # prompt usage (historical max observed ~0.306 tokens per byte).
        # Actual provider usage, not the estimate, is charged after settling.
        task_estimate=min(estimate,(55*size+99)//100+768)
        with self._locked() as state:
            explicit=self.run_budget is not None
            if explicit:
                scope,inp,out=self.run_budget
                if scope not in (scopes or {}):
                    raise QuotaExceeded("explicit run budget requires matching benchmark scope")
                rows=[r for r in state["requests"] if scope in r.get("scopes",[])]
                if estimate>inp-sum(r["input"] for r in rows):
                    raise QuotaExceeded("run input quota exhausted")
                cap=min(max_tokens,out-sum(r["output"] for r in rows))
            else:
                totals=self._totals(state)
                if estimate>min(INPUT_LIMIT-totals["input"],INPUT_HOUR-totals["input_hour"]):
                    raise QuotaExceeded("input quota reservation would exceed limit")
                cap=min(max_tokens,self.output_limit-totals["output"],OUTPUT_HOUR-totals["output_hour"])
            if cap<1:
                raise QuotaExceeded("output quota exhausted")
            # Count all real task-oriented benchmark runs, including legacy
            # benchmark scopes created before the combined cap existed.
            if not explicit and any(k.startswith("benchmark:") for k in (scopes or {})):
                used=sum(r["input"]+r["output"] for r in state["requests"]
                         if any(k.startswith("benchmark:") for k in r.get("scopes",[])))
                cap=min(cap,BENCHMARK_TOTAL_LIMIT-used-estimate)
                if cap<1:
                    raise QuotaExceeded("combined benchmark quota exhausted")
            # Scope limits are checked atomically with the global reservation.
            # They include uncertain requests and survive restart.
            for scope,limits in (scopes or {}).items():
                rows=[r for r in state["requests"] if scope in r.get("scopes",[])]
                scoped_estimate=task_estimate if scope.startswith("benchmark:") and ":task:" in scope else estimate
                if "input" in limits and scoped_estimate>limits["input"]-sum(r["input"] for r in rows):
                    raise QuotaExceeded("scope input: "+scope)
                if "total" in limits:
                    cap=min(cap,limits["total"]-scoped_estimate-sum(r["input"]+r["output"] for r in rows))
                    if cap<1:
                        raise QuotaExceeded("scope total: "+scope)
                if "output" in limits:
                    cap=min(cap,limits["output"]-sum(r["output"] for r in rows))
                    if cap<1:
                        raise QuotaExceeded("scope output: "+scope)
            key=uuid.uuid4().hex
            row=dict(id=key,at=self.clock(),input=estimate,output=cap,status="reserved")
            if scopes:
                row["scopes"]=list(scopes)
            state["requests"].append(row)
        return key,cap

    def benchmark_summary(self):
        with self._locked() as state:
            rows=[r for r in state["requests"]
                  if any(k.startswith("benchmark:") for k in r.get("scopes",[]))]
            inp=sum(r["input"] for r in rows)
            out=sum(r["output"] for r in rows)
            return {"input":inp,"output":out,"total":inp+out,"limit":BENCHMARK_TOTAL_LIMIT,
                    "left":max(0,BENCHMARK_TOTAL_LIMIT-inp-out),
                    "requests":len(rows),"uncertain":sum(r["status"]!="settled" for r in rows)}

    def scoped_summary(self,scope):
        with self._locked() as state:
            rows=[r for r in state["requests"] if scope in r.get("scopes",[])]
            return {"input":sum(r["input"] for r in rows),
                    "output":sum(r["output"] for r in rows),
                    "requests":len(rows),
                    "uncertain":sum(r["status"]!="settled" for r in rows)}

    def settle(self,key,usage=None):
        with self._locked() as state:
            row=next(r for r in state["requests"] if r["id"]==key)
            if row["status"]!="reserved":
                raise ValueError("request already finalized")
            if isinstance(usage,dict):
                inp,out=usage.get("prompt_tokens"),usage.get("completion_tokens")
            else:
                inp,out=getattr(usage,"prompt_tokens",None),getattr(usage,"completion_tokens",None)
            if type(inp) is int and type(out) is int and inp>=0 and out>=0:
                row.update(input=inp,output=out,status="settled")
            else:
                row["status"]="uncertain"
