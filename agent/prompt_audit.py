"""Measure targeted request bytes on archived states; never use responses/API.

Usage: python -m agent.prompt_audit ARCHIVE.zip [ARCHIVE.zip ...]
Reads the request snapshots and only tool trace rows that predate each request.
No benchmark, quota changes, judge execution, or archive modification.
"""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import zipfile

from .feedback import (ARTIFACT_MAX, ARTIFACT_TOOLS, compact_attempt,
                       compact_prompt_feedback, prompt_rows, serialized)


def wire(messages):
    # Same pre-transport UTF-8 byte metric as Quota.reserve, not tokenizer usage.
    return json.dumps(messages, ensure_ascii=False).encode("utf-8")


def audit(archives, *, baseline_system=None):
    current_system = Path(__file__).with_name("QWEN_PROMPT.txt").read_text(encoding="utf-8")
    # Frozen main 5b6d672 baseline: later plan/prompt edits must not change the
    # expected historical request or silently invalidate reproducibility.
    old_system = (Path(baseline_system) if baseline_system else
                  Path(__file__).with_name("prompt_audit_baseline.txt")).read_text(encoding="utf-8")
    seen, report, total_records = set(), [], 0
    for archive in archives:
        with zipfile.ZipFile(archive) as z:
            for name in sorted(z.namelist()):
                if not name.endswith("/requests.jsonl"):
                    continue
                trace_name = name.rsplit("/", 1)[0] + "/trace.jsonl"
                trace = [json.loads(line) for line in z.read(trace_name).splitlines() if line.strip()]
                for line in z.read(name).splitlines():
                    if not line.strip():
                        continue
                    request = json.loads(line)
                    before = request["messages"]
                    total_records += 1
                    fingerprint = hashlib.sha256(wire(before)).hexdigest()
                    if fingerprint in seen:
                        continue
                    seen.add(fingerprint)
                    if len(before) != 2 or before[0]["content"] != old_system:
                        raise ValueError(f"unsupported archived system prompt: {name}")
                    payload = json.loads(before[1]["content"])
                    earlier = [r for r in trace if r["at"] < request["at"]][-1000:]
                    if [r["tool"] for r in earlier[-2:]] != [r["tool"] for r in payload["recent_attempts"]]:
                        raise ValueError(f"archived recent window mismatch: {name}")
                    # Freeze historical problem, offered tools, budgets and other
                    # untouched sections. Rebuild the feedback from that trace prefix.
                    after_payload = deepcopy(payload)
                    rows = prompt_rows(earlier, 2, payload.get("pending_evidence"))
                    after_payload["recent_attempts"] = [compact_attempt(r) for r in rows]
                    def artifact_for(i, tool):
                        if tool not in ARTIFACT_TOOLS:
                            return None
                        raw = serialized(rows[i]["result"]).encode("ascii")
                        if len(raw) > ARTIFACT_MAX:
                            return None
                        # Simulate the metadata only; no new archive/session files.
                        return {"artifact_id": hashlib.sha256(raw).hexdigest(), "total_chars": len(raw)}
                    compact_prompt_feedback(after_payload, artifact_for=artifact_for)
                    for key in ("problem", "tools", "budget", "output_contract", "judge", "math_hints", "pending_evidence"):
                        if after_payload.get(key) != payload.get(key):
                            raise AssertionError(f"protected context changed: {key}")
                    after = [dict(before[0], content=current_system),
                             dict(before[1], content=json.dumps(after_payload, ensure_ascii=False, separators=(",", ":")))]
                    n, m = len(wire(before)), len(wire(after))
                    report.append({"archive": str(archive), "member": name, "round": request["round"],
                                   "before_bytes": n, "after_bytes": m, "saved_bytes": n-m})
    def stats(rows):
        n = sum(r["before_bytes"] for r in rows)
        m = sum(r["after_bytes"] for r in rows)
        return {"requests": len(rows), "before_bytes": n, "after_bytes": m,
                "saved_bytes": n-m, "saved_pct": round(100*(n-m)/n, 2) if n else None}
    return {"metric": "serialized UTF-8 messages bytes (Quota.reserve input metric; not tokens)",
            "scope": "historical tool catalog/contracts frozen; feedback projection and current system prompt only, not a complete live-request comparison",
            "archived_records": total_records, "duplicates_excluded": total_records-len(report),
            "all": stats(report), "first_round": stats([r for r in report if r["round"] == 1]),
            "later_rounds": stats([r for r in report if r["round"] > 1]), "requests": report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", nargs="+", type=Path)
    parser.add_argument("--baseline-system", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.archives,baseline_system=args.baseline_system), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
