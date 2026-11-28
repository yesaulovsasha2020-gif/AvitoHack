# Benchmark report

Stop: complete | dataset: local
Verified: 5 / 5; provisional: 0; unsolved: 0
Qwen usage (this run, including reservations): 3769 input / 720 output; 2 requests
All benchmark runs combined: 81933 / 400000 tokens; left: 318067

## Tool usage

| Origin / tool | Calls |
|---|---:|
| model:try_test | 2 |

## Task 1

Stage: done; checks: 119; input/output tokens: 3769/720

| Solution | Result | Verdict | First verified by | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---:|---:|
| 1-1 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 4 |
| 1-2 | verified | WA | model:coached:try_test | model:coached:try_test | 609 | 44 |
| 1-3 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 6 |
| 1-4 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 20 |
| 1-5 | verified | WA | model:coached:try_test | model:coached:try_test | 111 | 45 |

Tool calls: model:try_test=2
Preparation: tasks/1/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Tool log (all sessions)

| Task | Solution | Session | Round | Origin | Tool | Status | Checked | Seconds |
|---|---|---|---:|---|---|---|---:|---:|
| 1 | 1-2 | qwen | 1 | model | try_test | verified | - | 0.985 |
| 1 | 1-5 | qwen | 1 | model | try_test | verified | - | 0.494 |

## Raw logs

[timeline.md](timeline.md): readable chronological model responses, tool calls and controller decisions.
events.jsonl: task stages and scheduler decisions.
sessions/qwen/<solution>/requests.jsonl: complete model requests.
sessions/qwen/<solution>/rounds.jsonl: raw model answers, usage, API errors.
sessions/{qwen,manual}/<solution>/trace.jsonl: tool arguments and bounded results.
sessions/{qwen,manual}/<solution>/rag-provenance.jsonl: original and adapted input IDs.
checks.jsonl: each judge result; corpus/<task>/<hash>.in: exact input.
A provisional candidate is not a verified countertest. No secrets are recorded by the runner.
