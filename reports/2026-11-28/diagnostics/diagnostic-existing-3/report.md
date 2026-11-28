# Benchmark report

Stop: complete | dataset: local
Verified: 3 / 5; provisional: 0; unsolved: 2
Qwen usage (this run, including reservations): 3505 input / 785 output; 2 requests
All benchmark runs combined: 93700 / 400000 tokens; left: 306300

## Tool usage

| Origin / tool | Calls |
|---|---:|
| auto:rag_replay | 1 |
| auto:stress_test | 3 |
| auto:try_tests | 2 |
| model:install_generator | 2 |

## Task 3

Stage: done; checks: 226; input/output tokens: 3505/785

| Solution | Result | Verdict | First verified by | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---:|---:|
| 3-1 | verified | WA | auto:random:stress_test | export_recheck | 0 | 28 |
| 3-2 | unsolved | - | - | - | 0 | 71 |
| 3-3 | verified | WA | auto:random:stress_test | export_recheck | 0 | 28 |
| 3-4 | unsolved | - | - | - | 0 | 71 |
| 3-5 | verified | WA | auto:random:stress_test | export_recheck | 0 | 28 |

Tool calls: auto:rag_replay=1, auto:stress_test=3, auto:try_tests=2, model:install_generator=2
Preparation: tasks/3/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Tool log (all sessions)

| Task | Solution | Session | Round | Origin | Tool | Status | Checked | Seconds |
|---|---|---|---:|---|---|---|---:|---:|
| 3 | 3-1 | manual | 0 | auto | try_tests | checked | 1 | 4.904 |
| 3 | 3-1 | manual | 0 | auto | try_tests | checked | 24 | 7.538 |
| 3 | 3-1 | manual | 0 | auto | rag_replay | unavailable | - | 0.605 |
| 3 | 3-1 | manual | 0 | auto | stress_test | verified | 16 | 9.381 |
| 3 | 3-2 | manual | 0 | auto | stress_test | checked | 16 | 6.888 |
| 3 | 3-2 | manual | 0 | auto | stress_test | checked | 16 | 6.779 |

## Export results

{"submission.report.json": {"zip": "results/diagnostic-existing-3/submission.zip", "count": 3, "failed_rechecks": []}}


## Raw logs

[timeline.md](timeline.md): readable chronological model responses, tool calls and controller decisions.
events.jsonl: task stages and scheduler decisions.
sessions/qwen/<solution>/requests.jsonl: complete model requests.
sessions/qwen/<solution>/rounds.jsonl: raw model answers, usage, API errors.
sessions/{qwen,manual}/<solution>/trace.jsonl: tool arguments and bounded results.
sessions/{qwen,manual}/<solution>/rag-provenance.jsonl: original and adapted input IDs.
checks.jsonl: each judge result; corpus/<task>/<hash>.in: exact input.
A provisional candidate is not a verified countertest. No secrets are recorded by the runner.
