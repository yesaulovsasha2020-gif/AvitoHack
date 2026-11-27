"""Compare against a reference; distinguish evidence from verified failures."""
from concurrent.futures import ThreadPoolExecutor

from .runner import Sandbox, run


def _limits(problem):
    return dict(timeout_s=problem.get("time_limit_s", 1.0),
                memory_mb=problem.get("memory_limit_mb", 256))


def _reference(problem, test_input, runner=run):
    oracle = problem.get("oracle")
    if callable(oracle):
        # Trusted evaluator callback only; never execute agent-provided code here.
        try:
            return {"status": "OK", "stdout": oracle(test_input)}
        except Exception as exc:
            return {"status": "ERROR", "stderr": f"oracle: {type(exc).__name__}: {exc}"}
    if not problem.get("reference_code"):
        return None
    return runner(problem["reference_code"], problem.get("reference_language", problem.get("language")),
               test_input, **_limits(problem))


def _validity(problem, test_input):
    validator = problem.get("validator")
    if callable(validator):
        return bool(validator(test_input))  # trusted host callback only
    return problem.get("input_valid") is True


def _compare(problem, test_input, actual, reference):
    checker = problem.get("checker")
    if callable(checker):
        return bool(checker(test_input, reference["stdout"], actual["stdout"])), True
    equal = actual["stdout"].split() == reference["stdout"].split()
    return equal, problem.get("comparison") == "tokens"


def _verdict(problem, test_input, actual, reference):
    if actual["status"] in ("RE", "TLE", "MLE", "OLE"):
        return actual["status"], actual.get("timeout_kind") != "wall" or problem.get("time_kind") == "wall"
    if actual["status"] != "OK" or not reference or reference["status"] != "OK":
        return None, False
    equal, known = _compare(problem, test_input, actual, reference)
    return (None if equal else "WA"), known


def _check(problem, test_input, reference, valid, runner=run):
    if problem.get("validator") and not valid:
        return {"status": "invalid"}
    if reference and reference["status"] != "OK":
        return {"status": "error", "reason": "reference failed", "reference": reference}
    actual = runner(problem["code"], problem["language"], test_input, **_limits(problem))
    result = {"actual": actual["stdout"], "execution": actual,
              "expected": reference["stdout"] if reference else None}
    if actual.get("stage") == "compile" or actual["status"] in ("CE", "ERROR"):
        return dict(result, status="error", reason="compile or runner failure")
    verdict, sound = _verdict(problem, test_input, actual, reference)
    if not verdict:
        return dict(result, status="passed" if valid and reference and sound else "candidate",
                    reason="matching output" if reference else "no reference")
    confirmed = bool(valid and sound and (reference or verdict in ("RE", "TLE")))
    if confirmed:
        repeat = runner(problem["code"], problem["language"], test_input, **_limits(problem))
        result["repeat_execution"] = repeat
        repeated, repeat_sound = _verdict(problem, test_input, repeat, reference)
        confirmed = repeated == verdict and repeat_sound
    return dict(result, status="verified" if confirmed else "candidate", verdict=verdict)


def check_test(problem: dict, test_input: str, *, runner=run) -> dict:
    valid = _validity(problem, test_input)
    if problem.get("validator") and not valid:
        return {"status": "invalid"}
    return _check(problem, test_input, _reference(problem, test_input, runner), valid, runner)


def check_all(problem: dict, test_input: str, solutions: list[dict], *, workers=1) -> dict:
    """Reference runs once; optional parallel checking reuses a lazy worker pool."""
    if not isinstance(workers, int) or not 1 <= workers <= 32:
        raise ValueError("workers must be between 1 and 32")
    valid = _validity(problem, test_input)
    if problem.get("validator") and not valid:
        return {s["id"]: {"status": "invalid"} for s in solutions}

    def evaluate(runner, executor=None):
        reference = _reference(problem, test_input, runner)

        def one(s):
            return s["id"], _check(
                dict(problem, code=s["code"], language=s["language"],
                     reference_language=problem.get("reference_language", problem.get("language"))),
                test_input, reference, valid, runner)

        return dict(map(one, solutions) if executor is None else executor.map(one, solutions))

    if workers == 1:
        return evaluate(run)
    with Sandbox(workers=workers) as pool, ThreadPoolExecutor(max_workers=workers) as executor:
        return evaluate(pool.run, executor)
