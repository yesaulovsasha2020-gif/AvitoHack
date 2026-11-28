# Benchmark report

Stop: api_error | dataset: local
Verified: 27 / 50; provisional: 0; unsolved: 23
Qwen usage (this run, including reservations): 188496 input / 36029 output; 86 requests
All benchmark runs combined: 318225 / 400000 tokens; left: 81775

## Tool usage

| Origin / tool | Calls |
|---|---:|
| auto:get_coverage | 7 |
| auto:neighbor_search | 17 |
| auto:rag_replay | 9 |
| auto:search_examples | 7 |
| auto:try_tests | 18 |
| model:generate_and_test | 6 |
| model:install_generator | 4 |
| model:try_test | 40 |

## Task 1

Stage: done; checks: 210; input/output tokens: 22046/2877

| Solution | Result | Verdict | First verified by | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---:|---:|
| 1-1 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 5 |
| 1-2 | unsolved | - | - | - | 2126 | 89 |
| 1-3 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 7 |
| 1-4 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 21 |
| 1-5 | verified | WA | auto:targeted:neighbor_search | export_recheck | 286 | 88 |

Tool calls: auto:get_coverage=1, auto:neighbor_search=2, auto:rag_replay=1, auto:search_examples=1, auto:try_tests=2, model:try_test=6
Preparation: tasks/1/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Task 2

Stage: done; checks: 88; input/output tokens: 12147/2502

| Solution | Result | Verdict | First verified by | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---:|---:|
| 2-1 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 3 |
| 2-2 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 3 |
| 2-3 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 3 |
| 2-4 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 14 |
| 2-5 | unsolved | - | model:targeted:generate_and_test | - | 2270 | 65 |

Tool calls: auto:get_coverage=1, auto:neighbor_search=1, auto:rag_replay=1, auto:search_examples=1, auto:try_tests=2, model:generate_and_test=2, model:try_test=3
Preparation: tasks/2/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Task 3

Stage: done; checks: 335; input/output tokens: 23222/2807

| Solution | Result | Verdict | First verified by | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---:|---:|
| 3-1 | verified | RE | model:targeted:try_test | export_recheck | 113 | 27 |
| 3-2 | unsolved | - | - | - | 1950 | 77 |
| 3-3 | unsolved | - | - | - | 210 | 77 |
| 3-4 | unsolved | - | - | - | 0 | 77 |
| 3-5 | unsolved | - | - | - | 0 | 77 |

Tool calls: auto:neighbor_search=2, auto:rag_replay=1, auto:try_tests=2, model:install_generator=1, model:try_test=4
Preparation: tasks/3/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Task 4

Stage: done; checks: 106; input/output tokens: 4742/712

| Solution | Result | Verdict | First verified by | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---:|---:|
| 4-1 | verified | WA | model:targeted:try_test | export_recheck | 181 | 38 |
| 4-2 | verified | RE | auto:bootstrap:try_tests | export_recheck | 0 | 13 |
| 4-3 | verified | WA | auto:rag:rag_replay | export_recheck | 0 | 29 |
| 4-4 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 13 |
| 4-5 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 13 |

Tool calls: auto:rag_replay=1, auto:try_tests=2, model:install_generator=2, model:try_test=2
Preparation: tasks/4/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Task 5

Stage: done; checks: 151; input/output tokens: 19036/3792

| Solution | Result | Verdict | First verified by | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---:|---:|
| 5-1 | verified | WA | auto:rag:rag_replay | export_recheck | 0 | 30 |
| 5-2 | verified | WA | auto:rag:rag_replay | export_recheck | 0 | 35 |
| 5-3 | unsolved | - | - | - | 3058 | 72 |
| 5-4 | verified | RE | auto:bootstrap:try_tests | export_recheck | 0 | 7 |
| 5-5 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 7 |

Tool calls: auto:get_coverage=1, auto:neighbor_search=1, auto:rag_replay=1, auto:search_examples=1, auto:try_tests=2, model:generate_and_test=1, model:install_generator=1, model:try_test=3
Preparation: tasks/5/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Task 6

Stage: done; checks: 364; input/output tokens: 25455/5922

| Solution | Result | Verdict | First verified by | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---:|---:|
| 6-1 | unsolved | - | - | - | 2705 | 102 |
| 6-2 | verified | WA | auto:targeted:neighbor_search | export_recheck | 0 | 42 |
| 6-3 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 16 |
| 6-4 | unsolved | - | - | - | 2083 | 102 |
| 6-5 | unsolved | - | - | - | 613 | 102 |

Tool calls: auto:neighbor_search=3, auto:rag_replay=1, auto:try_tests=2, model:try_test=6
Preparation: tasks/6/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Task 7

Stage: done; checks: 84; input/output tokens: 25887/3261

| Solution | Result | Verdict | First verified by | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---:|---:|
| 7-1 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 4 |
| 7-2 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 8 |
| 7-3 | verified | WA | auto:bootstrap:try_tests | export_recheck | 0 | 4 |
| 7-4 | unsolved | - | - | - | 1616 | 34 |
| 7-5 | unsolved | - | - | - | 918 | 34 |

Tool calls: auto:get_coverage=2, auto:neighbor_search=2, auto:rag_replay=1, auto:search_examples=2, auto:try_tests=2, model:generate_and_test=2, model:try_test=6
Preparation: tasks/7/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Task 8

Stage: done; checks: 554; input/output tokens: 25814/5634

| Solution | Result | Verdict | First verified by | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---:|---:|
| 8-1 | verified | WA | auto:targeted:neighbor_search | export_recheck | 323 | 58 |
| 8-2 | unsolved | - | - | - | 193 | 124 |
| 8-3 | unsolved | - | - | - | 2006 | 124 |
| 8-4 | unsolved | - | - | - | 306 | 124 |
| 8-5 | unsolved | - | - | - | 1930 | 124 |

Tool calls: auto:neighbor_search=4, auto:rag_replay=1, auto:try_tests=2, model:try_test=7
Preparation: tasks/8/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Task 9

Stage: targeted; checks: 341; input/output tokens: 30147/8522

| Solution | Result | Verdict | First verified by | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---:|---:|
| 9-1 | unsolved | - | - | - | 5650 | 100 |
| 9-2 | verified | RE | auto:rag:rag_replay | export_recheck | 0 | 47 |
| 9-3 | unsolved | - | - | - | 2213 | 100 |
| 9-4 | verified | RE | auto:rag:rag_replay | export_recheck | 0 | 47 |
| 9-5 | verified | RE | auto:rag:rag_replay | export_recheck | 0 | 47 |

Tool calls: auto:get_coverage=2, auto:neighbor_search=2, auto:rag_replay=1, auto:search_examples=2, auto:try_tests=2, model:generate_and_test=1, model:try_test=3
Preparation: tasks/9/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Task 10

Stage: samples; checks: 0; input/output tokens: 0/0

| Solution | Result | Verdict | First verified by | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---:|---:|
| 10-1 | unsolved | - | - | - | 0 | 0 |
| 10-2 | unsolved | - | - | - | 0 | 0 |
| 10-3 | unsolved | - | - | - | 0 | 0 |
| 10-4 | unsolved | - | - | - | 0 | 0 |
| 10-5 | unsolved | - | - | - | 0 | 0 |

Tool calls: none
Preparation: tasks/10/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Tool log (all sessions)

| Task | Solution | Session | Round | Origin | Tool | Status | Checked | Seconds |
|---|---|---|---:|---|---|---|---:|---:|
| 1 | 1-1 | manual | 0 | auto | try_tests | checked | 3 | 2.169 |
| 1 | 1-1 | manual | 0 | auto | try_tests | verified | 24 | 12.917 |
| 1 | 1-2 | manual | 0 | auto | rag_replay | checked | 21 | 10.513 |
| 1 | 1-2 | qwen | 1 | model | try_test | passed | - | 0.443 |
| 1 | 1-2 | qwen | 2 | model | try_test | passed | - | 0.385 |
| 1 | 1-2 | qwen | 2 | auto | neighbor_search | checked | 24 | 10.222 |
| 1 | 1-5 | qwen | 1 | model | try_test | passed | - | 0.393 |
| 1 | 1-5 | qwen | 2 | model | try_test | passed | - | 0.71 |
| 1 | 1-5 | qwen | 2 | auto | neighbor_search | verified | 11 | 6.806 |
| 1 | 1-2 | qwen | 4 | model | try_test | passed | - | 0.218 |
| 1 | 1-2 | qwen | 4 | auto | search_examples | ok | - | 0.695 |
| 1 | 1-2 | qwen | 4 | auto | get_coverage | ok | - | 0.833 |
| 1 | 1-2 | qwen | 5 | model | try_test | passed | - | 0.201 |
| 2 | 2-1 | manual | 0 | auto | try_tests | checked | 1 | 3.52 |
| 2 | 2-1 | manual | 0 | auto | try_tests | verified | 21 | 3.627 |
| 2 | 2-5 | manual | 0 | auto | rag_replay | checked | 11 | 2.646 |
| 2 | 2-5 | qwen | 1 | model | try_test | passed | - | 2.186 |
| 2 | 2-5 | qwen | 2 | model | try_test | candidate | - | 4.312 |
| 2 | 2-5 | qwen | 2 | auto | neighbor_search | checked | 24 | 11.237 |
| 2 | 2-5 | qwen | 4 | model | generate_and_test | generator_error | - | 0.117 |
| 2 | 2-5 | qwen | 4 | auto | search_examples | ok | - | 0.142 |
| 2 | 2-5 | qwen | 4 | auto | get_coverage | ok | - | 0.731 |
| 2 | 2-5 | qwen | 5 | model | try_test | duplicate | - | 0.052 |
| 2 | 2-5 | qwen | 6 | model | generate_and_test | verified | 14 | 9.036 |
| 3 | 3-1 | manual | 0 | auto | try_tests | checked | 1 | 4.52 |
| 3 | 3-1 | manual | 0 | auto | try_tests | checked | 24 | 7.735 |
| 3 | 3-1 | manual | 0 | auto | rag_replay | unavailable | - | 0.189 |
| 3 | 3-1 | qwen | 1 | model | try_test | verified | - | 0.919 |
| 3 | 3-2 | qwen | 2 | model | try_test | passed | - | 0.343 |
| 3 | 3-2 | qwen | 2 | auto | neighbor_search | checked | 24 | 6.433 |
| 3 | 3-3 | qwen | 1 | model | try_test | invalid | - | 0.276 |
| 3 | 3-3 | qwen | 2 | model | try_test | passed | - | 0.451 |
| 3 | 3-3 | qwen | 2 | auto | neighbor_search | checked | 24 | 7.358 |
| 4 | 4-1 | manual | 0 | auto | try_tests | checked | 2 | 1.266 |
| 4 | 4-1 | manual | 0 | auto | try_tests | checked | 24 | 7.144 |
| 4 | 4-1 | manual | 0 | auto | rag_replay | checked | 9 | 2.17 |
| 4 | 4-1 | qwen | 1 | model | try_test | passed | - | 0.201 |
| 4 | 4-1 | qwen | 2 | model | try_test | verified | - | 0.217 |
| 5 | 5-1 | manual | 0 | auto | try_tests | checked | 3 | 1.22 |
| 5 | 5-1 | manual | 0 | auto | try_tests | checked | 24 | 7.374 |
| 5 | 5-1 | manual | 0 | auto | rag_replay | verified | 18 | 5.407 |
| 5 | 5-3 | qwen | 1 | model | try_test | passed | - | 0.201 |
| 5 | 5-3 | qwen | 2 | model | try_test | passed | - | 0.201 |
| 5 | 5-3 | qwen | 2 | auto | neighbor_search | checked | 24 | 3.907 |
| 5 | 5-3 | qwen | 4 | model | generate_and_test | invalid_tool_call | - | 0.117 |
| 5 | 5-3 | qwen | 4 | auto | search_examples | ok | - | 0.076 |
| 5 | 5-3 | qwen | 4 | auto | get_coverage | ok | - | 0.526 |
| 5 | 5-3 | qwen | 5 | model | try_test | passed | - | 0.209 |
| 6 | 6-1 | manual | 0 | auto | try_tests | checked | 1 | 0.427 |
| 6 | 6-1 | manual | 0 | auto | try_tests | checked | 24 | 9.474 |
| 6 | 6-1 | manual | 0 | auto | rag_replay | unavailable | - | 0.073 |
| 6 | 6-1 | qwen | 1 | model | try_test | passed | - | 0.41 |
| 6 | 6-1 | qwen | 2 | model | try_test | invalid | - | 0.301 |
| 6 | 6-1 | qwen | 2 | auto | neighbor_search | checked | 24 | 8.065 |
| 6 | 6-4 | qwen | 1 | model | try_test | passed | - | 0.309 |
| 6 | 6-4 | qwen | 2 | model | try_test | passed | - | 0.343 |
| 6 | 6-4 | qwen | 2 | auto | neighbor_search | checked | 24 | 7.389 |
| 6 | 6-5 | qwen | 1 | model | try_test | duplicate | - | 0.067 |
| 6 | 6-5 | qwen | 2 | model | try_test | passed | - | 0.309 |
| 6 | 6-5 | qwen | 2 | auto | neighbor_search | checked | 24 | 6.724 |
| 7 | 7-1 | manual | 0 | auto | try_tests | checked | 2 | 4.48 |
| 7 | 7-1 | manual | 0 | auto | try_tests | verified | 11 | 2.175 |
| 7 | 7-4 | manual | 0 | auto | rag_replay | unavailable | - | 0.142 |
| 7 | 7-4 | qwen | 1 | model | try_test | duplicate | - | 0.051 |
| 7 | 7-4 | qwen | 2 | model | try_test | invalid | - | 0.201 |
| 7 | 7-4 | qwen | 2 | auto | neighbor_search | checked | 3 | 0.619 |
| 7 | 7-5 | qwen | 1 | model | try_test | duplicate | - | 0.059 |
| 7 | 7-5 | qwen | 2 | model | try_test | invalid | - | 0.251 |
| 7 | 7-5 | qwen | 2 | auto | neighbor_search | unavailable | - | 0.075 |
| 7 | 7-5 | qwen | 3 | model | generate_and_test | checked | 2 | 0.511 |
| 7 | 7-5 | qwen | 3 | auto | search_examples | ok | - | 0.117 |
| 7 | 7-4 | qwen | 4 | model | generate_and_test | checked | 14 | 2.219 |
| 7 | 7-4 | qwen | 4 | auto | search_examples | ok | - | 0.174 |
| 7 | 7-4 | qwen | 4 | auto | get_coverage | ok | - | 0.801 |
| 7 | 7-5 | qwen | 4 | model | try_test | invalid | - | 0.226 |
| 7 | 7-5 | qwen | 4 | auto | get_coverage | ok | - | 0.959 |
| 7 | 7-4 | qwen | 5 | model | try_test | passed | - | 0.218 |
| 8 | 8-1 | manual | 0 | auto | try_tests | checked | 2 | 4.055 |
| 8 | 8-1 | manual | 0 | auto | try_tests | checked | 24 | 8.298 |
| 8 | 8-1 | manual | 0 | auto | rag_replay | unavailable | - | 0.136 |
| 8 | 8-1 | qwen | 1 | model | try_test | passed | - | 0.352 |
| 8 | 8-1 | qwen | 2 | model | try_test | passed | - | 0.41 |
| 8 | 8-1 | qwen | 2 | auto | neighbor_search | checked | 24 | 8.052 |
| 8 | 8-2 | qwen | 1 | model | try_test | duplicate | - | 0.093 |
| 8 | 8-2 | qwen | 2 | model | try_test | duplicate | - | 0.084 |
| 8 | 8-2 | qwen | 2 | auto | neighbor_search | checked | 24 | 8.059 |
| 8 | 8-3 | qwen | 2 | model | try_test | duplicate | - | 0.068 |
| 8 | 8-3 | qwen | 2 | auto | neighbor_search | checked | 24 | 7.008 |
| 8 | 8-4 | qwen | 1 | model | try_test | duplicate | - | 0.067 |
| 8 | 8-5 | qwen | 2 | model | try_test | duplicate | - | 0.067 |
| 8 | 8-5 | qwen | 2 | auto | neighbor_search | checked | 24 | 6.349 |
| 9 | 9-1 | manual | 0 | auto | try_tests | checked | 1 | 1.519 |
| 9 | 9-1 | manual | 0 | auto | try_tests | checked | 24 | 37.114 |
| 9 | 9-1 | manual | 0 | auto | rag_replay | checked | 24 | 38.612 |
| 9 | 9-3 | qwen | 1 | model | try_test | passed | - | 1.335 |
| 9 | 9-3 | qwen | 2 | model | try_test | passed | - | 1.958 |
| 9 | 9-3 | qwen | 2 | auto | neighbor_search | checked | 24 | 31.952 |
| 9 | 9-3 | qwen | 5 | model | try_test | passed | - | 1.386 |
| 9 | 9-3 | qwen | 5 | auto | search_examples | ok | - | 0.134 |
| 9 | 9-3 | qwen | 5 | auto | get_coverage | ok | - | 2.719 |
| 9 | 9-1 | qwen | 6 | model | generate_and_test | generator_error | - | 0.101 |
| 9 | 9-1 | qwen | 6 | auto | neighbor_search | checked | 24 | 31.802 |
| 9 | 9-1 | qwen | 6 | auto | search_examples | ok | - | 0.117 |
| 9 | 9-1 | qwen | 6 | auto | get_coverage | ok | - | 0.517 |

## Export results

{"submission.report.json": {"zip": "results/autonomous-final-v1/submission.zip", "count": 27, "failed_rechecks": ["2-5"]}}


## Raw logs

[timeline.md](timeline.md): readable chronological model responses, tool calls and controller decisions.
events.jsonl: task stages and scheduler decisions.
sessions/qwen/<solution>/requests.jsonl: complete model requests.
sessions/qwen/<solution>/rounds.jsonl: raw model answers, usage, API errors.
sessions/{qwen,manual}/<solution>/trace.jsonl: tool arguments and bounded results.
sessions/{qwen,manual}/<solution>/rag-provenance.jsonl: original and adapted input IDs.
checks.jsonl: each judge result; corpus/<task>/<hash>.in: exact input.
A provisional candidate is not a verified countertest. No secrets are recorded by the runner.
