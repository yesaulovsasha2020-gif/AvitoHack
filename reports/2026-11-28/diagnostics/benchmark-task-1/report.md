# Benchmark report

Stop: complete | dataset: local
Verified: 3 / 5; provisional: 0; unsolved: 2
Qwen usage (this run, including reservations): 41255 input / 7710 output; 14 requests

## Tool usage

| Origin / tool | Calls |
|---|---:|
| auto:neighbor_search | 2 |
| auto:rag_replay | 1 |
| auto:try_tests | 2 |
| model:generate_and_test | 2 |
| model:install_generator | 1 |
| model:try_test | 8 |
| model:try_tests | 1 |

## Task 1

Stage: done; checks: 283; input/output tokens: 41255/7710

| Solution | Result | Verdict | First verified by | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---:|---:|
| 1-1 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 5 |
| 1-2 | unsolved | - | - | - | 2961 | 125 |
| 1-3 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 7 |
| 1-4 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 21 |
| 1-5 | unsolved | - | - | - | 1549 | 125 |

Tool calls: auto:neighbor_search=2, auto:rag_replay=1, auto:try_tests=2, model:generate_and_test=2, model:install_generator=1, model:try_test=8, model:try_tests=1
Preparation: tasks/1/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Tool log (all sessions)

| Task | Solution | Session | Round | Origin | Tool | Status | Checked | Seconds |
|---|---|---|---:|---|---|---|---:|---:|
| 1 | 1-1 | manual | 0 | auto | try_tests | checked | 3 | 2.198 |
| 1 | 1-1 | manual | 0 | auto | try_tests | verified | 24 | 18.003 |
| 1 | 1-2 | manual | 0 | auto | rag_replay | checked | 21 | 9.519 |
| 1 | 1-2 | qwen | 2 | model | try_test | duplicate | - | 0.076 |
| 1 | 1-5 | qwen | 1 | model | try_test | passed | - | 0.409 |
| 1 | 1-5 | qwen | 2 | model | try_test | passed | - | 0.585 |
| 1 | 1-5 | qwen | 2 | auto | neighbor_search | checked | 24 | 8.338 |
| 1 | 1-2 | qwen | 3 | model | try_test | duplicate | - | 0.084 |
| 1 | 1-2 | qwen | 3 | auto | neighbor_search | checked | 24 | 8.963 |
| 1 | 1-5 | qwen | 3 | model | try_tests | checked | 10 | 4.002 |
| 1 | 1-2 | qwen | 4 | model | generate_and_test | checked | 6 | 2.256 |
| 1 | 1-5 | qwen | 4 | model | try_test | passed | - | 0.48 |
| 1 | 1-2 | qwen | 5 | model | try_test | passed | - | 0.444 |
| 1 | 1-5 | qwen | 5 | model | try_test | invalid | - | 0.243 |
| 1 | 1-2 | qwen | 6 | model | try_test | invalid | - | 0.277 |
| 1 | 1-5 | qwen | 6 | model | generate_and_test | checked | 7 | 1.865 |

## Export results

{"submission.report.json": {"zip": "results/benchmark-task-1/submission.zip", "count": 3, "failed_rechecks": []}}


## Raw logs

[timeline.md](timeline.md): readable chronological model responses, tool calls and controller decisions.
events.jsonl: task stages and scheduler decisions.
sessions/qwen/<solution>/requests.jsonl: complete model requests.
sessions/qwen/<solution>/rounds.jsonl: raw model answers, usage, API errors.
sessions/{qwen,manual}/<solution>/trace.jsonl: tool arguments and bounded results.
sessions/{qwen,manual}/<solution>/rag-provenance.jsonl: original and adapted input IDs.
checks.jsonl: each judge result; corpus/<task>/<hash>.in: exact input.
A provisional candidate is not a verified countertest. No secrets are recorded by the runner.
