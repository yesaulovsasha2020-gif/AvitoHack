"""Entry point and orchestration. Problem is a plain dict; see README."""
import argparse
import json

import agent
import retrieval
import sandbox


def solve(problem, *, retrieve=None, search=None, check=None, max_tests=1000):
    """Check retrieved tests first, then let the agent search with try_test."""
    retrieve = retrieve or retrieval.find_tests
    search = search or agent.search
    check = check or sandbox.check_test
    seen = set()
    candidate = None
    confirmed = None

    def try_test(test_input):
        nonlocal candidate, confirmed
        if confirmed is not None:
            return confirmed
        if test_input in seen:
            return {"status": "duplicate"}
        if len(seen) >= max_tests:
            return {"status": "budget_exceeded"}
        seen.add(test_input)
        result = dict(check(problem, test_input), input=test_input)
        if result["status"] == "verified":
            confirmed = result
        elif result["status"] == "candidate" and candidate is None:
            candidate = result
        return result

    try:
        for test_input in retrieve(problem):
            result = try_test(test_input)
            if result["status"] in ("verified", "budget_exceeded"):
                break
        if confirmed is None and len(seen) < max_tests:
            search(problem, try_test)
    except NotImplementedError as exc:
        if confirmed is None:
            return dict(candidate or {"status": "not_implemented"},
                        reason=str(exc), tests_checked=len(seen))

    return dict(confirmed or candidate or {
        "status": "budget_exceeded" if len(seen) >= max_tests else "not_found"
    }, tests_checked=len(seen))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("problem", help="Path to a JSON problem")
    parser.add_argument("--max-tests", type=int, default=1000)
    args = parser.parse_args()
    with open(args.problem, encoding="utf-8") as file:
        problem = json.load(file)
    print(json.dumps(solve(problem, max_tests=args.max_tests), ensure_ascii=False))
