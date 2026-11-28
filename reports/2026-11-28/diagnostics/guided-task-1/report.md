# Benchmark report

Stop: complete | dataset: local
Verified: 3 / 5; provisional: 0; unsolved: 2
Qwen usage (this run, including reservations): 7129 input / 4000 output; 4 requests
All benchmark runs combined: 60094 / 400000 tokens; left: 339906

## Tool usage

| Origin / tool | Calls |
|---|---:|
| auto:rag_replay | 1 |
| auto:try_tests | 2 |

## Task 1

Stage: done; checks: 116; input/output tokens: 7129/4000

| Solution | Result | Verdict | First verified by | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---:|---:|
| 1-1 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 4 |
| 1-2 | unsolved | - | - | - | 900 | 43 |
| 1-3 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 6 |
| 1-4 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 20 |
| 1-5 | unsolved | - | - | - | 900 | 43 |

Tool calls: auto:rag_replay=1, auto:try_tests=2
Preparation: tasks/1/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Tool log (all sessions)

| Task | Solution | Session | Round | Origin | Tool | Status | Checked | Seconds |
|---|---|---|---:|---|---|---|---:|---:|
| 1 | 1-1 | manual | 0 | auto | try_tests | checked | 3 | 2.112 |
| 1 | 1-1 | manual | 0 | auto | try_tests | verified | 24 | 12.857 |
| 1 | 1-2 | manual | 0 | auto | rag_replay | checked | 16 | 7.738 |

## Raw logs

[timeline.md](timeline.md): readable chronological model responses, tool calls and controller decisions.
events.jsonl: task stages and scheduler decisions.
sessions/qwen/<solution>/requests.jsonl: complete model requests.
sessions/qwen/<solution>/rounds.jsonl: raw model answers, usage, API errors.
sessions/{qwen,manual}/<solution>/trace.jsonl: tool arguments and bounded results.
sessions/{qwen,manual}/<solution>/rag-provenance.jsonl: original and adapted input IDs.
checks.jsonl: each judge result; corpus/<task>/<hash>.in: exact input.
A provisional candidate is not a verified countertest. No secrets are recorded by the runner.
