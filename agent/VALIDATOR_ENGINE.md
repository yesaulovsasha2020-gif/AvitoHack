# Declarative validator engine

Ported from ValidatorLab commit 26ea4e0. Enabled by default for new benchmark
plans only when an external task has no supplied or installed validator.
Existing trusted local and organizer-provided validators remain unchanged.

## Flow

1. The existing shared setup request asks for a JSON object in
   `validator_spec` alongside any requested comparison, checker or generator.
   It includes explicit static constraint evidence and bounded official-sample
   format inference. The vendored minimum-tree inference is optional/advisory.
2. The controller normalizes narrowly supported source constraints, validates
   the schema, and audits explicit source constraints. It compiles the schema
   into a standalone Python validator. No model Python is executed on the host.
3. The existing `install_judge` path runs the generated validator in Docker on
   official samples and a bounded malformed-layout control. It uses exactly
   the existing VALID/INVALID protocol and judge revision mechanism.
4. An unresolved or rejected specification falls back to the existing Python
   validator prompt within the original setup-round and quota budgets. No new
   model client, quota, reviewer, scheduler or paid request loop is added.
5. The accepted provisional specification is exported as a content-addressed
   JSON contract in the run's judges directory. Later setup and background
   generator prompts get the contract only if it matches the current shared
   validator source. Existing stress templates and generator smoke checks stay
   unchanged.

Generated validators remain provisional even after successful smoke checks.
The ordinary judge, trust and scoring semantics are unchanged. The static
audit does not prove complete constraint coverage. Unsupported formats fall
back rather than being silently weakened.

## Use

Run the existing benchmark command in a new run directory. To compare with
the old setup, add `--legacy-validator` to `agent.bench plan/run`. Plans
created before the feature was added retain their old behavior. No other CLI
changes are required.

## Regression tests

```bash
PYTHONPATH=tests:. python -m unittest test_constraint_validator test_validator_contract -v
AVITOHACK_TEST_CONSTRAINT_DOCKER=1 PYTHONPATH=tests:. python -m unittest test_constraint_validator -v
```

The declarative engine supports integer/word/decimal fields, explicit line
blocks, one level of repeated rows, arithmetic bounds, ordering, uniqueness,
distinctness, input byte limits, undirected connectivity and two-point
round-robin feasibility. It does not support arbitrary nested or conditional
grammars and all mathematical guarantees. Legacy Russian input-size units
Мб/Кб use the documented binary-byte convention from ValidatorLab.
