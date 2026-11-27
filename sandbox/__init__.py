"""Owner 2: isolated C++/Python execution and verification."""


def run(code: str, language: str, stdin: str = "", *, timeout_s: float = 2,
        memory_mb: int = 256) -> dict:
    """Return stdout, stderr, exit_code, timed_out, elapsed_s.

    Implement using an isolated runtime (e.g. Docker): no network, no
    secrets/host filesystem, no root, bounded CPU/memory/PIDs/output.
    Compilation errors must be reported separately from runtime errors.
    Do not implement an unrestricted subprocess fallback.
    """
    raise NotImplementedError("Isolated execution is not implemented yet")


def check_test(problem: dict, test_input: str) -> dict:
    """Return status: verified / candidate / passed / invalid / error.

    verified requires valid input and a reproducible WA/RE/TLE under the
    task's limits. Use reference/checker where available; do not compare
    raw stdout for tasks with multiple valid outputs. If validity or
    correctness cannot be established, use candidate, not verified.

    Optional fields: verdict (WA/RE/TLE), expected, actual, reason.
    """
    raise NotImplementedError("Counterexample verification is not implemented yet")
