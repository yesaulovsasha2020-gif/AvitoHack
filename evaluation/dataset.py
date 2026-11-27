"""Load the numbered contest dataset without exposing reference code to agents."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re

from .validators import validator_for
from .checkers import (file_manager_checker,file_manager_oracle,
                       tournament_checker,tournament_oracle)

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/problems"


def digest(data):
    if isinstance(data,str):
        data = data.encode("utf-8")
    return sha256(data).hexdigest()


def read_source(path):
    return {"id":path.stem,"code":path.read_text(encoding="utf-8"),
            "language":"python" if path.suffix==".py" else "cpp"}


@dataclass
class Task:
    id: str
    statement: str
    solutions: list
    judge: dict
    judge_hash: str

    def agent_problem(self, solution_id):
        solution = next(s for s in self.solutions if s["id"] == solution_id)
        return dict(solution,problem_id=self.id,statement=self.statement,
                    time_limit_s=self.judge["time_limit_s"],
                    memory_limit_mb=self.judge["memory_limit_mb"])

    def fingerprint(self, solution):
        return digest(self.judge_hash+"\0"+solution["language"]+"\0"+solution["code"])


def load_task(problem_id, root=DATA):
    pid = str(problem_id)
    if pid not in [str(i) for i in range(1,11)]:
        raise ValueError("unknown problem")
    folder = Path(root)/pid
    statement = (folder/"statement.md").read_text(encoding="utf-8")
    sources = {}
    for path in folder.iterdir():
        m = re.fullmatch(re.escape(pid)+r"-(correct|[1-5])\.(?:py|cpp)",path.name)
        if m:
            if m[1] in sources:
                raise ValueError("duplicate solution")
            sources[m[1]] = read_source(path)
    if set(sources)!={"correct","1","2","3","4","5"}:
        raise ValueError("incomplete dataset")
    ref = sources.pop("correct")
    limit = 0.5 if pid=="3" else 2
    judge = dict(validator=validator_for(pid),time_limit_s=limit,
                 memory_limit_mb=256,comparison="tokens",
                 reference_code=ref["code"],reference_language=ref["language"])
    if pid=="3":
        judge.update(oracle=file_manager_oracle,checker=file_manager_checker)
    elif pid=="7":
        judge.update(oracle=tournament_oracle,checker=tournament_checker)
    # Include judge semantics and sandbox limits in the persisted cache key.
    code_hashes = [digest((ROOT/path).read_bytes()) for path in (
        "evaluation/dataset.py","evaluation/validators.py","evaluation/checkers.py",
        "sandbox/checker.py","sandbox/runner.py","sandbox/worker.py","sandbox/Dockerfile")]
    key = digest("\0".join([statement,ref["code"],ref["language"],str(limit),"256"]+code_hashes))
    return Task(pid,statement,[sources[str(i)] for i in range(1,6)],judge,key)


def examples(task):
    return re.findall(r"\*\*Ввод\*\*\s*\x60\x60\x60\n(.*?)\x60\x60\x60",task.statement,re.S)
