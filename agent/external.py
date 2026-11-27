"""External-task agent, using the same generator, history, coverage and model loop."""
import json
from pathlib import Path
import time

import sandbox
from coverage_engine import CoverageTracker, collect
from evaluation.dataset import digest
from evaluation.external import (source, verify_scripts, validity, check_external, prepare_evidence)
from evaluation.storage import SCORING, atomic_bytes, short
from .session import Session, ToolInputError, dump

NEW_TOOL = (
    "Propose independent isolated judge scripts. "
    '{"validator":"Python code reading exact stdin, printing VALID or INVALID",'
    '"oracle":"Python code reading exact stdin, printing expected output",'
    '"oracle2":"optional independently implemented oracle",'
    '"checker":"optional Python code reading JSON {stdin,actual,expected}, printing ACCEPT or REJECT",'
    '"comparison":"tokens or unknown"}. Include only applicable fields; '
    "proposed judges are provisional, tested on supplied examples, never trusted automatically."
)


class ExternalSession(Session):
    def __init__(self,run_dir,solution_id,*,task,**kwargs):
        super().__init__(run_dir,solution_id,task=task,**kwargs)
        self.tools["install_judge"]=NEW_TOOL
        self.tools["inspect_judge"]='Inspect one generated judge component: {"component":"validator" or "oracle" or "oracle2" or "checker"}.'
        self.judge_folder=self.store.root/"judges"/self.task.id
        self.judge_folder.mkdir(parents=True,exist_ok=True)
        self.shared_path=self.judge_folder/("shared-"+self.task.judge_hash+".json")
        if self.state["config"]["share"] and not self.state.get("judge_revision") and self.shared_path.exists():
            shared=json.loads(self.shared_path.read_text(encoding="utf-8"))
            self.read_revision(shared["judge_revision"])
            self.state.update(shared)
            self.save()

    @property
    def generated(self):
        rev=self.state.get("judge_revision")
        if rev:
            return self.read_revision(rev)
        return {}

    def read_revision(self,rev):
        if not isinstance(rev,str) or len(rev)!=64 or any(c not in "0123456789abcdef" for c in rev):
            raise ValueError("invalid judge revision")
        raw=(self.judge_folder/(rev+".json")).read_bytes()
        if digest(raw)!=rev:
            raise ValueError("judge revision hash mismatch")
        return json.loads(raw)

    def save_revision(self,scripts):
        raw=json.dumps(scripts,ensure_ascii=False,sort_keys=True).encode("utf-8")
        rev=digest(raw)
        path=self.judge_folder/(rev+".json")
        if not path.exists():
            atomic_bytes(path,raw)
        return rev

    def _install(self,args):
        if not args or set(args)-{"validator","oracle","oracle2","checker","comparison"}:
            raise ToolInputError("invalid judge arguments")
        scripts=dict(self.generated)
        for key,value in args.items():
            if key=="comparison":
                if value not in ("unknown","tokens"):
                    raise ToolInputError("comparison must be unknown or tokens")
                scripts[key]=value
                continue
            if key in self.task.supplied:
                raise ToolInputError("cannot replace a supplied "+key)
            if not isinstance(value,str) or not 1<=len(value)<=24000:
                raise ToolInputError("invalid judge code length")
            scripts[key]=source({"language":"python","code":value})
        if "oracle2" in scripts and "oracle" not in scripts:
            raise ToolInputError("oracle2 requires oracle")
        if "oracle2" in scripts and scripts["oracle2"]==scripts["oracle"]:
            raise ToolInputError("oracle implementations must differ")
        comparison="tokens" if self.task.judge["comparison"]=="tokens" else scripts.get("comparison","unknown")
        checks=verify_scripts(self.task,scripts,comparison)
        if checks["status"]=="failed_samples":
            return dict(status="judge_rejected",sample_check=checks)
        rev=self.save_revision(scripts)
        self.state["judge_revision"]=rev
        self.state["judge_sample_check"]=checks["status"]
        self.save()
        if self.state["config"]["share"]:
            atomic_bytes(self.shared_path,dump({"judge_revision":rev,"judge_sample_check":checks["status"]}).encode("utf-8"))
        return dict(status="judge_installed",revision=rev,provisional=True,
                    sample_check=checks,installed=sorted(scripts))

    def _valid(self,stdin):
        return validity(self.task,stdin,self.generated)

    def _check(self,stdin,strategy):
        self._consume_test()
        generated=self.generated
        revision=self.state.get("judge_revision")
        checked={}
        prepared=None
        solutions=self.task.solutions if self.state["config"]["share"] else [self.solution]
        for s in solutions:
            old=self.store.lookup(self.task,s,stdin)
            if old and old["status"]=="verified":
                checked[s["id"]]=old
                continue
            if prepared is None:
                prepared=prepare_evidence(self.task,stdin,generated)
            result=check_external(self.task,s,stdin,generated,prepared=prepared)
            result.setdefault("evidence",{})["judge_revision"]=revision
            if result["evidence"].get("validity")=="provisional_validator":
                result["evidence"]["sample_check"]=self.state.get("judge_sample_check")
            checked[s["id"]]=self.store.append(self.task,s,stdin,result,strategy=self.mode+":"+strategy)
        target=checked[self.id]
        verdicts={sid:r.get("verdict") for sid,r in checked.items() if r["status"]=="verified"}
        return {"status":target["status"],"verdict":target.get("verdict"),
                "input_id":target["input_hash"],"input_preview":short(stdin,350),
                "actual":short(target.get("actual"),700),"expected":short(target.get("expected"),700),
                "cpu_s":target.get("execution",{}).get("cpu_s"),
                "stderr":short(target.get("execution",{}).get("stderr"),400),
                "reason":target.get("reason"),"evidence":target.get("evidence"),
                "verified_solutions":verdicts}

    @property
    def has_candidate(self):
        return bool(self.candidates())

    def candidates(self):
        return candidate_rows(self.store,self.task,self.solution)

    def _run_solution(self,stdin):
        self._consume_test()
        key=self.store.save_input(self.task.id,stdin)
        valid=self._valid(stdin)
        if valid=="invalid":
            return {"status":"invalid","input_id":key}
        r=sandbox.run(self.problem["code"],self.problem["language"],stdin,
                      timeout_s=self.problem["time_limit_s"],memory_mb=self.problem["memory_limit_mb"])
        return dict(input_id=key,validity=valid,status=r["status"],stdout=short(r.get("stdout"),800),
                    stderr=short(r.get("stderr"),600),cpu_s=r.get("cpu_s"),exit_code=r.get("exit_code"))

    def _coverage(self,args):
        items=args.get("inputs")
        if not isinstance(items,list) or not 1<=len(items)<=8:
            raise ToolInputError("coverage requires 1..8 inputs")
        texts=[self._input(i) for i in items]
        if any(self._valid(s)=="invalid" for s in texts):
            return {"status":"invalid","reason":"trusted validator rejected input"}
        if any(len(s.encode("utf-8"))>1024*1024 for s in texts):
            return {"status":"unavailable","reason":"coverage input exceeds 1 MiB"}
        if len(texts)>self.budget()["tests_left"]:
            raise ToolInputError("test budget exhausted")
        for _ in texts:
            self._consume_test()
        report=collect(self.problem["code"],self.problem["language"],texts)
        if report["status"]!="ok":
            return {"status":"unavailable","reason":report.get("reason")}
        tracker=CoverageTracker(self.problem["code"],self.problem["language"])
        for r in self.state["coverage"]:
            tracker.update(r)
        novel=[]
        for stdin,r in zip(texts,report["runs"]):
            key=self.store.save_input(self.task.id,stdin)
            novel.append(dict(input_id=key,**tracker.update(r)))
            if r.get("status")=="observed":
                self.state["coverage"].append(r)
        self.save()
        return {"status":"ok","novelty":novel,"feedback":tracker.feedback(max_items=12),
                "advisory_only":True}

    def _dispatch(self,name,args,start):
        if name=="install_judge":
            return self._install(args)
        if name=="inspect_judge":
            key=args.get("component")
            if key not in ("validator","oracle","oracle2","checker"):
                raise ToolInputError("unknown judge component")
            src=self.generated.get(key)
            return {"status":"ok","source":src} if src else {"status":"unavailable"}
        return super()._dispatch(name,args,start)

    def context(self):
        ctx=super().context()
        candidates=self.candidates()
        ctx["judge"]={"supplied_components":sorted(self.task.supplied),
                      "supplied_trusted":self.task.trusted,
                      "generated_components":sorted(self.generated),
                      "sample_check":self.state.get("judge_sample_check"),
                      "candidate_count":len(candidates),
                      "best_candidate":{k:candidates[0].get(k) for k in ("input_hash","verdict","evidence")}
                                       if candidates else None}
        return ctx


def candidate_rank(record):
    ev=record.get("evidence",{})
    valid=ev.get("validity")
    valid_rank={"official_sample":3,"trusted_validator":3,"provisional_validator":2}.get(valid,0)
    expected_rank={"official_sample":3,"trusted_oracle":3,"two_provisional_oracles":2,
                   "provisional_oracle":1}.get(ev.get("expected_source"),0)
    if record.get("verdict") in ("RE","TLE"):
        expected_rank=3
    return (valid_rank,expected_rank,ev.get("sample_check")=="passed_samples",
            record.get("verdict")!="TLE",-record.get("input_bytes",0))


def candidate_rows(store,task,solution):
    # Historical candidates are retained with the exact script revision;
    # export replays them rather than trusting a later agent revision.
    fp=task.fingerprint(solution)
    rows={}
    for r in store.records:
        if r["solution_id"]!=solution["id"] or r["fingerprint"]!=fp:
            continue
        ev=r.get("evidence",{})
        if (r["status"]=="candidate" and r.get("verdict") in SCORING
            and ev.get("reproduced") and ev.get("validity") not in
            ("invalid","provisional_invalid") and (r.get("verdict")!="TLE" or ev.get("cpu_timeout"))):
            key=(r["input_hash"],ev.get("judge_revision"))
            rows[key]=r
    return sorted(rows.values(),key=candidate_rank,reverse=True)
