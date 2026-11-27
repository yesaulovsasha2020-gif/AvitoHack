# Sandbox MVP

Build once: `docker build -t avitohack-sandbox:local sandbox`.
Run the integration tests: `python3 -m unittest discover -s sandbox/tests -v`.
Real dataset smoke test: `python3 -m sandbox.demo`.

- run(code, language, stdin="", timeout_s=1, memory_mb=256): auto-compile C++17 with -O2 and cache up to 32 successful or failed compilations in the Python process. Python and C++ execute in a fresh container.
- run_script: isolated Python generator; default CPU limit 10s.
- check_test: compare to the reference when available, repeat detected failures.
- check_all: check several solutions against one reference execution.
- stress_test: round-robin trusted generator iterables/factories, soft total time budget, seed, max_tests and target_verdicts. No parallel/batch runner yet.

A problem dict follows the root README; set reference_language explicitly for mixed languages.
For a verified result supply a trusted validator(input) -> bool or input_valid=True for a manually validated specific input.
For a unique token-based answer set comparison="tokens"; otherwise supply a trusted checker(input, expected, actual) -> bool.
Never load LLM-provided callbacks into the host Python process.
Without validation/reference or known comparison semantics, discrepancies are candidates only.
Dataset limits: 2 CPU seconds, 256 MiB (override default 1s).

Isolation: no network or host mounts, readonly root, non-root child, bounded PIDs, cgroup memory, address space, output, CPU and wall guard. Docker is not a hardened VM; do not expose the Docker socket or use this as a hostile multi-tenant judge.
CPU and peak RSS are measured for the main process (including reaped children where OS accounts for them); per-process CPU/AS limits are not whole-tree judge accounting. Wall safeguard timeouts are not verified CPU TLE. Memory allocation failure may appear as RE rather than MLE; cgroup OOM and measured peak can be recognized. Docker startup and compilation are excluded from measured runtime. Image version fixed per Python process; restart after rebuilding.
Fresh container per execution is deliberately conservative; batching and higher-throughput execution remain future work.
