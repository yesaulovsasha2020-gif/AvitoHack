"""Round-robin stress search with an optional bounded worker pool."""
from concurrent.futures import ThreadPoolExecutor
from time import monotonic

from .checker import check_test
from .runner import Sandbox, run


def stress_test(problem, generators, *, max_tests=10_000, max_time_s=60,
                timeout_s=None, memory_mb=None, seed=42, stop_on_first=True,
                target_verdicts=("WA", "RE", "TLE", "MLE", "OLE"), workers=1):
    """Trusted iterables or factories(seed) -> iterable; never execute LLM code here.
    Budgets are soft for in-flight tests. Parallel mode finishes a bounded wave.
    Validator/checker callbacks must be thread-safe when workers > 1.
    """
    if not isinstance(workers, int) or not 1 <= workers <= 32:
        raise ValueError("workers must be between 1 and 32")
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

    def search(runner, executor=None):
        nonlocal checked, attempts
        def verify(test):
            return check_test(problem, test, runner=runner)
        while active and attempts < max_tests and monotonic() < deadline:
            batch = []
            while active and attempts < max_tests and len(batch) < workers and monotonic() < deadline:
                generator = active.pop(0)
                try:
                    test = next(generator)
                except StopIteration:
                    continue
                active.append(generator)
                attempts += 1
                if test not in seen:
                    seen.add(test)
                    batch.append(test)
            results = map(verify, batch) if executor is None else executor.map(verify, batch)
            for test, result in zip(batch, results):
                checked += 1
                if result.get("verdict") in target_verdicts:
                    findings.append(dict(result, input=test))
            if stop_on_first and any(r["status"] == "verified" for r in findings):
                break

    if workers == 1:
        search(run)
    else:
        with Sandbox(workers=workers) as pool, ThreadPoolExecutor(max_workers=workers) as executor:
            search(pool.run, executor)
    return {"tests_checked": checked, "attempts": attempts, "findings": findings,
            "status": "verified" if any(r["status"] == "verified" for r in findings) else
            ("candidate" if findings else ("budget_exceeded" if active else "not_found"))}
