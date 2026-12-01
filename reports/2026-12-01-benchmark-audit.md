# December 1 local benchmark reliability audit

## Observed runs

| Run | Solutions | Candidate archive | Unverified archive | Unique archived solutions | Strict score |
|---|---:|---:|---:|---:|---:|
| local-gpu-20261201-122827 | 25 | 2 | 9 | 9 | 0 |
| local-gpu-open10-20261201-134313 | 50 | 24 | 29 | 41 | 0 |

The open dataset has 32 reliable independently reviewed failures, plus two
unstable timing observations, according to its prior independent review.
The five-task run was independently replayed serially, twice per valid
archived input. All five sorting solutions have reproducible WA. One
additional input for sorting solution 1-3 twice reached the CPU timeout,
but is not an additional solution. Four radio outputs satisfy the stated
numeric tolerance and frequency assignment requirements; the other radio
candidate has repeated tower coordinates and is invalid. The nine unique
archived solutions therefore include five confirmed failures and four
false-positive solutions. The five-task replay is recorded in its
manual-review/results.json. Historical archives and scores are unchanged.

## Architecture and corrections

- Preparation: constrained JSON transport for the declarative validator,
  dedicated Python fallback, and independent comparison requests. Bounded
  preparation retries; incomplete components are no longer reported as OK.
- Trust: generated validators and output checkers are not independent
  proof. Explicit alternative-output or tolerance clauses reject generated
  token-only policy. A failed semantic reference check cannot prove WA.
- Reviewed fixtures: explicit opt-in adapter for the exact bundled
  statements, reference programs and limits. It uses existing independently
  maintained validators and semantic checkers, rather than asking the
  small model to reconstruct known rules. The default blind experiment
  remains unchanged; scores from the two modes are not directly comparable.
- Records: current results are indexed by solution/fingerprint; historical
  observations are retained but cannot suppress work in closed mode after
  they are superseded. Reports distinguish missing comparison metadata,
  raw disagreement, provisional verdicts and verified results.
- Retrieval: short-lived read-only SQLite connections now close explicitly;
  the dedicated retrieval thread remains the owner of its long-lived
  searcher. Test fixture databases close after their transactions.
- Generation: model syntax/interface failures and oversized inputs remain
  rejected by the existing isolated adapter. This is expected defensive
  behavior, not proof that future generated code will always be correct.

## Verification and limitations

The latest full test run executed 364 tests with 14 skips and no failures.
All ten reviewed bundled judges passed their official sample checks in the
isolated sandbox. No full post-change GPU benchmark was performed.
The audit focused on the two recorded runs and their pipeline components,
not a line-by-line formal verification of the entire repository. The five
unseen final tasks still lack complete independently reviewed judge
metadata; the model cannot guarantee correctness of generated code. The
existing large nonconvex polygon validation is conservative. Neither
historical scores nor provisional verdicts are promoted by the changes.
