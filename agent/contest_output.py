"""Publish recoverable ZIP snapshots from the durable contest check journal."""
from collections import defaultdict
import io
import json
from pathlib import Path
import zipfile

from evaluation.dataset import digest
from evaluation.external import has_counted_line_layout, matches_counted_line
from evaluation.storage import RunStore, SCORING, atomic_bytes
from .external import candidate_rank, exportable_candidate


class ContestOutput:
    def __init__(self, root, tasks, *, include_candidates=False):
        self.root = Path(root)
        self.targets = {sol["id"]: (task, sol, task.fingerprint(sol))
                        for task in tasks.values() for sol in task.solutions}
        self.include_candidates = include_candidates
        self.candidates = defaultdict(dict)
        self.unverified = {}
        self.review = defaultdict(dict)
        self.strict = {}
        self.provisional = {}
        self.store = RunStore(root, on_record=self.observe)
        for row in self.store.cache.values():
            if self.matches(row):
                self.update_review(row)
                if include_candidates:
                    self.update_candidate(row)
        for sid in self.targets:
            self.select(sid)
        self.publish("unverified.zip", self.unverified)
        self.publish("submission.zip", self.strict)
        if include_candidates:
            self.publish("candidates.zip", self.provisional)

    def matches(self, row):
        target = self.targets.get(row["solution_id"])
        return target is not None and row["fingerprint"] == target[2]

    def update_candidate(self, row):
        sid, key = row["solution_id"], row["input_hash"]
        if exportable_candidate(row):
            self.candidates[sid][key] = row
            return True
        return self.candidates[sid].pop(key, None) is not None

    def update_review(self, row):
        sid, key = row["solution_id"], row["input_hash"]
        evidence = row.get("evidence", {})
        observation = row.get("verdict") in ("WA", "RE") or (
            row.get("verdict") == "TLE" and
            (row.get("execution") or {}).get("timeout_kind") == "cpu")
        pending = (row["status"] == "candidate" and
                   evidence.get("validity") not in ("invalid", "provisional_invalid") and
                   not exportable_candidate(row) and
                   (observation or evidence.get("output_disagreement")))
        if pending:
            self.review[sid][key] = row
            return True
        return self.review[sid].pop(key, None) is not None

    def select(self, sid):
        task, solution, _ = self.targets[sid]
        verified = self.store.verified(task, solution)
        strict = verified[0] if verified else None
        strict_changed = self.update_selection(self.strict, sid, strict)
        provisional_changed = False
        if self.include_candidates:
            chosen = strict or max(self.candidates[sid].values(), key=candidate_rank, default=None)
            provisional_changed = self.update_selection(self.provisional, sid, chosen)
        pending = max(self.review[sid].values(), key=candidate_rank, default=None)
        review_changed = self.update_selection(self.unverified, sid, pending)
        return strict_changed, provisional_changed, review_changed

    @staticmethod
    def update_selection(entries, sid, row):
        if row is None:
            return entries.pop(sid, None) is not None
        key = row["input_hash"]
        if entries.get(sid) == key:
            return False
        entries[sid] = key
        return True

    def observe(self, row):
        if not self.matches(row):
            return
        sid, key = row["solution_id"], row["input_hash"]
        candidate_changed = self.include_candidates and self.update_candidate(row)
        review_changed = self.update_review(row)
        if not (candidate_changed or review_changed or self.strict.get(sid) == key or
                (row["status"] == "verified" and row.get("verdict") in SCORING)):
            return
        strict_changed, provisional_changed, review_changed = self.select(sid)
        if review_changed:
            self.publish("unverified.zip", self.unverified)
        if strict_changed:
            self.publish("submission.zip", self.strict)
        if provisional_changed:
            self.publish("candidates.zip", self.provisional)

    def publish(self, filename, entries):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for sid, key in sorted(entries.items()):
                task = self.targets[sid][0]
                try:
                    raw = self.store.read_input(task.id, key).encode("utf-8")
                except (OSError, ValueError):
                    continue
                archive.writestr(f"{sid}.in", raw)
        atomic_bytes(self.root / filename, data.getvalue())


def attempt_rank(row):
    """Prefer evidence that the input is legal and exposes a solution failure."""
    evidence = row.get("evidence", {})
    validity = evidence.get("validity")
    if validity in ("invalid", "provisional_invalid") or row["status"] in ("error", "invalid"):
        return None
    verdict = row.get("verdict")
    if verdict == "TLE" and not (evidence.get("cpu_timeout") or
                                (row.get("execution") or {}).get("timeout_kind") == "cpu"):
        verdict = None
    if row["status"] == "verified":
        priority = 5
    elif exportable_candidate(row):
        priority = 4
    elif verdict in SCORING:
        priority = 3
    elif evidence.get("output_disagreement"):
        priority = 2
    elif validity in ("trusted_validator", "provisional_validator"):
        priority = 1
    elif (row.get("execution") or {}).get("status") == "OK":
        priority = 0
    else:
        return None
    return (priority, not evidence.get("validator_disagreed",False), *candidate_rank(row))


def publish_best_effort(root, tasks, store):
    """Export the strongest actual search input for each attempted solution."""
    root = Path(root)
    targets = {sol["id"]: (task, task.fingerprint(sol))
               for task in tasks.values() for sol in task.solutions}
    samples = {task.id: {digest(sample["stdin"]) for sample in task.samples}
               for task in tasks.values()}
    counted_lines = {task.id for task in tasks.values() if has_counted_line_layout(task)}
    options = defaultdict(list)
    checked_shapes = {}
    for (sid, fingerprint, input_hash), row in store.cache.copy().items():
        target = targets.get(sid)
        if target is None or target[1] != fingerprint:
            continue
        if input_hash in samples[target[0].id] or row.get("evidence", {}).get("validity")=="official_sample":
            continue
        rank = attempt_rank(row)
        if rank is not None:
            evidence = row.get("evidence", {})
            if target[0].id in counted_lines and evidence.get("validity", "unknown") == "unknown":
                key = (target[0].id, input_hash)
                if key not in checked_shapes:
                    try:
                        checked_shapes[key] = matches_counted_line(store.read_input(*key))
                    except (OSError, ValueError):
                        checked_shapes[key] = None
                if checked_shapes[key] is None:
                    continue
                # A raw crash from a malformed count carries less weight.
                if not checked_shapes[key]:
                    rank = (-1, *rank)
            options[sid].append((rank, row))

    data = io.BytesIO()
    entries = {}
    with zipfile.ZipFile(data, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for sid, (task, _) in targets.items():
            for _, row in sorted(options[sid], key=lambda item: item[0], reverse=True):
                try:
                    raw = store.read_input(task.id, row["input_hash"]).encode("utf-8")
                except (OSError, ValueError):
                    continue
                evidence = row.get("evidence", {})
                archive.writestr(f"{sid}.in", raw)
                entries[sid] = {"source": row["strategy"], "status": row["status"],
                                "validity": evidence.get("validity", "unknown"),
                                "verdict": row.get("verdict"), "input_hash": row["input_hash"]}
                break

    summary = {"count": len(entries), "total": len(targets),
               "verified": sum(row["status"] == "verified" for row in entries.values()),
               "missing": sorted(set(targets) - entries.keys()), "entries": entries}
    # Coverage is not a score; retain the distinction in machine-readable reports.
    summary["quality"] = {
        "unconfirmed": sum(row["status"] != "verified" for row in entries.values()),
        "unknown_validity": sum(row["validity"] == "unknown" for row in entries.values()),
        "without_failure_verdict": sum(row["verdict"] not in SCORING for row in entries.values()),
        "warning": "Archive coverage is not a verified score. Unconfirmed inputs require review.",
    }
    atomic_bytes(root / "best-effort.zip", data.getvalue())
    atomic_bytes(root / "best-effort.json", json.dumps(summary, ensure_ascii=False, indent=2).encode())
    return summary
