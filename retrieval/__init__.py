"""Historical countertest retrieval; all candidates require sandbox validation."""
from collections.abc import Iterable
import os
from pathlib import Path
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
    with sqlite3.connect(db_path.as_uri()+"?mode=ro", uri=True) as db:
        return [r[0] for r in db.execute(
            "SELECT DISTINCT input FROM hacks WHERE task_id=? AND length(input)>0 AND length(input)<=1000000 ORDER BY length(input), input LIMIT 100", (pid.upper(),))]


def search_examples(problem: dict, top_k: int = 3, tests_per_task: int = 2, max_result_chars: int = 3500):
    """Return compact historical examples for LLM adaptation, NOT ready stdin."""
    from .agent_tool import search_countertests
    return search_countertests(problem.get("statement", ""), top_k=top_k,
                                tests_per_task=tests_per_task,
                                max_result_chars=max_result_chars)


def search_bugs(problem: dict, hypothesis: str = "", top_k: int = 3,
                max_result_chars: int = 3000, task_ids=()):
    """Find historical C repair patterns similar to the supplied source code.

    Cross-language matches are heuristic. Never run these historical programs.
    Missing optional Codeflaws index returns an empty list.
    """
    import json
    from . import codeflaws
    if not 1 <= top_k <= 10 or not 500 <= max_result_chars <= 20000:
        raise ValueError("Invalid retrieval budget")
    if not codeflaws.DB.is_file():
        return []
    engine = _bug_search()
    result = []
    for item in engine.search(problem.get("code", ""), hypothesis, top_k, task_ids):
        if len(json.dumps(result + [item], ensure_ascii=False)) > max_result_chars:
            item = dict(item, repair_examples=item["repair_examples"][:1], countertests=[])
        if len(json.dumps(result + [item], ensure_ascii=False)) > max_result_chars:
            break
        result.append(item)
    return result


def _bug_search():
    from .codeflaws import BugSearch
    return _cached_bug_search(BugSearch)


from functools import lru_cache


@lru_cache(maxsize=1)
def _cached_bug_search(cls):
    return cls()


def search_context(problem: dict, hypothesis: str = "", max_result_chars: int = 5000,
                   task_examples=None):
    """Combined bounded context; reuse task_examples across solutions of one task."""
    import json
    if not 1000 <= max_result_chars <= 20000:
        raise ValueError("Invalid combined context budget")
    if task_examples is None:
        task_examples = search_examples(problem, max_result_chars=max_result_chars // 2)
    bugs = search_bugs(problem, hypothesis, max_result_chars=max_result_chars // 2,
                       task_ids=[x["id"] for x in task_examples])
    result = {"task_examples": list(task_examples), "bug_examples": bugs}
    while len(json.dumps(result, ensure_ascii=False)) > max_result_chars:
        key = max(result, key=lambda k: len(json.dumps(result[k], ensure_ascii=False)))
        if not result[key]: break
        result[key].pop()
    return result
