# Benchmark report

Stop: api_error | dataset: local
Verified: 31 / 50; provisional: 0; unsolved: 19
Qwen usage (this run, including reservations): 33857 input / 3465 output; 8 requests
All benchmark runs combined: 123021 / 400000 tokens; left: 276979

## Tool usage

| Origin / tool | Calls |
|---|---:|
| auto:analyze_source | 1 |
| auto:diagnose | 3 |
| auto:rag_replay | 10 |
| auto:stress_test | 6 |
| auto:try_tests | 20 |
| model:install_generator | 3 |
| model:install_generator_attempt | 4 |
| model:stress_test | 1 |
| model:try_test | 1 |
| model:try_tests | 1 |

## Task 1

Stage: targeted; checks: 200; input/output tokens: 3979/772

| Solution | Result | Verdict | First historical hit | First confirmed after recheck | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---|---:|---:|
| 1-1 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 5 |
| 1-2 | verified | WA | auto:random:stress_test | auto:random:stress_test | auto:random:stress_test | 0 | 64 |
| 1-3 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 7 |
| 1-4 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 21 |
| 1-5 | unsolved | - | - | - | - | 106 | 103 |

Active method contributions after export recheck: auto:bootstrap:try_tests=3, auto:random:stress_test=1
Tool calls: auto:analyze_source=1, auto:diagnose=1, auto:rag_replay=1, auto:stress_test=2, auto:try_tests=2, model:install_generator=1, model:install_generator_attempt=1, model:try_test=1
Preparation: tasks/1/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Task 2

Stage: targeted; checks: 127; input/output tokens: 3642/610

| Solution | Result | Verdict | First historical hit | First confirmed after recheck | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---|---:|---:|
| 2-1 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 3 |
| 2-2 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 3 |
| 2-3 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 3 |
| 2-4 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 14 |
| 2-5 | unsolved | - | - | - | - | 266 | 104 |

Active method contributions after export recheck: auto:bootstrap:try_tests=4
Tool calls: auto:diagnose=1, auto:rag_replay=1, auto:stress_test=2, auto:try_tests=2, model:install_generator=1, model:install_generator_attempt=2, model:stress_test=1, model:try_tests=1
Preparation: tasks/2/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Task 3

Stage: targeted; checks: 221; input/output tokens: 26236/2083

| Solution | Result | Verdict | First historical hit | First confirmed after recheck | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---|---:|---:|
| 3-1 | verified | WA | auto:random:stress_test | auto:random:stress_test | auto:random:stress_test | 0 | 28 |
| 3-2 | unsolved | - | - | - | - | 1600 | 89 |
| 3-3 | verified | WA | auto:random:stress_test | auto:random:stress_test | auto:random:stress_test | 0 | 27 |
| 3-4 | verified | WA | auto:random:stress_test | auto:random:stress_test | auto:random:stress_test | 0 | 50 |
| 3-5 | verified | WA | auto:random:stress_test | auto:random:stress_test | auto:random:stress_test | 0 | 27 |

Active method contributions after export recheck: auto:random:stress_test=4
Tool calls: auto:diagnose=1, auto:rag_replay=1, auto:stress_test=2, auto:try_tests=2, model:install_generator=1, model:install_generator_attempt=1
Preparation: tasks/3/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Task 4

Stage: setup; checks: 103; input/output tokens: 0/0

| Solution | Result | Verdict | First historical hit | First confirmed after recheck | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---|---:|---:|
| 4-1 | unsolved | - | - | - | - | 0 | 35 |
| 4-2 | verified | RE | auto:bootstrap:try_tests | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 13 |
| 4-3 | verified | WA | auto:rag:rag_replay | auto:rag:rag_replay | auto:rag:rag_replay | 0 | 29 |
| 4-4 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 13 |
| 4-5 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 13 |

Active method contributions after export recheck: auto:bootstrap:try_tests=3, auto:rag:rag_replay=1
Tool calls: auto:rag_replay=1, auto:try_tests=2
Preparation: tasks/4/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Task 5

Stage: setup; checks: 125; input/output tokens: 0/0

| Solution | Result | Verdict | First historical hit | First confirmed after recheck | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---|---:|---:|
| 5-1 | verified | WA | auto:rag:rag_replay | auto:rag:rag_replay | auto:rag:rag_replay | 0 | 31 |
| 5-2 | verified | WA | auto:rag:rag_replay | auto:rag:rag_replay | auto:rag:rag_replay | 0 | 37 |
| 5-3 | unsolved | - | - | - | - | 0 | 43 |
| 5-4 | verified | RE | auto:bootstrap:try_tests | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 7 |
| 5-5 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 7 |

Active method contributions after export recheck: auto:bootstrap:try_tests=2, auto:rag:rag_replay=2
Tool calls: auto:rag_replay=1, auto:try_tests=2
Preparation: tasks/5/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Task 6

Stage: setup; checks: 116; input/output tokens: 0/0

| Solution | Result | Verdict | First historical hit | First confirmed after recheck | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---|---:|---:|
| 6-1 | unsolved | - | - | - | - | 0 | 25 |
| 6-2 | unsolved | - | - | - | - | 0 | 25 |
| 6-3 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 16 |
| 6-4 | unsolved | - | - | - | - | 0 | 25 |
| 6-5 | unsolved | - | - | - | - | 0 | 25 |

Active method contributions after export recheck: auto:bootstrap:try_tests=1
Tool calls: auto:rag_replay=1, auto:try_tests=2
Preparation: tasks/6/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Task 7

Stage: setup; checks: 42; input/output tokens: 0/0

| Solution | Result | Verdict | First historical hit | First confirmed after recheck | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---|---:|---:|
| 7-1 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 4 |
| 7-2 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 8 |
| 7-3 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 4 |
| 7-4 | unsolved | - | - | - | - | 0 | 13 |
| 7-5 | unsolved | - | - | - | - | 0 | 13 |

Active method contributions after export recheck: auto:bootstrap:try_tests=3
Tool calls: auto:rag_replay=1, auto:try_tests=2
Preparation: tasks/7/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Task 8

Stage: setup; checks: 130; input/output tokens: 0/0

| Solution | Result | Verdict | First historical hit | First confirmed after recheck | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---|---:|---:|
| 8-1 | unsolved | - | - | - | - | 0 | 26 |
| 8-2 | unsolved | - | - | - | - | 0 | 26 |
| 8-3 | unsolved | - | - | - | - | 0 | 26 |
| 8-4 | unsolved | - | - | - | - | 0 | 26 |
| 8-5 | unsolved | - | - | - | - | 0 | 26 |

Active method contributions after export recheck: none
Tool calls: auto:rag_replay=1, auto:try_tests=2
Preparation: tasks/8/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Task 9

Stage: setup; checks: 239; input/output tokens: 0/0

| Solution | Result | Verdict | First historical hit | First confirmed after recheck | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---|---:|---:|
| 9-1 | unsolved | - | - | - | - | 0 | 49 |
| 9-2 | verified | RE | auto:rag:rag_replay | auto:rag:rag_replay | auto:rag:rag_replay | 0 | 47 |
| 9-3 | unsolved | - | - | - | - | 0 | 49 |
| 9-4 | verified | RE | auto:rag:rag_replay | auto:rag:rag_replay | auto:rag:rag_replay | 0 | 47 |
| 9-5 | verified | RE | auto:rag:rag_replay | auto:rag:rag_replay | auto:rag:rag_replay | 0 | 47 |

Active method contributions after export recheck: auto:rag:rag_replay=3
Tool calls: auto:rag_replay=1, auto:try_tests=2
Preparation: tasks/9/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Task 10

Stage: setup; checks: 103; input/output tokens: 0/0

| Solution | Result | Verdict | First historical hit | First confirmed after recheck | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---|---:|---:|
| 10-1 | verified | WA | auto:rag:rag_replay | auto:rag:rag_replay | auto:rag:rag_replay | 0 | 34 |
| 10-2 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 3 |
| 10-3 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 3 |
| 10-4 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 24 |
| 10-5 | unsolved | - | - | - | - | 0 | 39 |

Active method contributions after export recheck: auto:bootstrap:try_tests=3, auto:rag:rag_replay=1
Tool calls: auto:rag_replay=1, auto:try_tests=2
Preparation: tasks/10/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Tool log (all sessions)

| Task | Solution | Session | Round | Origin | Tool | Status | Checked | Seconds |
|---|---|---|---:|---|---|---|---:|---:|
| 1 | 1-1 | manual | 0 | auto | try_tests | checked | 3 | 1.206 |
| 1 | 1-1 | manual | 0 | auto | try_tests | verified | 24 | 5.696 |
| 1 | 1-2 | manual | 0 | auto | rag_replay | checked | 24 | 4.066 |
| 2 | 2-1 | manual | 0 | auto | try_tests | checked | 1 | 2.193 |
| 2 | 2-1 | manual | 0 | auto | try_tests | verified | 21 | 0.706 |
| 2 | 2-5 | manual | 0 | auto | rag_replay | checked | 24 | 0.637 |
| 3 | 3-1 | manual | 0 | auto | try_tests | checked | 1 | 2.701 |
| 3 | 3-1 | manual | 0 | auto | try_tests | checked | 24 | 1.308 |
| 3 | 3-1 | manual | 0 | auto | rag_replay | unavailable | - | 0.103 |
| 4 | 4-1 | manual | 0 | auto | try_tests | checked | 2 | 0.183 |
| 4 | 4-1 | manual | 0 | auto | try_tests | checked | 24 | 1.613 |
| 4 | 4-1 | manual | 0 | auto | rag_replay | checked | 9 | 0.398 |
| 5 | 5-1 | manual | 0 | auto | try_tests | checked | 3 | 0.268 |
| 5 | 5-1 | manual | 0 | auto | try_tests | checked | 24 | 1.62 |
| 5 | 5-1 | manual | 0 | auto | rag_replay | verified | 16 | 0.774 |
| 6 | 6-1 | manual | 0 | auto | try_tests | checked | 1 | 0.09 |
| 6 | 6-1 | manual | 0 | auto | try_tests | checked | 24 | 2.058 |
| 6 | 6-1 | manual | 0 | auto | rag_replay | unavailable | - | 0.056 |
| 7 | 7-1 | manual | 0 | auto | try_tests | checked | 2 | 1.96 |
| 7 | 7-1 | manual | 0 | auto | try_tests | verified | 11 | 0.348 |
| 7 | 7-4 | manual | 0 | auto | rag_replay | unavailable | - | 0.077 |
| 8 | 8-1 | manual | 0 | auto | try_tests | checked | 2 | 2.345 |
| 8 | 8-1 | manual | 0 | auto | try_tests | checked | 24 | 1.531 |
| 8 | 8-1 | manual | 0 | auto | rag_replay | unavailable | - | 0.094 |
| 9 | 9-1 | manual | 0 | auto | try_tests | checked | 1 | 0.975 |
| 9 | 9-1 | manual | 0 | auto | try_tests | checked | 24 | 23.129 |
| 9 | 9-1 | manual | 0 | auto | rag_replay | checked | 24 | 22.591 |
| 10 | 10-1 | manual | 0 | auto | try_tests | checked | 1 | 1.678 |
| 10 | 10-1 | manual | 0 | auto | try_tests | checked | 24 | 1.065 |
| 10 | 10-1 | manual | 0 | auto | rag_replay | verified | 14 | 0.459 |
| 1 | 1-2 | manual | 0 | auto | stress_test | verified | 31 | 5.479 |
| 1 | 1-5 | manual | 0 | auto | stress_test | checked | 31 | 2.807 |
| 1 | 1-5 | qwen | 0 | auto | analyze_source | ok | - | 0.084 |
| 1 | 1-5 | qwen | 0 | auto | diagnose | ok | - | 0.638 |
| 1 | 1-5 | qwen | 1 | model | try_test | passed | - | 0.328 |
| 2 | 2-5 | manual | 0 | auto | stress_test | checked | 32 | 6.857 |
| 2 | 2-5 | manual | 0 | auto | stress_test | checked | 32 | 4.589 |
| 2 | 2-5 | qwen | 0 | auto | diagnose | ok | - | 0.685 |
| 2 | 2-5 | qwen | 1 | model | stress_test | checked | 16 | 1.678 |
| 2 | 2-5 | qwen | 1 | model | try_tests | checked | 4 | 1.484 |
| 3 | 3-1 | manual | 0 | auto | stress_test | verified | 32 | 10.678 |
| 3 | 3-2 | manual | 0 | auto | stress_test | checked | 32 | 8.071 |
| 3 | 3-2 | qwen | 0 | auto | diagnose | ok | - | 1.386 |

## Export results

{"submission.report.json": {"zip": "/Users/dmitrijlapin/Documents/Codex/2026-11-28/new-chat-2/work/release-benchmark-v1/submission.zip", "count": 31, "failed_rechecks": []}}


## Raw logs

[timeline.md](timeline.md): readable chronological model responses, tool calls and controller decisions.
events.jsonl: task stages and scheduler decisions.
sessions/qwen/<solution>/requests.jsonl: complete model requests.
sessions/qwen/<solution>/rounds.jsonl: raw model answers, usage, API errors.
sessions/{qwen,manual}/<solution>/trace.jsonl: tool arguments and bounded results.
sessions/{qwen,manual}/<solution>/rag-provenance.jsonl: original and adapted input IDs.
checks.jsonl: each judge result; corpus/<task>/<hash>.in: exact input.
A provisional candidate is not a verified countertest. No secrets are recorded by the runner.
