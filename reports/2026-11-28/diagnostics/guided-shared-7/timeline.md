# Benchmark timeline

Chronological model responses, tools and controller decisions.
Long values are shortened here. Full requests and responses are in the raw JSONL files.

## 2026-11-28 11:40:13 — Task 7 | controller | supervised_followup

```json
{
  "source": "results/guided-coached-7",
  "baseline": {
    "verified": 3,
    "candidate": 0,
    "unsolved": 2,
    "total": 5
  },
  "raw_generator": true,
  "shared_generator": true
}
```

## 2026-11-28 11:40:16 — 7-4 | model round 1

````json
{
  "response": "```python\nimport random\nimport json\n\ndef generate_input():\n    random.seed(17)\n    inputs = []\n    \n    for _ in range(24):\n        k = random.randint(2, 10)\n        scores = [0] * k\n        \n        # Generate matches\n        for i in range(k):\n            for j in range(i + 1, k):\n                r = random.choice([0, 1, 2])\n                scores[i] += r\n                scores[j] += 2 - r\n        \n        # Sort scores in descending order\n        scores.sort(reverse=True)\n        \n        input_str = f\"{k}\\n\" + \" \".join(map(str, scores))\n        inputs.append(input_str)\n    \n    return json.dumps(inputs)\n\nprint(generate_input())\n```",
  "usage": {
    "input": 852,
    "output": 164
  }
}
````

## 2026-11-28 11:40:21 — 7-4 | model | generate_and_test

```json
{
  "round": 1,
  "elapsed_s": 5.449,
  "args": {
    "code": "import random\nimport json\n\ndef generate_input():\n    random.seed(17)\n    inputs = []\n    \n    for _ in range(24):\n        k = random.randint(2, 10)\n        scores = [0] * k\n        \n        # Generate matches\n        for i in range(k):\n            for j in range(i + 1, k):\n                r = random.choice([0, 1, 2])\n                scores[i] += r\n                scores[j] += 2 - r\n        \n        # Sort scores in descending order\n        scores.sort(reverse=True)\n        \n        input_str = f\"{k}\\n\" + \" \".join(map(str, scores))\n        inputs.append(input_str)\n    \n    return json.dumps(inputs)\n\nprint(generate_input())",
    "templates": true,
    "stop_on_hit": false
  },
  "result": {
    "status": "checked",
    "checked": 22,
    "requested": 24,
    "counts": {
      "passed": 21,
      "duplicate": 1
    },
    "hit_count": 0,
    "candidate_count": 0,
    "all_verified_solutions": [],
    "hits": [],
    "samples": [
      {
        "status": "passed",
        "verdict": null,
        "input_id": "54889a1742d518a3165f2cebe6e466aad4e9936a5eb5709fc2f91ba839a43c5a",
        "input_preview": "10\n12 12 12 11 10 8 7 7 6 5",
        "actual": "0 2 0 0 0 2 2 2 2 2 \n0 0 1 1 1 1 2 2 2 2 \n2 1 0 1 1 1 1 1 2 2 \n2 1 1 0 1 1 1 1 1 2 \n2 1 1 1 0 1 1 1 1 1 \n0 1 1 1 1 0 1 1 1 1 \n0 0 1 1 1 1 0 1 1 1 \n0 0 1 1 1 1 1 0 1 1 \n0 0 0 1 1 1 1 1 0 1 \n0 0 0 0 1 1 1 1 1 0 \n",
        "expected": "valid tournament matrix required",
        "cpu_s": 0.0018659999999999998,
        "stderr": null,
        "reason": "matching output",
        "verified_solutions": {}
      },
      {
        "status": "passed",
        "verdict": null,
        "input_id": "aab471776e7a9de1dab37ef7e32d9ebb32661d2744f40bf951fa5d26b27dcf90",
        "input_preview": "4\n5 3 3 1",
        "actual": "0 2 1 2 \n0 0 1 2 \n1 1 0 1 \n0 0 1 0 \n",
        "expected": "valid tournament matrix required",
        "cpu_s": 0.0018,
        "stderr": null,
        "reason": "matching output",
        "verified_solutions": {}
      }
    ],
    "budget": {
      "calls_left": 23,
      "tests_left": 75,
      "active_seconds_left": 84.576,
      "rounds": 1,
      "target_solved": false
    }
  }
}
```

## 2026-11-28 11:40:21 — Task 7 | controller | coached_result

```json
{
  "solution": "7-4",
  "status": "checked",
  "result": {
    "status": "checked",
    "checked": 22,
    "requested": 24,
    "counts": {
      "passed": 21,
      "duplicate": 1
    },
    "hit_count": 0,
    "candidate_count": 0,
    "all_verified_solutions": [],
    "hits": [],
    "samples": [
      {
        "status": "passed",
        "verdict": null,
        "input_id": "54889a1742d518a3165f2cebe6e466aad4e9936a5eb5709fc2f91ba839a43c5a",
        "input_preview": "10\n12 12 12 11 10 8 7 7 6 5",
        "actual": "0 2 0 0 0 2 2 2 2 2 \n0 0 1 1 1 1 2 2 2 2 \n2 1 0 1 1 1 1 1 2 2 \n2 1 1 0 1 1 1 1 1 2 \n2 1 1 1 0 1 1 1 1 1 \n0 1 1 1 1 0 1 1 1 1 \n0 0 1 1 1 1 0 1 1 1 \n0 0 1 1 1 1 1 0 1 1 \n0 0 0 1 1 1 1 1 0 1 \n0 0 0 0 1 1 1 1 1 0 \n",
        "expected": "valid tournament matrix required",
        "cpu_s": 0.0018659999999999998,
        "stderr": null,
        "reason": "matching output",
        "verified_solutions": {}
      },
      {
        "status": "passed",
        "verdict": null,
        "input_id": "aab471776e7a9de1dab37ef7e32d9ebb32661d2744f40bf951fa5d26b27dcf90",
        "input_preview": "4\n5 3 3 1",
        "actual": "0 2 1 2 \n0 0 1 2 \n1 1 0 1 \n0 0 1 0 \n",
        "expected": "valid tournament matrix required",
        "cpu_s": 0.0018,
        "stderr": null,
        "reason": "matching output",
        "verified_solutions": {}
      }
    ],
    "budget": {
      "calls_left": 23,
      "tests_left": 75,
      "active_seconds_left": 84.576,
      "rounds": 1,
      "target_solved": false
    }
  }
}
```

