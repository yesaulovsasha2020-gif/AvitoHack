"""Append-only local corpus. Exact inputs are content-addressed, never replaced."""
import json
import os
import re
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime, timezone

from .dataset import digest

SCORING = {"WA","RE","TLE"}

# All store instances for a run share the journal lock; only the live
# shared instance is used for concurrent writes.
_LOCKS={}
_LOCKS_GUARD=threading.Lock()

def _run_lock(root):
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(str(root.resolve()),threading.RLock())


def atomic_bytes(path,data):
    path = Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp = tempfile.mkstemp(prefix=".tmp-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def short(value,limit=1000):
    if not isinstance(value,str):
        return value
    return value if len(value)<=limit else value[:limit] + " [truncated]"


def compact(result):
    info = {k:result[k] for k in ("status","verdict","reason","evidence","validator_reason") if k in result}
    for key in ("actual","expected"):
        if key in result:
            info[key] = short(result[key])
            if isinstance(result[key],str):
                info[key+"_sha256"] = digest(result[key])
    for key in ("execution","repeat_execution","reference"):
        if isinstance(result.get(key),dict):
            run = result[key]
            info[key] = {k:run[k] for k in ("status","exit_code","cpu_s","elapsed_s","memory_mb",
                        "timeout_kind","stage") if k in run}
            if run.get("stderr"):
                info[key]["stderr"] = short(run["stderr"])
    return info


class RunStore:
    """One writer per directory. Historical records remain after rechecks."""
    def __init__(self,root,*,on_record=None):
        self.root = Path(root)
        self._on_record = on_record
        self.root.mkdir(parents=True,exist_ok=True)
        self.journal = self.root/"checks.jsonl"
        self._lock=_run_lock(self.root)
        self._inputs={}
        self._incomplete_journal_tail=False
        self.records = []
        self.cache = {}
        self._by_solution = {}
        self._history_by_solution = {}
        self.hits = {}
        self.compile_failures = {}
        with self._lock:
            if self.journal.exists():
                with self.journal.open("rb") as file:
                    for line in file:
                        if not line.endswith(b"\n"):
                            self._incomplete_journal_tail=True
                            break  # A record commits only once its line is complete.
                        if line.strip():
                            self._index(json.loads(line))

    @contextmanager
    def input_guard(self,task,stdin,*,blocking=True):
        """Serialize identical input checks, not independent inputs."""
        key=(task.id,digest(stdin))
        with self._lock:
            entry=self._inputs.setdefault(key,[threading.RLock(),0])
            entry[1]+=1
        acquired=entry[0].acquire(blocking=blocking)
        try:
            yield acquired
        finally:
            if acquired:
                entry[0].release()
            with self._lock:
                entry[1]-=1
                if not entry[1]:
                    del self._inputs[key]

    def _index(self,record):
        self.records.append(record)
        self.cache[(record["solution_id"],record["fingerprint"],record["input_hash"])] = record
        key=(record["solution_id"],record["fingerprint"])
        self._by_solution.setdefault(key,{})[record["input_hash"]]=record
        self._history_by_solution.setdefault(key,[]).append(record)
        execution=record.get("execution",{})
        if execution.get("status")=="CE" and execution.get("stage")=="compile":
            self.compile_failures[key]=record
        elif execution.get("stage")=="run":
            self.compile_failures.pop(key,None)
        group=self.hits.setdefault(key,{})
        if record["status"]=="verified" and record.get("verdict") in SCORING:
            group[record["input_hash"]]=record
        else:
            group.pop(record["input_hash"],None)

    def input_path(self,problem_id,input_hash):
        pid = str(problem_id)
        if not re.fullmatch(r"[1-9][0-9]{0,5}",pid) or not re.fullmatch(r"[a-f0-9]{64}",input_hash):
            raise ValueError("invalid input ID")
        return self.root/"corpus"/pid/(input_hash+".in")

    def save_input(self,problem_id,stdin):
        raw = stdin.encode("utf-8")
        key = digest(raw)
        path = self.input_path(problem_id,key)
        if not path.exists():
            atomic_bytes(path,raw)
        return key

    def read_input(self,problem_id,input_hash):
        raw = self.input_path(problem_id,input_hash).read_bytes()
        if digest(raw)!=input_hash:
            raise ValueError("input file corrupted")
        return raw.decode("utf-8")

    def append(self,task,solution,stdin,result,*,strategy):
        key = self.save_input(task.id,stdin)
        return self._append(task,solution,key,len(stdin.encode("utf-8")),
                            result,strategy=strategy)

    def reject_unreadable_export(self,task,solution,record,reason):
        """Revoke export eligibility, never create a hit without input bytes."""
        if (record.get("problem_id")!=task.id or record.get("solution_id")!=solution["id"]
                or record.get("fingerprint")!=task.fingerprint(solution)):
            raise ValueError("unreadable export record does not match current task fingerprint")
        return self._append(task,solution,record["input_hash"],record.get("input_bytes",0),
                            {"status":"error","reason":"export input unreadable: "+reason},
                            strategy="export_recheck")

    def _append(self,task,solution,input_hash,input_bytes,result,*,strategy):
        if not re.fullmatch(r"[a-f0-9]{64}",str(input_hash)):
            raise ValueError("invalid input hash")
        if type(input_bytes) is not int or input_bytes<0:
            raise ValueError("invalid input byte count")
        record = dict(problem_id=task.id,solution_id=solution["id"],
                      fingerprint=task.fingerprint(solution),input_hash=input_hash,
                      input_bytes=input_bytes,strategy=strategy,
                      timestamp=datetime.now(timezone.utc).isoformat(),**compact(result))
        with self._lock:
            if self._incomplete_journal_tail:
                with self.journal.open("rb+") as file:
                    contents=file.read()
                    if contents and not contents.endswith(b"\n"):
                        file.truncate(contents.rfind(b"\n")+1)
                self._incomplete_journal_tail=False
            with self.journal.open("a",encoding="utf-8") as file:
                file.write(json.dumps(record,ensure_ascii=False)+"\n")
                file.flush()
                os.fsync(file.fileno())
            self._index(record)
            if self._on_record is not None:
                self._on_record(record)
        return record

    def lookup(self,task,solution,stdin):
        with self._lock:
            return self.cache.get((solution["id"],task.fingerprint(solution),digest(stdin)))

    def records_for(self,task,solution,*,latest_only=False):
        """Stable snapshot of only the requested solution/fingerprint."""
        key=(solution["id"],task.fingerprint(solution))
        with self._lock:
            if latest_only:
                return list(self._by_solution.get(key,{}).values())
            return list(self._history_by_solution.get(key,[]))

    def compile_failure(self,task,solution):
        with self._lock:
            return self.compile_failures.get((solution["id"],task.fingerprint(solution)))

    def verified(self,task,solution):
        fingerprint = task.fingerprint(solution)
        # Last result for an input governs eligibility; earlier results are retained.
        with self._lock:
            rows = list(self.hits.get((solution["id"],fingerprint),{}).values())
        def priority(record):
            verdict = record["verdict"]
            stderr = record.get("execution",{}).get("stderr","") or ""
            # Prefer deterministic wrong answers, then clear runtime errors,
            # then CPU limits. Allocation failures may be MLE on another judge.
            if verdict == "WA":
                rank = 0
            elif verdict == "RE" and not any(x in stderr.lower() for x in
                    ("bad_alloc","memoryerror","cannot allocate memory","out of memory")):
                rank = 1
            elif verdict == "TLE":
                rank = 2
            else:
                rank = 3
            return rank,record["input_bytes"],record["input_hash"]
        return sorted(rows,key=priority)
