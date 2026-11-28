# Additional mathematical tools — verification

Baseline: c178fea (origin/main at branch creation). No API calls; no quota
changes; no target dataset, validator, sandbox or fingerprint changes.
New tools: math_operation, hashmap_attack, hash_preimage. Existing
anti_hash tools retained. Added 11 pure math/property tests and 4
Session/mock-model regression tests.

| Suite | Baseline | New branch |
|---|---|---|
| core tests | 190: 145 pass, 33 fail, 3 error, 9 skip | 194: 149 pass, 33 fail, 3 error, 9 skip |
| sandbox | 18: 15 fail, 3 error | same |
| coverage (sandbox opt-in) | 7: 4 pass, 2 fail, 1 skip | same |
| retrieval | 10 pass | 10 pass |
| anti_hash | 17 pass | 28 pass |

Failure/error test identities identical in every suite. Docker daemon
unavailable on Mac Control (missing socket); full actual sandbox
integration is not verified here. All 15 new tests pass, including
exhaustive small signed arithmetic, generalized CRT, factors, 64-bit
primality, fixed-bucket arithmetic, bounded preimage status, availability,
next mock API request and exact artifact recovery after resume.
Mock model responses do not establish improved real-Qwen performance.

Local raw logs: math-extension-audit.5q0djo (not committed). No
live benchmark or score increase claimed.
