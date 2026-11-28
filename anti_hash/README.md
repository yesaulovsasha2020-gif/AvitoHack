# Anti-hash / math tools

Standalone dependency-free module for the local competitive programming agent.
All outputs are candidate fragments, NOT verified WA/TLE inputs.
Does not execute target source, call LLM, access network or use API tokens.

## Quick start

From repository root:

```bash
python -m unittest discover -s anti_hash -v
printf '%s\n' '{"base":911382323,"mod":1000000007,"length":10,"budget":150000,"seed":7}' | python -m anti_hash collision
python -m anti_hash inspect data/problems/3/3-4.cpp --statement data/problems/3/statement.md
printf '%s\n' '{"low":1,"high":100}' | python -m anti_hash aggregates
```

## Agent interface

```python
from anti_hash import TOOLS, detect, tool_call

hints = detect(problem["code"], problem.get("statement", ""))
result = tool_call("find_hash_collision", {
    "base": 31, "mod": 1000000007,
    "alphabet": "abcdefghijklmnopqrstuvwxyz",
    "length": 10, "budget": 150000,
    "different_first": True, "suffix": "abc"
})
```

- Expose TOOLS in the session registry only after coordinating with the core owner.
- Dispatch these tool names to tool_call; return JSON to the LLM. They do not consume judge tests by themselves. Session call budgets still apply.
- Include detect() hints only when relevant (heuristics, not semantic analysis).
- The LLM extracts the actual base/modulus/encoding from the target source, chooses valid alphabet and length, adapts the pair to the actual statement, then submits a candidate via the existing judge tools. Do NOT pass this pair directly to a checker without adapting it. For prefix hashes, a collision must occur at a prefix length the faulty algorithm actually compares.
- Only existing validation + supplied reference/semantic checker may establish WA/RE/TLE. No changes to agent/session.py or agent/loop.py in this branch.

### Parameters

Hash formula: h = (base*h + ord(c)) % mod, initial h = 0.
Same-length comparisons also preserve equality under a constant per-character encoding offset (e.g. c-'a'+1), assuming the same mathematical arithmetic.
Reversed powers, signed overflow, nonconstant encodings, randomized bases and multiple hashes require separate checks.

base: integer 0..2^64-1; mod: integer 2..2^64.
alphabet: 2..95 unique printable ASCII characters.
length: total length 1..4096 including suffix.
budget: 1..200000 attempts, further capped at 8 million sampled characters and a soft 4-second loop deadline.
seed: integer 0..2^64-1; reproducible sequence except when deadline interrupts.
different_first: boolean; suffix: fixed common suffix using the alphabet.
method: auto, birthday, thue_morse.

Returned status: found (distinct strings independently rechecked by polynomial_hash), not_found (no proof of nonexistence), invalid (bad tool args).
For 64-bit overflow use mod=18446744073709551616. Thue-Morse candidates are verified with the provided base; for even base a common tail can itself cause overflow collisions. Birthday search enumerates small spaces or samples larger spaces, not guaranteed to find a pair.

aggregate_examples(low, high): bounded examples of equal sum / XOR, distinct multisets, may contain duplicates. Adapt or reject if the task forbids duplicates.

## Sources and scope

Original Python implementation; no third-party code or Rust binary vendored.
- Codeforces, dacin21: https://codeforces.com/blog/entry/60442 — birthday collision, Thue-Morse, other rolling hash methods.
- https://cp-algorithms.com/string/string-hashing.html — polynomial hashes and collision probability.
- https://codeforces.com/blog/entry/129538 and https://github.com/Heltion/anti-hash — advanced fixed-base/multi-hash work, reference only; lattice methods not implemented.
- https://codeforces.com/blog/entry/62393 — hash-container performance caveats; advisory only.

Not implemented: automatic extraction of all hash parameters, LLL/composition for double hashes, implementation-specific hash-table generators, automatic end-to-end agent registration. Detector can miss hashes or flag innocent code. All tests are offline and no contestant code is executed by this module.
