# Constraint-driven stress generation

The engine consumes the declarative validator specification produced during
external-task preparation. It generates complete candidate stdin strings
using trusted deterministic code and the existing stress templates.

It does **not** call an LLM, execute a validator, run a solution, install a
judge, or schedule tests. Schema checks concern the contract itself, not
candidate input validity. The caller must pass each candidate through the
ordinary independent validation and judging path.

## Interface

```python
from agent.constraint_validator import load_contract
from agent.generator import generate_from_contract

contract = load_contract(run_root, task)
if contract is not None:
    cases, info = generate_from_contract(
        contract, seed=42, count=32, mode="structured", size=100
    )
```

The adapter returns a list of unique candidate strings and a report, or
`None` with a generator error. Use `agent.constraint_stress.generate` for
a list directly, or `generate_report` for construction failures, duplicate
counts, resource usage and candidate strings. No input is labeled verified.
An explicit size fixes the first directly identifiable scalar dimension;
it is not silently reduced. Without size, the engine chooses legal sampling
windows and may reduce its internal size window after construction failures.

For a saved contract from the judge directory, or a raw declarative spec:

```bash
python -m agent.constraint_stress path/to/contract.json \
  --seed 42 --count 32 --mode structured --out candidates.json
```

The JSON report includes `cases`, `generated`, `attempts`, `duplicates`,
`failures`, `bytes` and `validation: "not_run"`.

## Profiles

| Mode | Construction |
|---|---|
| random | Small random dimensions and bounded values |
| boundary | Minimum/maximum values, near bounds and small/power-of-two neighbors |
| structured | Equal, alternating, few distinct, outliers, sorted, sawtooth and geometric patterns |
| stress | Large dimensions and values subject to resource limits |
| exhaustive | Exact rank-based enumeration of fixed independent scalar integer domains only |

The generator reuses the existing array, numeric, word, long-decimal,
connected-graph and point helpers. It constructs dependent counts, unique
arrays/words, ordered arrays, bounded sums, pairwise integer distinctness,
connected undirected graphs and feasible two-point tournament scores.
Tournament scores are built from possible match outcomes; graph connectivity
is constructed rather than tested after generation.

An optional `family="polygon"` (CLI `--family polygon`) generates distinct
points in cyclic square-perimeter order for a single identifiable repeated
pair of equal-domain integer columns. This is a generation family, not a
validator guarantee; it does not infer a polygon requirement from a pair of
columns. The ordinary structured mode also offers generic correlated point
patterns.

## Resource limits and limitations

- 1..64 requested cases; seed 0..2^31-1.
- Up to 1,000,000 items, 4,000,000 bytes per input, 8,000,000 bytes per batch,
  additionally limited by the contract's explicit input byte limit.
- Deterministic bounded construction retries and duplicate suppression.
- Partial batches are allowed. The engine reports construction failures
  rather than dropping unsupported rules or claiming success.
- Unverified contracts and contracts with unsupported requirements are
  refused. A raw spec without a status can be supplied for development.
- The current declarative language has no arbitrary nested/conditional
  layouts. Some interacting rules, such as uniqueness plus an exact sum,
  are not constructively supported by this generator.
- Unbounded scalar domains use finite sampling windows. Generation does not
  imply exhaustive coverage or correct interpretation of the original
  statement. The polygon family can generate collinear boundary vertices;
  a downstream judge may use a stricter polygon policy.
- Contract data can itself be incomplete. The generation-only engine cannot
  repair missing semantics, and does not replace independent validation.

## Tests

```bash
PYTHONPATH=tests:. python -m unittest test_constraint_stress -v
```

Tests cover reproducibility, independent graph and tournament invariants,
dependent sizes, uniqueness, ordering, sums, long decimals, byte limits,
fixed-domain enumeration, optional geometry, impossible contracts and the
public adapter. Validation is performed only in the tests. The benchmark
scheduler is intentionally unchanged.

## Local GPU scheduling

See [LOCAL_GPU.md](LOCAL_GPU.md) for the time-based single-model mode with independent CPU generation and validation.
