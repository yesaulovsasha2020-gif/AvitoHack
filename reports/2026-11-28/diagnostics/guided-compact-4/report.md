# Benchmark report

Stop: complete | dataset: local
Verified: 5 / 5; provisional: 0; unsolved: 0
Qwen usage (this run, including reservations): 2653 input / 809 output; 3 requests
All benchmark runs combined: 63556 / 400000 tokens; left: 336444

## Tool usage

| Origin / tool | Calls |
|---|---:|
| auto:rag_replay | 1 |
| auto:try_tests | 2 |
| model:install_generator | 1 |
| model:try_test | 1 |

## Task 4

Stage: done; checks: 100; input/output tokens: 2653/809

| Solution | Result | Verdict | First verified by | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---:|---:|
| 4-1 | verified | WA | model:targeted:try_test | model:targeted:try_test | 120 | 36 |
| 4-2 | verified | RE | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 12 |
| 4-3 | verified | WA | auto:rag:rag_replay | auto:rag:rag_replay | 0 | 28 |
| 4-4 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 12 |
| 4-5 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 12 |

Tool calls: auto:rag_replay=1, auto:try_tests=2, model:install_generator=1, model:try_test=1
Preparation: tasks/4/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Tool log (all sessions)

| Task | Solution | Session | Round | Origin | Tool | Status | Checked | Seconds |
|---|---|---|---:|---|---|---|---:|---:|
| 4 | 4-1 | manual | 0 | auto | try_tests | checked | 2 | 1.228 |
| 4 | 4-1 | manual | 0 | auto | try_tests | checked | 24 | 6.46 |
| 4 | 4-1 | manual | 0 | auto | rag_replay | checked | 9 | 2.507 |
| 4 | 4-1 | qwen | 1 | model | try_test | verified | - | 0.277 |

## Raw logs

[timeline.md](timeline.md): readable chronological model responses, tool calls and controller decisions.
events.jsonl: task stages and scheduler decisions.
sessions/qwen/<solution>/requests.jsonl: complete model requests.
sessions/qwen/<solution>/rounds.jsonl: raw model answers, usage, API errors.
sessions/{qwen,manual}/<solution>/trace.jsonl: tool arguments and bounded results.
sessions/{qwen,manual}/<solution>/rag-provenance.jsonl: original and adapted input IDs.
checks.jsonl: each judge result; corpus/<task>/<hash>.in: exact input.
A provisional candidate is not a verified countertest. No secrets are recorded by the runner.
