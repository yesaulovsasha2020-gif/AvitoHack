"""Small, factual checking feedback. Never validates or modifies input."""
import json
from evaluation.dataset import digest

ACCEPTED = {"official_sample", "trusted_validator", "provisional_validator"}
REJECTED = {"invalid", "provisional_invalid"}
INPUT_REMINDER = "Each generate() list element must be one complete stdin, including all lines."


def _size(value):
    return len(json.dumps(value, ensure_ascii=True, separators=(",", ":")))


def _prefix(value, cap):
    # Bound escaped JSON too, including non-ASCII and control characters.
    value = value[:cap]
    while _size(value)>cap and value:
        value = value[:len(value)//2]
    return value


def invalid_example(stdin, record, *, duplicate=False):
    ev=record.get("evidence") or {}
    reason=record.get("validator_reason")
    if not reason and record.get("reason") not in (None,"invalid","provisional_invalid"):
        reason=record.get("reason")
    reason=reason.strip() if isinstance(reason,str) else ""
    out={"status":"invalid","input_id":record.get("input_hash") or record.get("input_id") or digest(stdin),
         "reason":_prefix(reason,180) if reason else "Validator rejected input; exact violation unknown.",
         "reason_known":bool(reason)}
    if ev.get("validity")=="provisional_invalid":
        out["validity"]="provisional_invalid"
    if duplicate:
        out["duplicate"]=True
    if _size(stdin)<=180:
        out["stdin"]=stdin
    else:
        out.update(input_preview=_prefix(stdin,130),input_bytes=len(stdin.encode("utf-8")),truncated=True)
    return out


def annotate(result, record, stdin, *, local=False, validator_present=True):
    """Report input validity separately from judge status/verified."""
    ev=record.get("evidence") or {}
    status=record.get("status")
    if local:
        validity=("invalid" if status=="invalid" else "valid" if validator_present
                  and status not in ("already_solved","duplicate","unknown","tool_error") else "unknown")
    else:
        value=ev.get("validity")
        validity="invalid" if value in REJECTED else "valid" if value in ACCEPTED else "unknown"
        if status=="invalid":
            validity="invalid"
    result["validation_status"]=validity
    if validity=="invalid":
        result["invalid_example"]=invalid_example(stdin,record,duplicate=result["status"]=="duplicate")
        result["input_format_hint"]=INPUT_REMINDER
        if result["status"]=="invalid":
            result["reason"]=result["invalid_example"]["reason"]
    return result


def summarize(results, *, requested, produced, unique):
    """Count validator outcomes for checked unique inputs only.

    Duplicates include raw same-batch repeats and cached checks. Verified is a
    subset of accepted inputs; provisional rejection remains candidate in judge
    status but counts as rejected validation here. Unchecked tail is not valid.
    """
    from collections import Counter
    counts=Counter(r["status"] for r in results)
    checked=[r for r in results if r["status"]!="duplicate"]
    in_flight=sum(bool(r.get("in_flight")) for r in results)
    disagreements=sum(bool((r.get("evidence") or {}).get("output_disagreement")) for r in checked)
    if in_flight:
        counts["in_flight"]=in_flight
    if disagreements:
        counts["output_disagreement"]=disagreements
    counts["valid"]=sum(r.get("validation_status")=="valid" for r in checked)
    counts["invalid"]=sum(r.get("validation_status")=="invalid" for r in checked)
    counts["unknown"]=sum(r.get("validation_status")=="unknown" for r in checked)
    counts["duplicate"]+=produced-unique
    counts["verified"]=sum(r["status"]=="verified" for r in checked)
    out={"requested":requested,"produced":produced,"unique":unique,
         "unprocessed_unique":max(0,unique-len(results)),
         "counts":dict(counts)}
    first=next((r["invalid_example"] for r in checked if "invalid_example" in r),None)
    if first is None:
        first=next((r["invalid_example"] for r in results if "invalid_example" in r),None)
    if first is not None:
        out.update(invalid_example=first,input_format_hint=INPUT_REMINDER)
    return out
