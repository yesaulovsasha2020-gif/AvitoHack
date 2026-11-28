# Benchmark report

Stop: complete | dataset: local
Verified: 3 / 5; provisional: 0; unsolved: 2
Qwen usage (this run, including reservations): 852 input / 164 output; 1 requests
All benchmark runs combined: 89410 / 400000 tokens; left: 310590

## Tool usage

| Origin / tool | Calls |
|---|---:|
| model:generate_and_test | 1 |

## Task 7

Stage: done; checks: 143; input/output tokens: 852/164

| Solution | Result | Verdict | First verified by | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---:|---:|
| 7-1 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 3 |
| 7-2 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 7 |
| 7-3 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 3 |
| 7-4 | unsolved | - | - | - | 164 | 65 |
| 7-5 | unsolved | - | - | - | 0 | 65 |

Tool calls: model:generate_and_test=1
Preparation: tasks/7/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Tool log (all sessions)

| Task | Solution | Session | Round | Origin | Tool | Status | Checked | Seconds |
|---|---|---|---:|---|---|---|---:|---:|
| 7 | 7-4 | qwen | 1 | model | generate_and_test | checked | 22 | 5.449 |

## Raw logs

[timeline.md](timeline.md): readable chronological model responses, tool calls and controller decisions.
events.jsonl: task stages and scheduler decisions.
sessions/qwen/<solution>/requests.jsonl: complete model requests.
sessions/qwen/<solution>/rounds.jsonl: raw model answers, usage, API errors.
sessions/{qwen,manual}/<solution>/trace.jsonl: tool arguments and bounded results.
sessions/{qwen,manual}/<solution>/rag-provenance.jsonl: original and adapted input IDs.
checks.jsonl: each judge result; corpus/<task>/<hash>.in: exact input.
A provisional candidate is not a verified countertest. No secrets are recorded by the runner.
