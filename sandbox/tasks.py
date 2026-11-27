"""Public helpers for the numbered contest dataset."""
from pathlib import Path
import re

from .checker import check_all
from .runner import run


def _load(folder):
    folder = Path(folder)
    if not folder.is_dir():
        raise ValueError(f"Not a task directory: {folder}")
    files = {}
    prefixes = set()
    for path in sorted(folder.iterdir()):
        match = re.fullmatch(r"(.+)-(correct|[1-9][0-9]*)\.(py|cpp)", path.name)
        if not path.is_file() or not match:
            continue
        prefix, number, extension = match.groups()
        prefixes.add(prefix)
        if number in files:
            raise ValueError(f"Duplicate solution number: {number}")
        files[number] = dict(id=path.stem, code=path.read_text(encoding="utf-8"),
                             language="python" if extension == "py" else "cpp")
    if len(prefixes) != 1 or "correct" not in files:
        raise ValueError("Expected one task with <id>-correct.py/.cpp and numbered solutions")
    return files


def check_folder(folder, test_input, solution=None, *, input_valid=False,
                 comparison=None, checker=None, validator=None, workers=1,
                 timeout_s=2, memory_mb=256):
    """Check all numbered solutions, or one by number, using one reference."""
    files = _load(folder)
    ref = files.pop("correct")
    if solution is not None:
        key = str(solution)
        if key not in files:
            raise ValueError(f"Unknown numbered solution: {key}")
        files = {key: files[key]}
    problem = dict(reference_code=ref["code"], reference_language=ref["language"],
                   input_valid=input_valid, comparison=comparison, checker=checker,
                   validator=validator, time_limit_s=timeout_s, memory_limit_mb=memory_mb)
    return check_all(problem, test_input,
                     [files[k] for k in sorted(files, key=int)], workers=workers)


def run_solution(folder, solution, test_input, *, timeout_s=2, memory_mb=256):
    """Run one numbered solution or 'correct', without comparing outputs."""
    files = _load(folder)
    key = str(solution)
    if key not in files:
        raise ValueError(f"Unknown solution: {key}")
    item = files[key]
    return run(item["code"], item["language"], test_input,
               timeout_s=timeout_s, memory_mb=memory_mb)


