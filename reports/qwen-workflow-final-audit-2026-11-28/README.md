# Final workflow audit — 2026-11-28

**Status: BLOCKED. Do not merge to main or submit the synthetic ZIPs.**

Compared the original main at `5b6d6726ef48c19860af3b1a5cd26cea4da91923` and the published workflow code at `551cf804ae3f9ef22c00f54f7bcf2c6a5fbd847f` in separate clean worktrees on Mac Control. Both used the same Python environment and test commands. No actual provider request, competition submission, credential changes, permission changes or quota reset was made.

## Gates

- Docker unavailable: default daemon socket absent; access to the existing user Docker socket denied. No untrusted code was executed on the host as a workaround.
- Existing cumulative quota ledger not located in the accessible workspace/default location. Remaining provider quota could not be established. Paid A/B stopped before its first request. No new paid ledger was created. Limits of 20,000 total and 4,000 output were not consumed. No real provider requests/responses or real reverified contest ZIP exist.
- Main is unchanged. The unrelated local commit `0cf1c7d` is preserved, not silently overwritten or included in the audited code. Its compact projection drops error_type, line, input_format_hint, unprocessed_unique, reusable_generator and generator_id. Excluded pending compatibility repair; the remote branch does not contain that context-optimization commit.

## Test results

All required suites were run for each revision. Docker integration flags were enabled.

| Suite | Base | Workflow |
|---|---|---|
| tests | 151: 36 failures, 3 errors, 1 skip | 174: 39 failures, 3 errors, 1 skip |
| sandbox/tests | 17: 14 failures, 3 errors | same |
| coverage_engine | 7: 2 failures, 1 skip | same |
| retrieval | 10 OK | 10 OK |
| anti_hash | 17 OK | 17 OK |
| code_mode | 15: 1 failure | same |
| git diff --check | pass | pass |

The failure-name sets differ only by three added real Docker tests: graph adapter/replay, external validator reason, and unreached asserted boundary. Their failures occur without a working daemon; real behavior remains unverified. Full logs and the exact failure-name comparison are included. Separate non-Docker regressions had passed earlier; those results do not replace Docker.

## Contract checks

The sandbox, dataset/validator/checker implementation, quota and provider client files are unchanged. The external and local judge changes carry optional rejection detail, not a different trust decision. All 50 local solution fingerprints match exactly. A synthetic external matrix yields identical fingerprints and statuses for both versions: trusted valid WA -> verified; trusted invalid -> invalid; provisional WA -> candidate; provisional rejection -> candidate. The supplied reference retains the manifest memory limit. Existing tests for persistent quota caps, combined benchmark accounting, uncertain reservation, resume and reference limits passed. The mock fixture also settles an uncertain reservation without releasing its budget. Real provider ledger history was neither read nor changed.

## Controlled offline comparison (not a Qwen benchmark)

Two freshly constructed synthetic tasks (981, 982), each with one synthetic solution fixture, were checked using the same scripted model actions and mocked sandbox outputs in separate empty run directories. No archive corpus or ready production answers were imported. Settings: max_tests=12, max_calls=10, max_time=60, max_rounds=3, max_tokens=256 per task; RAG, coverage and diagnostics disabled for both mock arms. The separate temporary quota ledgers were test fixtures only; neither is included in the publication. Actual provider usage is zero. The mock model is deliberately identical in both arms, so this measures controller behavior, not search quality.

| Metric | Base | Workflow |
|---|---:|---:|
| Mock verified solution/input pairs | 2 | 2 |
| New mock solved solutions | 2 | 2 |
| Valid unique inputs | 8 | 8 |
| Invalid unique inputs | 2 | 2 |
| Duplicate requests (from exact emitted inputs) | 4 | 4 |
| Duplicate feedback count | 2 | 4 |
| Completion truncations | 0 | 0 |
| Mock input/output usage (fixture values) | 200/120 | 200/120 |
| Real provider input/output | 0/0 | 0/0 |
| Real uncertain reservations created | 0 | 0 |
| Separate mock uncertainty fixture | 1 | 1 |
| try_tests calls | 4 | 4 |
| Mock task-loop elapsed seconds (sum) | 0.024631 | 0.023865 |

Both synthetic export paths rechecked their selected inputs via the same mocked judge and wrote one entry per task. The nested files are explicitly named MOCK-ONLY.zip and are **not suitable for submission**. The slight elapsed-time difference is not meaningful. This experiment provides no evidence of improved real Qwen score or token efficiency.

## Artifacts

- [Mock evidence ZIP](mock-evidence.zip): exact mock requests/responses, per-tool traces, checks, corpus stdin files, mock export ZIPs, fingerprint/trust matrices, raw unit-test logs and SHA-256 manifest.
- [Baseline metrics](base-metrics.json) and [workflow metrics](final-metrics.json).
- [Suite comparison](test-summary.json).
- [Reproduction script](compare_mock.py): run from each respective clean repository root, `PYTHONPATH=. python /path/to/compare_mock.py /new/empty/run-dir COMMIT`. It patches execution and API; it cannot measure real provider performance.

The evidence intentionally omits quota files and credentials. Before publication the new files, the evidence archive and nested archives were checked for common credential patterns and available environment secret values; no matches were found. Pattern screening is not proof that arbitrary unknown secret formats are absent.

## Required before release

1. Obtain normal authorized Docker access and run all integrations in both clean worktrees.
2. Locate the existing real cumulative ledger and verify remaining quota; never create a fresh ledger to bypass the cap.
3. Only if gates pass, do the bounded actual Qwen comparison with the same tasks/settings and persistent reservations, preserving exact new real evidence. No retries on uncertain requests.
4. Address the excluded compact-context commit's compatibility if it is to be integrated.
5. Recheck a real export, screen release artifacts for secrets, then merge into the latest main without force, preserving others' commits. Until then, no main publication and no claims of a completed benchmark.
