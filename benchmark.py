"""Evaluate the pipeline on a JSONL dataset (one problem per line)."""
import argparse
import json
from collections import Counter
from time import perf_counter

from main import solve


def evaluate(problems, solve_fn=solve):
    counts = Counter()
    start = perf_counter()
    for problem in problems:
        result = solve_fn(problem)
        counts[result["status"]] += 1
        print(json.dumps({"id": problem.get("id"), **result}, ensure_ascii=False))
    return {"total": sum(counts.values()), "verified": counts["verified"],
            "statuses": dict(counts), "elapsed_s": round(perf_counter() - start, 3)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset", help="JSONL file")
    args = parser.parse_args()
    with open(args.dataset, encoding="utf-8") as file:
        print(json.dumps(evaluate(json.loads(line) for line in file if line.strip()),
                         ensure_ascii=False))
