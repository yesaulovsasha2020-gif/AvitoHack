"""Portable problem manifests. Supplied and generated judges are different trust levels."""
import json
import re
from pathlib import Path
from dataclasses import dataclass

import sandbox
from .dataset import digest
from .storage import SCORING, short

ID = re.compile(r"[1-9][0-9]{0,5}")
MAX_SOURCE=100000
MAX_INPUT=4000000


def source(value, *, python_only=False):
    if not isinstance(value,dict) or set(value)!={"code","language"}:
        raise ValueError("source requires code and language")
    lang=value["language"]
    if lang not in (("python",) if python_only else ("python","cpp")):
        raise ValueError("unsupported source language")
    code=value["code"]
    if not isinstance(code,str) or not 1<=len(code)<=MAX_SOURCE:
        raise ValueError("invalid source length")
    return dict(code=code,language=lang)


def text_field(s,limit):
    if not isinstance(s,str) or len(s.encode("utf-8"))>limit:
        raise ValueError("invalid text field")
    return s


@dataclass
class ExternalTask:
    id:str
    statement:str
    solutions:list
    judge:dict
    samples:list
    supplied:dict
    trusted:bool
    judge_hash:str

    def agent_problem(self,sid):
        item=next(s for s in self.solutions if s["id"]==sid)
        return dict(item,problem_id=self.id,statement=self.statement,
                    time_limit_s=self.judge["time_limit_s"],
                    memory_limit_mb=self.judge["memory_limit_mb"],
                    samples=self.samples,comparison=self.judge["comparison"],
                    judge_mode="external")

    def fingerprint(self,solution):
        return digest(self.judge_hash+"\0"+solution["language"]+"\0"+solution["code"])


def load_manifest(path,trust_judge=False):
    raw=json.loads(Path(path).read_text(encoding="utf-8"))
    rows=raw["problems"]
    if not isinstance(rows,list) or not rows:
        raise ValueError("manifest requires problems list")
    tasks={}
    for row in rows:
        pid=str(row["id"])
        if not ID.fullmatch(pid) or pid in tasks:
            raise ValueError("invalid or duplicate problem id")
        statement=text_field(row["statement"],MAX_SOURCE)
        limit=row.get("time_limit_s",2)
        mem=row.get("memory_limit_mb",256)
        if type(limit) not in (int,float) or not 0.05<=limit<=30:
            raise ValueError("invalid time limit")
        if type(mem) is not int or not 32<=mem<=1024:
            raise ValueError("invalid memory limit")
        comparison=row.get("comparison","unknown")
        if comparison not in ("unknown","tokens"):
            raise ValueError("comparison must be unknown or tokens")
        samples=[]
        seen=set()
        for sample in row.get("samples",[]):
            stdin=text_field(sample["stdin"],MAX_INPUT)
            stdout=text_field(sample["stdout"],MAX_INPUT) if "stdout" in sample else None
            if stdin in seen:
                raise ValueError("duplicate sample")
            seen.add(stdin)
            samples.append(dict(stdin=stdin,stdout=stdout))
        supplied={}
        for key in ("validator","oracle","checker"):
            if key in row:
                supplied[key]=source(row[key],python_only=key in ("validator","checker"))
        solutions=[]
        for item in row["solutions"]:
            sid=str(item["id"])
            if not re.fullmatch(re.escape(pid)+r"-[1-9][0-9]{0,5}",sid) or any(x["id"]==sid for x in solutions):
                raise ValueError("invalid or duplicate solution id")
            solutions.append(dict(id=sid,**source({k:item[k] for k in ("code","language")})))
        if not solutions:
            raise ValueError("empty solution list")
        # No generated script can alter this trust/fingerprint.
        semantics=dict(statement=statement,samples=samples,comparison=comparison,
                       limit=limit,memory=mem,supplied=supplied,trusted=bool(trust_judge))
        key=digest(json.dumps(semantics,ensure_ascii=False,sort_keys=True))
        tasks[pid]=ExternalTask(pid,statement,solutions,
            dict(time_limit_s=limit,memory_limit_mb=mem,comparison=comparison),
            samples,supplied,bool(trust_judge),key)
    return tasks


def execute(src,stdin,*,timeout=8,memory=256):
    return sandbox.run(src["code"],src["language"],stdin,timeout_s=timeout,memory_mb=memory)


def validator_details(src,stdin):
    """Same exact VALID/INVALID stdout protocol; optional reason on stderr."""
    r=execute(src,stdin)
    if r["status"]!="OK":
        stderr=(r.get("stderr") or "").strip().splitlines()
        diagnostic=stderr[-1][:160] if stderr else ""
        return None, f"validator execution returned {r['status']}"+(f" ({diagnostic})" if diagnostic else "")
    token=r.get("stdout","").strip()
    valid=True if token=="VALID" else False if token=="INVALID" else None
    reason=None
    if valid is False:
        for line in (r.get("stderr") or "").splitlines():
            if line.startswith("VALIDATOR_REASON:"):
                reason=line[len("VALIDATOR_REASON:"):].strip()[:240] or None
                if reason:
                    break
    if valid is None:
        reason=(f"validator printed {token[:100]!r}; expected VALID or INVALID" if token else
                "validator completed without printing VALID or INVALID")
    return valid,reason


def validator_result(src,stdin):
    return validator_details(src,stdin)[0]


def token_equal(a,b):
    return a.split()==b.split()


def sample_for(task,stdin):
    return next((s for s in task.samples if s["stdin"]==stdin),None)


def semantic_result(src,stdin,actual,expected=None):
    raw=json.dumps({"stdin":stdin,"actual":actual,"expected":expected},ensure_ascii=False)
    r=execute(src,raw)
    if r["status"]!="OK":
        return None
    token=r.get("stdout","").strip()
    return True if token=="ACCEPT" else False if token=="REJECT" else None


def verify_scripts(task,scripts,comparison,*,check_supplied_comparison=False,invalid_examples=()):
    """Smoke test judges against official samples and explicit invalid fixtures; not a proof."""
    if not task.samples:
        return {"status":"unavailable","reason":"no official samples"}
    checks=[]
    for i,sample in enumerate(task.samples[:20]):
        if (check_supplied_comparison and comparison=="tokens"
                and "oracle" in task.supplied and sample["stdout"] is not None):
            ref=execute(task.supplied["oracle"],sample["stdin"],
                        timeout=max(8,task.judge["time_limit_s"]),memory=task.judge["memory_limit_mb"])
            checks.append(dict(sample=i+1,script="comparison",
                               passed=ref["status"]=="OK" and token_equal(ref["stdout"],sample["stdout"])))
        for key,src in scripts.items():
            if key=="comparison":
                continue
            if key=="validator":
                valid, reason=validator_details(src,sample["stdin"])
                row=dict(sample=i+1,script=key,passed=valid is True)
                if valid is not True:
                    row["reason"]=reason or "validator rejected an official input with INVALID"
                checks.append(row)
                continue
            elif key=="checker":
                if sample["stdout"] is None:
                    continue
                ok=semantic_result(src,sample["stdin"],sample["stdout"],sample["stdout"]) is True
            else:
                r=execute(src,sample["stdin"])
                ok=r["status"]=="OK"
                if ok and sample["stdout"] is not None and comparison=="tokens":
                    ok=token_equal(r["stdout"],sample["stdout"])
            checks.append(dict(sample=i+1,script=key,passed=ok))
    # Invalid fixtures must be independently specified, not inferred from a
    # reference program's behavior or from a generated validator's decisions.
    if "validator" in scripts:
        for i, raw in enumerate(invalid_examples, 1):
            valid, reason = validator_details(scripts["validator"], raw)
            row = dict(sample=i, script="validator", kind="negative", passed=valid is False)
            if valid is not False:
                row["reason"] = reason or "validator accepted an explicitly invalid fixture"
            checks.append(row)
    if check_supplied_comparison and not checks:
        return {"status":"unavailable","reason":"no applicable sample check"}
    return {"status":"passed_samples" if checks and all(c["passed"] for c in checks) else "failed_samples",
            "checks":checks}


# Only reject a missing, explicitly required second line for a zero-length
# numeric sequence. Samples alone cannot establish a format requirement.
def explicit_nonunique_output(statement):
    """Recognize only explicit output clauses incompatible with token equality.

    This is a conservative rejection guard, not a way to infer uniqueness or
    to supply a semantic checker. Missing evidence remains unknown.
    """
    header=re.search(r"(?im)^#{1,6}\s*(?:формат вывода|выходные данные|output(?: format| specification)?)\s*$",statement)
    if not header:
        return None
    section=re.split(r"(?im)^#{1,6}\s*(?:пример[ы]?|examples?|sample(?:s| input)?)\b",
                     statement[header.end():],maxsplit=1)[0]
    if re.search(r"(?i)(?:абсолютн\w+|относительн\w+)\s+погрешност\w*|(?:absolute|relative)\s+error",section):
        return "explicit numeric output tolerance"
    if re.search(r"(?i)(?:вывести|выведите|выводить)\s+люб(?:ой|ую|ое|ые)\s+из\s+них|"
                 r"(?:print|output)\s+any\s+(?:of them|valid (?:answer|solution))",section):
        return "explicit permission for alternative correct outputs"
    return None


def counted_input_has_second_line(statement):
    return bool(re.search(
        r"(?:во второй строке|(?:on|in) the second line|the second line (?:contains|has))"
        r"[^.\n]{0,100}\bn\b[^.\n]{0,80}(?:целых чисел|integers)",statement.lower()
    ))


def matches_counted_line(stdin):
    """Check the n + one line of n fields layout, including empty data lines."""
    lines=stdin.splitlines()
    if len(lines)<2:
        return False
    header=lines[0].strip()
    return bool(re.fullmatch(r"[0-9]{1,10}",header) and int(header)==len(lines[1].split()))


def has_counted_line_layout(task):
    # Require input-spec evidence and consistent examples before preferring
    # shape-preserving mutations. This does not establish legality by itself.
    return (counted_input_has_second_line(task.statement) and bool(task.samples) and
            all(matches_counted_line(sample["stdin"]) for sample in task.samples))


def empty_sequence_boundary(statement):
    if (counted_input_has_second_line(statement) and
            re.search(r"(?<![\d-])0\s*(?:\\leq|\\le|≤|<=)\s*n\b",statement,re.I)):
        return "0\n\n"
    return None


def validity(task,stdin,generated,*,detail=None,closed=False):
    def validate(src):
        if detail is None:
            return validator_result(src,stdin)
        value,reason=validator_details(src,stdin)
        if reason is not None:
            detail["validator_reason"]=reason
        return value
    if sample_for(task,stdin) is not None:
        return "official_sample"
    if "validator" in task.supplied:
        r=validate(task.supplied["validator"])
        if r is False:
            return "invalid" if task.trusted else "provisional_invalid"
        if r is True:
            return "trusted_validator" if task.trusted else "provisional_validator"
        return "unknown"
    if closed and stdin.splitlines()==["0"] and counted_input_has_second_line(task.statement):
        if detail is not None:
            detail["validator_reason"]="Statement requires a second input line, including for an empty sequence."
        return "provisional_invalid"
    if "validator" in generated:
        r=validate(generated["validator"])
        return "provisional_validator" if r is True else "provisional_invalid" if r is False else "unknown"
    return "unknown"


def expected_output(task,stdin,generated):
    sample=sample_for(task,stdin)
    if sample is not None and sample["stdout"] is not None:
        return sample["stdout"],"official_sample"
    if "oracle" in task.supplied:
        # Supplied reference uses the declared task memory, not execute's
        # default. The existing reference time allowance remains unchanged.
        r=execute(task.supplied["oracle"],stdin,timeout=max(8,task.judge["time_limit_s"]),
                  memory=task.judge["memory_limit_mb"])
        if r["status"]=="OK":
            return r["stdout"],"trusted_oracle" if task.trusted else "provisional_oracle"
        return None,"oracle_failed"
    if "oracle" not in generated:
        return None,"unknown"
    a=execute(generated["oracle"],stdin)
    if a["status"]!="OK":
        return None,"oracle_failed"
    if "oracle2" in generated:
        b=execute(generated["oracle2"],stdin)
        if b["status"]!="OK" or not token_equal(a["stdout"],b["stdout"]):
            return None,"oracle_disagreement"
        return a["stdout"],"two_provisional_oracles"
    return a["stdout"],"provisional_oracle"


def prepare_evidence(task,stdin,generated,*,detail=None,closed=False,require_valid=False):
    """Reuse validator/oracle runs across all solutions of one task/input."""
    valid=validity(task,stdin,generated,detail=detail,closed=closed)
    if require_valid and valid not in ("official_sample","trusted_validator","provisional_validator"):
        return valid,None,"unknown"
    generated_rejection=(closed and valid=="provisional_invalid" and
                         "validator" in generated and "validator" not in task.supplied and
                         "oracle" in task.supplied and
                         not (stdin.splitlines()==["0"] and counted_input_has_second_line(task.statement)))
    if valid in ("invalid","provisional_invalid") and not generated_rejection:
        return valid,None,"unknown"
    expected,origin=expected_output(task,stdin,generated)
    if generated_rejection and origin=="trusted_oracle":
        if detail is not None:
            detail["validator_disagreed"]=True
        return "unknown",expected,origin
    return valid,expected,origin


def check_external(task,solution,stdin,generated,*,prepared=None,validation_detail=None,closed=False,require_valid=False):
    detail={} if validation_detail is None else validation_detail
    valid,expected,origin=prepared if prepared is not None else prepare_evidence(task,stdin,generated,detail=detail,closed=closed,require_valid=require_valid)
    ev={"validity":valid,"expected_source":origin}
    if detail.get("validator_disagreed"):
        ev["validator_disagreed"]=True
        if detail.get("validator_reason"):
            ev["validator_reason"]=detail["validator_reason"]
    if require_valid and valid not in ("official_sample","trusted_validator","provisional_validator"):
        result=dict(status="invalid" if valid!="unknown" else "error",
                    reason="input not accepted by current validator: "+valid,evidence=ev)
        if detail.get("validator_reason"):
            result["validator_reason"]=detail["validator_reason"]
        return result
    if valid in ("invalid","provisional_invalid"):
        result=dict(status="invalid" if valid=="invalid" else "candidate",
                    reason=valid,evidence=ev)
        if detail.get("validator_reason"):
            result["validator_reason"]=detail["validator_reason"]
        return result
    comparison=task.judge["comparison"]
    inferred=comparison!="tokens" and generated.get("comparison")=="tokens"
    checker=task.supplied.get("checker") or generated.get("checker")
    checker_trusted=bool(task.trusted and "checker" in task.supplied)
    ev["comparison"]="semantic" if checker else "tokens" if comparison=="tokens" else "provisional_tokens" if inferred else "unknown"
    ev["expected_source"]=origin
    cfg=task.judge
    def run():
        return execute(solution_source,stdin,timeout=cfg["time_limit_s"],memory=cfg["memory_limit_mb"])
    solution_source={k:solution[k] for k in ("code","language")}
    # A checker which rejects the reference cannot establish a semantic
    # verdict for this fixture. A crashing checker is unknown, not WA.
    reference_accepted = (semantic_result(checker,stdin,expected,expected)
                          if checker and expected is not None else None)
    if checker and expected is not None:
        ev["checker_reference_accepted"]=reference_accepted
    def accept_output(actual):
        if expected is not None and reference_accepted is not True:
            return None
        return semantic_result(checker,stdin,actual,expected)
    def verdict(r):
        if r.get("stage")=="compile" or r["status"] in ("ERROR","CE"):
            return None
        if r["status"] in ("RE","TLE"):
            return r["status"]
        if r["status"]=="OK":
            if checker:
                accepted=accept_output(r["stdout"])
                return "WA" if accepted is False else None
            if (comparison=="tokens" or inferred) and expected is not None and not token_equal(r["stdout"],expected):
                return "WA"
        return None
    first=run()
    accepted=accept_output(first.get("stdout","")) if checker and first["status"]=="OK" else None
    v=("WA" if accepted is False else None) if checker and first["status"]=="OK" else verdict(first)
    result=dict(actual=first.get("stdout",""),expected=expected,execution=first,evidence=ev)
    if (closed and (not checker or accepted is None)
            and comparison=="unknown" and not inferred
            and first["status"]=="OK" and expected is not None
            and not token_equal(first["stdout"],expected)):
        ev["output_disagreement"]=True
    if first.get("stage")=="compile" or first["status"] in ("ERROR","CE"):
        return dict(result,status="error",reason="runner or compile failure")
    if v is None:
        known_valid=valid in ("official_sample","trusted_validator")
        known_answer=(checker_trusted and accepted is True and
                      (expected is None or origin in ("official_sample","trusted_oracle"))) if checker else (
                      comparison=="tokens" and expected is not None and
                      origin in ("official_sample","trusted_oracle"))
        return dict(result,status="passed" if first["status"]=="OK" and known_valid and known_answer else "candidate",
                    reason=("semantic checker did not accept reference output"
                            if checker and expected is not None and reference_accepted is not True
                            else "semantic checker returned no decision" if checker and accepted is None and first["status"]=="OK"
                            else "token outputs differ; output comparison is unknown"
                            if ev.get("output_disagreement") else "no confirmed difference"))
    if closed and valid=="unknown":
        return dict(result,status="candidate",verdict=v,
                    reason="input validity is unknown; recheck before use")
    repeat=run()
    result["repeat_execution"]=repeat
    consistent=verdict(repeat)==v
    ev["reproduced"]=consistent
    known_valid=valid in ("official_sample","trusted_validator")
    known_output=(checker_trusted if checker else comparison=="tokens" and origin in ("official_sample","trusted_oracle"))
    if checker and checker_trusted and expected is not None and origin not in ("official_sample","trusted_oracle"):
        known_output=False
    cpu=(v!="TLE" or (first.get("timeout_kind")=="cpu" and repeat.get("timeout_kind")=="cpu"))
    ev["cpu_timeout"]=cpu if v=="TLE" else None
    verified=consistent and known_valid and cpu and (v!="WA" or known_output)
    return dict(result,status="verified" if verified else "candidate",verdict=v,
                reason=None if verified else "provisional or non-reproduced evidence")
