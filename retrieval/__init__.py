"""Historical countertest retrieval; all candidates require sandbox validation."""
from collections.abc import Iterable
import os
from pathlib import Path
from contextlib import closing
import re
import sqlite3


def _database_path():
    root = Path(os.environ.get("AVITOHACK_RETRIEVAL_HOME", str(Path(__file__).resolve().parent / ".cache"))).expanduser().resolve()
    return root / "index" / "codehacks.sqlite"


def find_tests(problem: dict) -> Iterable[str]:
    """Return historical stdin only for an explicitly identified original CF problem.

    codeforces_id must be verified provenance (e.g. '1132E'), not a similarity
    guess or the contest's local problem id. Similar tasks go to search_examples.
    The orchestrator must validate every candidate in the sandbox.
    """
    pid = problem.get("codeforces_id")
    if not isinstance(pid, str) or not re.fullmatch(r"[0-9]+[A-Za-z][A-Za-z0-9]*", pid):
        return []
    db_path = _database_path()
    if not db_path.is_file():
        return []
    with closing(sqlite3.connect(db_path.as_uri()+"?mode=ro", uri=True)) as db:
        return [r[0] for r in db.execute(
            "SELECT DISTINCT input FROM hacks WHERE task_id=? AND length(input)>0 AND length(input)<=1000000 ORDER BY length(input), input LIMIT 100", (pid.upper(),))]


def search_examples(problem: dict, top_k: int = 3, tests_per_task: int = 2, max_result_chars: int = 3500):
    """Return compact historical examples for LLM adaptation, NOT ready stdin."""
    from .agent_tool import search_countertests
    return search_countertests(problem.get("statement", ""), top_k=top_k,
                                tests_per_task=tests_per_task,
                                max_result_chars=max_result_chars)
