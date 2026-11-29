"""Publish recoverable ZIP snapshots from the durable contest check journal."""
from collections import defaultdict
import io
from pathlib import Path
import zipfile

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
