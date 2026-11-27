"""Sequential MVP stress loop; trusted generator iterators yield stdin strings."""
from time import monotonic

from .checker import check_test


def stress_test(problem, generators, *, max_tests=10_000, max_time_s=60,
                timeout_s=None, memory_mb=None, seed=42, stop_on_first=True,
                target_verdicts=("WA", "RE", "TLE", "MLE", "OLE")):
    """Round-robin iterables or trusted factories(seed) -> iterable.
    Time budget is checked between tests, not a hard interruption deadline.
    Untrusted generator source must be executed through run_script, not here.
    """
    problem = dict(problem)
    if timeout_s is not None:
        problem["time_limit_s"] = timeout_s
    if memory_mb is not None:
        problem["memory_limit_mb"] = memory_mb
    active = [iter(g(seed + i) if callable(g) else g) for i, g in enumerate(generators)]
    deadline = monotonic() + max_time_s
    seen = set()
    findings = []
    checked = attempts = 0
    while active and attempts < max_tests and monotonic() < deadline:
        generator = active.pop(0)
        try:
            test = next(generator)
        except StopIteration:
            continue
        active.append(generator)
        attempts += 1
        if test in seen:
            continue
        seen.add(test)
        checked += 1
        result = check_test(problem, test)
        if result.get("verdict") in target_verdicts:
            findings.append(dict(result, input=test))
            if stop_on_first and result["status"] == "verified":
                break
    return {"tests_checked": checked, "attempts": attempts, "findings": findings,
            "status": "verified" if any(r["status"] == "verified" for r in findings) else
            ("candidate" if findings else ("budget_exceeded" if active else "not_found"))}
