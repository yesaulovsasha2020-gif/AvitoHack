"""Smoke-test two actual tasks with manually validated inputs."""
import json
from pathlib import Path

from .checker import check_all


def demo():
    root = Path(__file__).resolve().parents[1] / "data/problems"
    cases = [("1", "3 2 2 2 1\n"), ("2", "12\n14\n"), ("2", "1000000000\n1000000000\n")]
    for task, test in cases:
        folder = root / task
        ref = next(folder.glob("*-correct.*"))
        lang = lambda path: "python" if path.suffix == ".py" else "cpp"
        problem = dict(reference_code=ref.read_text(), reference_language=lang(ref),
                       time_limit_s=2, memory_limit_mb=256, comparison="tokens", input_valid=True)
        solutions = [dict(id=p.stem, code=p.read_text(), language=lang(p)) for p in sorted(folder.glob("*-*.*")) if p != ref]
        results = check_all(problem, test, solutions)
        for sid, r in results.items():
            e = r.get("execution", {})
            print(json.dumps(dict(problem_id=task, solution_id=sid, input=test,
                                  status=r["status"], verdict=r.get("verdict"),
                                  expected=r.get("expected"), actual=r.get("actual"),
                                  cpu_s=e.get("cpu_s"), error=r.get("reason"),
                                  stderr=e.get("stderr", "")[:300]), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    demo()
