# Benchmark report

Stop: complete | dataset: local
Verified: 4 / 5; provisional: 0; unsolved: 1
Qwen usage (this run, including reservations): 14377 input / 3977 output; 8 requests
All benchmark runs combined: 336579 / 400000 tokens; left: 63421

## Tool usage

| Origin / tool | Calls |
|---|---:|
| auto:neighbor_search | 1 |
| auto:rag_replay | 1 |
| auto:try_tests | 2 |
| model:try_test | 2 |

## Task 10

Stage: done; checks: 129; input/output tokens: 14377/3977

| Solution | Result | Verdict | First verified by | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---:|---:|
| 10-1 | verified | WA | auto:rag:rag_replay | export_recheck | 0 | 34 |
| 10-2 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 3 |
| 10-3 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 3 |
| 10-4 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 24 |
| 10-5 | unsolved | - | - | - | 3545 | 65 |

Tool calls: auto:neighbor_search=1, auto:rag_replay=1, auto:try_tests=2, model:try_test=2
Preparation: tasks/10/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Tool log (all sessions)

| Task | Solution | Session | Round | Origin | Tool | Status | Checked | Seconds |
|---|---|---|---:|---|---|---|---:|---:|
| 10 | 10-1 | manual | 0 | auto | try_tests | checked | 1 | 3.353 |
| 10 | 10-1 | manual | 0 | auto | try_tests | checked | 24 | 5.46 |
| 10 | 10-1 | manual | 0 | auto | rag_replay | verified | 14 | 3.26 |
| 10 | 10-5 | qwen | 1 | model | try_test | passed | - | 0.226 |
| 10 | 10-5 | qwen | 2 | model | try_test | passed | - | 0.235 |
| 10 | 10-5 | qwen | 2 | auto | neighbor_search | checked | 24 | 3.757 |

## Export results

{"submission.report.json": {"zip": "results/autonomous-task-10-v1/submission.zip", "count": 4, "failed_rechecks": []}}


## Raw logs

[timeline.md](timeline.md): readable chronological model responses, tool calls and controller decisions.
events.jsonl: task stages and scheduler decisions.
sessions/qwen/<solution>/requests.jsonl: complete model requests.
sessions/qwen/<solution>/rounds.jsonl: raw model answers, usage, API errors.
sessions/{qwen,manual}/<solution>/trace.jsonl: tool arguments and bounded results.
sessions/{qwen,manual}/<solution>/rag-provenance.jsonl: original and adapted input IDs.
checks.jsonl: each judge result; corpus/<task>/<hash>.in: exact input.
A provisional candidate is not a verified countertest. No secrets are recorded by the runner.
