"""Manual checks against a folder of contest solutions."""
import argparse
import json
from pathlib import Path
import re
import sys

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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", help="Task directory, e.g. data/problems/1")
    parser.add_argument("solution", nargs="?", help="Number or 'correct'; omit for all")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--input", "-i", help="Input text (otherwise read stdin)")
    source.add_argument("--file", "-f", type=Path, help="Read input from file")
    parser.add_argument("--raw", action="store_true", help="Run selected solution without reference")
    parser.add_argument("--valid", action="store_true", help="Confirm input was manually validated")
    parser.add_argument("--tokens", action="store_true", help="Confirm unique token-based output")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--time", type=float, default=2)
    parser.add_argument("--memory", type=int, default=256)
    parser.add_argument("--json", action="store_true", help="Show full result as JSON")
    args = parser.parse_args()
    if args.raw and args.solution is None:
        parser.error("--raw requires a solution number or correct")
    try:
        test = (args.file.read_text(encoding="utf-8") if args.file is not None else
                args.input if args.input is not None else sys.stdin.read())
        limits = dict(timeout_s=args.time, memory_mb=args.memory)
        if args.raw or args.solution == "correct":
            result = run_solution(args.folder, args.solution, test, **limits)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result["status"] == "OK" else 1
        results = check_folder(args.folder, test, args.solution,
                               input_valid=args.valid, comparison="tokens" if args.tokens else None,
                               workers=args.workers, **limits)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        for sid, r in results.items():
            e = r.get("execution") or {}
            cpu = e.get("cpu_s")
            memory = e.get("memory_mb")
            print(f"{sid}: {r['status']} {r.get('verdict') or e.get('status') or ''}"
                  f" | CPU {cpu:.3f}s" if cpu is not None else
                  f"{sid}: {r['status']} {r.get('verdict') or ''}", end="")
            print(f" | RSS {memory:.1f} MiB" if memory is not None else "")
            print(f"  expected: {r.get('expected')!r}")
            print(f"  actual:   {r.get('actual')!r}")
            if r.get("reason"):
                print("  reason:   " + r["reason"])
            diagnostic = e.get("stderr") or (r.get("reference") or {}).get("stderr")
            if diagnostic:
                print(f"  stderr:   {diagnostic[:1000]}")
        if not args.valid or not args.tokens:
            print("Note: use --valid only for validated input; --tokens only for unique token output.")
    return int(any(r["status"] == "error" for r in results.values()))


if __name__ == "__main__":
    sys.exit(main())
