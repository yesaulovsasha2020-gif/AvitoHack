"""External-task agent, using the same generator, history, coverage and model loop."""
import json
from pathlib import Path
import time

import sandbox
from coverage_engine import CoverageTracker, collect
from evaluation.dataset import digest
from evaluation.external import (source, verify_scripts, validity, check_external, prepare_evidence,
                                 explicit_nonunique_output)
from evaluation.storage import SCORING, atomic_bytes, short
from .session import Session, ToolInputError, dump, trace_append
from .check_feedback import annotate

ACCEPTED_VALIDITY = {"official_sample","trusted_validator","provisional_validator"}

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
        self.tools["neighbor_search"] = (
            'Generate bounded numeric and structured variants from public samples and previously '
            'accepted inputs; {"limit":24}. Requires an installed or supplied validator. '
            'Generated validation is provisional; every proposed input is checked in Docker.')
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
        if not args or set(args)-{"validator","validator_spec","oracle","oracle2","checker","comparison"}:
            raise ToolInputError("invalid judge arguments")
        args=dict(args)
        comparison_conflict=None
        if args.get("comparison")=="tokens" and self.task.judge["comparison"]=="unknown":
            comparison_conflict=explicit_nonunique_output(self.task.statement)
            if comparison_conflict:
                args.pop("comparison")
                if not args:
                    return dict(status="judge_rejected",reason=comparison_conflict,
                                rejected=["comparison"])
        contract=None
        invalid_examples=[]
        if "validator_spec" in args:
            if "validator" in args:
                raise ToolInputError("provide either validator_spec or validator, not both")
            if "validator" in self.task.supplied:
                raise ToolInputError("cannot replace a supplied validator")
            from .constraint_validator import build_validator
            try:
                code,contract=build_validator(args.pop("validator_spec"),self.task.statement,
                                             [x["stdin"] for x in self.task.samples])
            except (ValueError,TypeError,KeyError,AttributeError,SyntaxError,RecursionError) as exc:
                return dict(status="judge_rejected",reason=str(exc)[:800],constraint_spec_failed=True)
            args["validator"]=code
            # One explicit malformed-layout control, in the existing isolated judge.
            if self.task.samples:
                sample=self.task.samples[0]["stdin"]
                if len(sample.encode("utf-8"))<3999900:
                    invalid_examples.append(sample.rstrip("\n")+"\nINVALID_EXTRA_RECORD\n")
        previous=self.generated
        scripts=dict(previous)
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
        if getattr(self,"local_gpu",False) and scripts!=previous and any(
                exportable_candidate(row) for solution in self.task.solutions
                for row in candidate_rows(self.store,self.task,solution,latest_only=True)):
            # Local repair is useful before a provisional result is found.
            # Do not silently leave already-exported candidates under a new
            # judge revision. A separate revision/recheck transaction is needed.
            return dict(status="judge_rejected",
                        reason="provisional results already exist; changing the judge requires independent revalidation")
        if "oracle2" in scripts and "oracle" not in scripts:
            raise ToolInputError("oracle2 requires oracle")
        if "oracle2" in scripts and scripts["oracle2"]==scripts["oracle"]:
            raise ToolInputError("oracle implementations must differ")
        comparison="tokens" if self.task.judge["comparison"]=="tokens" else scripts.get("comparison","unknown")
        checks=verify_scripts(self.task,scripts,comparison,
                              check_supplied_comparison=getattr(self,"closed_contest",False)
                              and args.get("comparison")=="tokens" and self.task.judge["comparison"]!="tokens",
                              **({"invalid_examples":invalid_examples} if invalid_examples else {}))
        rejected=[]
        if checks["status"]=="failed_samples":
            failed={row["script"] for row in checks["checks"] if not row["passed"]}
            if not (getattr(self,"closed_contest",False) and failed <= args.keys() and args.keys()-failed):
                return dict(status="judge_rejected",sample_check=checks)
            rejected=sorted(failed)
            for key in rejected:
                if key in previous:
                    scripts[key]=previous[key]
                else:
                    scripts.pop(key,None)
            accepted=[row for row in checks["checks"] if row["script"] not in failed]
            checks={"status":"passed_samples" if accepted else "unavailable","checks":accepted,
                    "rejected_checks":[row for row in checks["checks"] if row["script"] in failed]}
        # Bind the advisory contract to the exact installed validator source.
        # A failed or replaced validator can never expose its stale contract.
        if contract is not None and "validator" not in rejected and scripts.get("validator",{}).get("code")==args["validator"]:
            from .constraint_validator import contract_path, _digest_text
            contract["validator_sha256"]=_digest_text(args["validator"])
            contract["sample_check"]=checks["status"]
            atomic_bytes(contract_path(self.judge_folder,args["validator"]),
                         dump(contract).encode("utf-8"))
        rev=self.save_revision(scripts)
        self.state["judge_revision"]=rev
        self.state["judge_sample_check"]=checks["status"]
        self.save()
        if self.state["config"]["share"]:
            atomic_bytes(self.shared_path,dump({"judge_revision":rev,"judge_sample_check":checks["status"]}).encode("utf-8"))
        return dict(status="judge_installed",revision=rev,provisional=True,
                    sample_check=checks,installed=sorted(scripts),
                    **({"rejected":sorted(set(rejected)|({"comparison"} if comparison_conflict else set()))}
                       if rejected or comparison_conflict else {}),
                    **({"comparison_warning":comparison_conflict} if comparison_conflict else {}))

    def _valid(self,stdin):
        return validity(self.task,stdin,self.generated,closed=getattr(self,"closed_contest",False))

    def _check(self,stdin,strategy):
        closed=getattr(self,"closed_contest",False)
        with self.store.input_guard(self.task,stdin,blocking=not closed) as acquired:
            if not acquired:
                return {"status":"duplicate","reason":"input check already in progress",
                        "input_id":digest(stdin),"verified_solutions":{},"in_flight":True}
            return self._check_locked(stdin,strategy)

    def _check_locked(self,stdin,strategy):
        generated=self.generated
        revision=self.state.get("judge_revision")
        previous=self.store.lookup(self.task,self.solution,stdin)
        closed=getattr(self,"closed_contest",False)
        if reusable_check(previous,revision,closed):
            return annotate({"status":"duplicate","previous_status":previous["status"],
                    "verdict":previous.get("verdict"),"evidence":previous.get("evidence",{}),
                    "input_id":digest(stdin),"input_preview":short(stdin,350),
                    "reason":"already checked with this judge revision",
                    "verified_solutions":{}},previous,stdin)
        self._consume_test()
        checked={}
        observations=[]
        prepared=None
        detail={}
        solutions=self.task.solutions if self.state["config"]["share"] else [self.solution]
        for s in solutions:
            if closed and self.store.compile_failure(self.task,s):
                checked[s["id"]]={"status":"duplicate","input_hash":digest(stdin),
                                  "reason":"solution already failed compilation"}
                continue
            old=self.store.lookup(self.task,s,stdin)
            if getattr(self,"skip_solved",False) and (self.store.verified(self.task,s) or
                    (getattr(self,"skip_candidates",False) and any(
                        r.get("evidence",{}).get("validity") in ACCEPTED_VALIDITY
                        for r in candidate_rows(self.store,self.task,s,latest_only=closed)))):
                checked[s["id"]]={"status":"already_solved","input_hash":digest(stdin)}
                continue
            if old and old["status"]=="verified":
                checked[s["id"]]=old
                continue
            if ((closed and reusable_check(old,revision,True))
                    or (old and old["status"]=="passed"
                        and old.get("evidence",{}).get("judge_revision")==revision)):
                checked[s["id"]]=old
                continue
            if closed and self._check_stopped():
                checked[s["id"]]={"status":"deferred","input_hash":digest(stdin)}
                continue
            if prepared is None:
                strict={"require_valid":True} if getattr(self,"require_valid_input",False) else {}
                prepared=prepare_evidence(self.task,stdin,generated,detail=detail,closed=closed,**strict)
            result=check_external(self.task,s,stdin,generated,prepared=prepared,
                                  validation_detail=detail,closed=closed,**({"require_valid":True} if getattr(self,"require_valid_input",False) else {}))
            if closed and self._check_stopped() and result["status"]!="verified":
                checked[s["id"]]={"status":"deferred","input_hash":digest(stdin)}
                continue
            result.setdefault("evidence",{})["judge_revision"]=revision
            if result["evidence"].get("validity")=="provisional_validator":
                result["evidence"]["sample_check"]=self.state.get("judge_sample_check")
            checked[s["id"]]=self.store.append(self.task,s,stdin,result,strategy=self.check_strategy(strategy))
            if closed and result["status"] in ("candidate","verified"):
                signal=result.get("verdict") or ("output_disagreement" if result["evidence"].get("output_disagreement") else None)
                if signal:
                    observations.append({"solution":s["id"],"signal":signal,"input_id":checked[s["id"]]["input_hash"]})
        target=checked[self.id]
        verdicts={sid:r.get("verdict") for sid,r in checked.items() if r["status"]=="verified"}
        return annotate({"status":target["status"],"verdict":target.get("verdict"),
                "input_id":target["input_hash"],"input_preview":short(stdin,350),
                "actual":short(target.get("actual"),700),"expected":short(target.get("expected"),700),
                "cpu_s":target.get("execution",{}).get("cpu_s"),
                "stderr":short(target.get("execution",{}).get("stderr"),400),
                "reason":target.get("reason"),"evidence":target.get("evidence"),
                "verified_solutions":verdicts,
                **({"contest_observations":observations} if observations else {})},target,stdin)

    def _check_stopped(self):
        cancel=getattr(self,"cancel_check",None)
        return time.monotonic()>=getattr(self,"hard_deadline",float("inf")) or (
            cancel is not None and cancel.is_set())

    @property
    def has_candidate(self):
        return any(r.get("evidence",{}).get("validity") in ACCEPTED_VALIDITY
                   for r in self.candidates())

    def candidates(self):
        return candidate_rows(self.store,self.task,self.solution)

    def _run_solution(self,stdin):
        self._consume_test()
        key=self.store.save_input(self.task.id,stdin)
        detail={}
        valid=validity(self.task,stdin,self.generated,detail=detail)
        if valid=="invalid":
            record={"status":"invalid","input_id":key,"evidence":{"validity":valid},**detail}
            return annotate(dict(record),record,stdin)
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
        if getattr(self,"smart_controller",False) and getattr(self,"hard_deadline",float("inf"))-time.monotonic()<min(120,35+9*len(texts))+2:
            return {"status":"unavailable","reason":"insufficient remaining time for coverage"}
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

    def _neighbors(self,args,start):
        from .structured import mixed_neighbors
        limit=args.get("limit",24)
        if set(args)-{"limit"} or type(limit) is not int or not 1<=limit<=64:
            raise ToolInputError("limit must be 1..64")
        if ("validator" not in self.task.supplied and "validator" not in self.generated
                and not getattr(self,"closed_contest",False)):
            return {"status":"unavailable","reason":"install an input validator first"}
        from evaluation.external import has_counted_line_layout, matches_counted_line
        preserve_count=bool(getattr(self,"closed_contest",False) and has_counted_line_layout(self.task))
        revision=self.state.get("judge_revision")
        fp=self.task.fingerprint(self.solution)
        seeds=[]
        # Prefer diverse official examples and recent accepted inputs from this
        # run only. Never retrieve a hidden reference answer.
        for sample in self.task.samples:
            text=sample["stdin"]
            if 0<len(text)<=4096 and text not in seeds:
                seeds.append(text)
            if len(seeds)>=4:
                break
        for row in reversed(self.store.records):
            if (row["solution_id"]!=self.id or row["fingerprint"]!=fp
                or row["input_bytes"]>4096 or row.get("verdict") in SCORING
                or row.get("evidence",{}).get("validity") not in ACCEPTED_VALIDITY
                or row.get("evidence",{}).get("judge_revision")!=revision):
                continue
            text=self.store.read_input(self.task.id,row["input_hash"])
            if text not in seeds:
                seeds.append(text)
            if len(seeds)>=8:
                break
        if not seeds:
            return {"status":"unavailable","reason":"no small accepted seed inputs"}
        limit=min(limit,self.budget()["tests_left"])
        proposed=[]
        if getattr(self,"closed_contest",False) and limit:
            from evaluation.external import empty_sequence_boundary
            boundary=empty_sequence_boundary(self.task.statement)
            if boundary and self.store.lookup(self.task,self.solution,boundary) is None:
                proposed.append(boundary)
        for i,seed in enumerate(seeds):
            allowance=(limit-len(proposed))//(len(seeds)-i)
            if allowance<1:
                continue
            def accept(text):
                if text in seeds or text in proposed or (preserve_count and not matches_counted_line(text)):
                    return False
                old=self.store.lookup(self.task,self.solution,text)
                return old is None or old.get("evidence",{}).get("judge_revision")!=revision
            # This callback is only a novelty filter. All validation of
            # untrusted scripts occurs inside the regular isolated judge.
            proposed.extend(mixed_neighbors(seed,accept,allowance))
        if not proposed:
            return {"status":"unavailable","reason":"no new neighboring inputs"}
        if getattr(self,"benchmark_stage",None)=="bootstrap":
            trace_append(self.state_path.parent/"bootstrap-proposals.jsonl",
                         {"inputs":[digest(text) for text in proposed]})
        return self._batch([{"stdin":x} for x in proposed],True,"neighbor_search",start)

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
                      "eligible_candidate_count":sum(r.get("evidence",{}).get("validity") in ACCEPTED_VALIDITY
                                                     for r in candidates),
                      "best_candidate":{k:candidates[0].get(k) for k in ("input_hash","verdict","evidence")}
                                       if candidates else None}
        return ctx


def reusable_check(row,revision,closed):
    if not row or row.get("evidence",{}).get("judge_revision")!=revision:
        return False
    if row["status"] in ("passed","invalid","verified"):
        return True
    if row["status"]!="candidate":
        return False
    ev=row.get("evidence",{})
    if ev.get("validity")=="provisional_invalid" or ev.get("reproduced"):
        return True
    execution=row.get("execution",{}).get("status")
    if closed and execution in ("RE","TLE") and ev.get("validity")=="unknown":
        return True
    return (execution=="OK" and (closed or ev.get("validity") in ACCEPTED_VALIDITY)
            and ev.get("expected_source") not in ("unknown","oracle_failed","oracle_disagreement"))


def review_rows(store,task,solution,limit=8,*,skip_revision=None):
    """Recent disagreements that have yet to be confirmed by the judge."""
    seen=set()
    review=[]
    for row in reversed(store.records_for(task,solution)):
        key=row["input_hash"]
        if key in seen:
            continue
        seen.add(key)
        ev=row.get("evidence",{})
        if skip_revision is not None and ev.get("judge_revision")==skip_revision:
            continue
        if (row["status"]=="candidate" and ev.get("validity") not in ("invalid","provisional_invalid")
                and (row.get("verdict") in SCORING or ev.get("output_disagreement"))):
            review.append(row)
            if len(review)>=limit:
                break
    return review


def exportable_candidate(record):
    ev=record.get("evidence",{})
    return (record["status"]=="candidate" and record.get("verdict") in SCORING
            and ev.get("reproduced") and ev.get("validity") in ACCEPTED_VALIDITY
            and (record["verdict"]!="TLE" or ev.get("cpu_timeout")))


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


def candidate_rows(store,task,solution,*,latest_only=False):
    # Closed exports select current observations. The session inspector can
    # still show the outcomes recorded under earlier judge revisions.
    rows={}
    for r in store.records_for(task,solution,latest_only=latest_only):
        ev=r.get("evidence",{})
        if (r["status"]=="candidate" and r.get("verdict") in SCORING
            and ev.get("reproduced") and ev.get("validity") not in
            ("invalid","provisional_invalid") and (r.get("verdict")!="TLE" or ev.get("cpu_timeout"))):
            key=(r["input_hash"],ev.get("judge_revision"))
            rows[key]=r
    return sorted(rows.values(),key=candidate_rank,reverse=True)
