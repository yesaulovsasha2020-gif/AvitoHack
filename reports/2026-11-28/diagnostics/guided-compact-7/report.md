# Benchmark report

Stop: complete | dataset: local
Verified: 3 / 5; provisional: 0; unsolved: 2
Qwen usage (this run, including reservations): 10632 input / 3256 output; 6 requests
All benchmark runs combined: 77444 / 400000 tokens; left: 322556

## Tool usage

| Origin / tool | Calls |
|---|---:|
| auto:neighbor_search | 2 |
| auto:rag_replay | 1 |
| auto:try_tests | 2 |
| model:generate_and_test | 1 |
| model:install_generator | 1 |
| model:try_test | 2 |

## Task 7

Stage: done; checks: 45; input/output tokens: 10632/3256

| Solution | Result | Verdict | First verified by | Best strategy | Output tokens | Checks |
|---|---|---|---|---|---:|---:|
| 7-1 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 3 |
| 7-2 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 7 |
| 7-3 | verified | WA | auto:bootstrap:try_tests | auto:bootstrap:try_tests | 0 | 3 |
| 7-4 | unsolved | - | - | - | 150 | 16 |
| 7-5 | unsolved | - | - | - | 822 | 16 |

Tool calls: auto:neighbor_search=2, auto:rag_replay=1, auto:try_tests=2, model:generate_and_test=1, model:install_generator=1, model:try_test=2
Preparation: tasks/7/setup-requests.jsonl, setup-responses.jsonl, generator.py (when present)

## Tool log (all sessions)

| Task | Solution | Session | Round | Origin | Tool | Status | Checked | Seconds |
|---|---|---|---:|---|---|---|---:|---:|
| 7 | 7-1 | manual | 0 | auto | try_tests | checked | 2 | 3.762 |
| 7 | 7-1 | manual | 0 | auto | try_tests | verified | 11 | 2.248 |
| 7 | 7-4 | manual | 0 | auto | rag_replay | unavailable | - | 0.492 |
| 7 | 7-5 | qwen | 1 | model | try_test | duplicate | - | 0.076 |
| 7 | 7-4 | qwen | 2 | model | try_test | duplicate | - | 0.067 |
| 7 | 7-4 | qwen | 2 | auto | neighbor_search | checked | 3 | 0.57 |
| 7 | 7-5 | qwen | 2 | model | generate_and_test | generator_error | - | 0.142 |
| 7 | 7-5 | qwen | 2 | auto | neighbor_search | unavailable | - | 0.237 |

## Raw logs

[timeline.md](timeline.md): readable chronological model responses, tool calls and controller decisions.
events.jsonl: task stages and scheduler decisions.
sessions/qwen/<solution>/requests.jsonl: complete model requests.
sessions/qwen/<solution>/rounds.jsonl: raw model answers, usage, API errors.
sessions/{qwen,manual}/<solution>/trace.jsonl: tool arguments and bounded results.
sessions/{qwen,manual}/<solution>/rag-provenance.jsonl: original and adapted input IDs.
checks.jsonl: each judge result; corpus/<task>/<hash>.in: exact input.
A provisional candidate is not a verified countertest. No secrets are recorded by the runner.
