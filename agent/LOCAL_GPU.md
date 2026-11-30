# Local GPU mode

A separate time-based scheduler for local Qwen 3.5 4B inference. The existing
API-budget benchmark and contest commands remain unchanged.

## Run

From the repository:

```bash
./run-night local-gpu --seconds 3600 --workers 3 1 2 6 7 8
```

By default the launcher uses numbered task folders in `data/problems`, with
their independently supplied reference solutions. Select another task folder
using `--task-folder /absolute/path`, or a prepared external manifest using
`--manifest /absolute/path/manifest.json`. Omitting the task IDs selects all
tasks. Each run needs a fresh result directory.

The default backend is the existing local Ollama model
`avitohack-qwen35:4b`. The client uses a local streaming API, an 8192-token
context, thinking enabled, and a per-request generation cap (default 4096).
These are context/time safety settings, not aggregate token quotas.
Use `--context`, `--max-tokens`, `--setup-tokens` and `--no-thinking`
to change those settings. Larger context sizes may require additional RAM
or VRAM. A local file lock prevents two invocations of this launcher from
sharing the model concurrently.

If the dedicated llama.cpp service is running and has enough free VRAM,
select it with `--backend llama`. Do not run competing model servers on
the same small GPU. The desktop's GPU allocation may cause partial CPU
offloading or prevent full-GPU inference from starting.

RAG is enabled by default. The launcher prefers the existing
`~/avitohack-rag-expanded` index if present, or accepts an explicit
`--rag-home`. It reports when retrieval is unavailable. Use `--no-rag`
to disable retrieval deliberately. Embedding inference uses CPU.

## Scheduling

- A single model stream prepares validators first, then visits remaining
  tasks and targets in fair rounds. No separate concurrent model factory
  exists. A specialized generator request competes with the normal targeted
  requests in the same stream.
- Independent CPU workers own one task per batch, rotating among tasks.
  Each worker has a separate isolated judge pool. Workers continue when
  the model moves to another task; they are joined only at finalization.
- Official samples can be checked immediately. New inputs are gated by the
  current supplied/generated validator; an invalid or unknown result does
  not execute the reference or candidate programs in this mode.
- The deterministic contract generator remains available for each prepared
  task. It explores random, structured, boundary, exhaustive and large
  stress profiles, adapting by valid input rate and time spent. Exhausted
  or repeatedly unproductive profiles can be suspended.
- Existing adaptive specialized-generator registries are reused. Model
  generator proposals are queued for CPU execution rather than evaluated
  synchronously on the model thread. The model may request small direct
  tests for immediate feedback (at most three in a single direct batch).
- RAG replay runs on CPU after a validator is available. The ordinary judge
  independently checks retrieved and adapted inputs.
- Total, per-task and per-solution token quotas are not enforced. Usage is
  recorded as statistics. The existing tool/batch/input resource bounds
  remain. The global wall deadline governs the run; up to 5% of its time
  (at most 180 seconds) is reserved for cleanup and reporting.
- Reproducible provisional results may end targeted search on a solution
  to free time for others. A generated validator is not trusted proof:
  strict verified and provisional candidate archives remain separate.

## Outputs

The result directory contains the local manifest (if created by the
launcher), local-plan.json, local-token-usage.jsonl, local-events.jsonl,
local-report.json, shared judge revisions, generator records, the normal
check journal, submission.zip and candidates.zip. ZIPs are updated as
results arrive. No best-effort archive of unvalidated inputs is produced.

This mode does not resume a previous local run. Model/server throughput
and total score still need a full independent benchmark.

## Tests

```bash
PYTHONPATH=tests:. .venv/bin/python -m unittest test_local_gpu -v
```

The integration test uses an injected model and actual Docker evaluation,
and checks that CPU work on one task overlaps preparation of the next task.


## Local controller reliability improvements

The main branch incorporates the critical and high-priority fixes tested
on avitohack-experiment:

- One dedicated retrieval thread owns the SQLite connection, embedder and
  retrieval cache. CPU workers may prefetch without blocking on inference.
- Sample-neighbor bootstrap runs once per judge revision, before broader
  search. RAG can replay up to four batches rather than only two.
- Contract exhaustive enumeration starts at rank zero and has an independent
  cursor and exhaustion flag. Duplicate initial ranks do not stop enumeration.
- Local generators no longer retire simply after a fixed count of valid
  no-hit cases. Bad yield/duplicates/errors can still stop a profile.
  Six active sources are permitted; finite legacy families have a larger cap.
- Specialized-generator JSON responses are unpacked correctly and can enter
  the CPU queue. Pending sources count against additional factory requests.
- The local 4B prompt retains complete task/source, constraint contract,
  compact CPU statistics and recent concrete evidence; advisory strategy
  layers and unrelated tools are removed. Legacy prompts are unchanged.
- Initial judge preparation has an 18% wall-time target (about 10m48s in an
  hour). Small repair slices no longer inherit the full global cleanup reserve.
  Missing provisional judge components can be repaired in later rounds.
- Changing a judge after exportable provisional results exist is refused in
  the local targeted path; automated revision/revalidation transactions are
  not implemented. Generated evidence is still provisional.
- Model errors rotate to another task; three consecutive errors stop GPU
  requests while CPU work can continue.

The mode does not change model server settings or assume full GPU offload.
Experimental priority-queue and elapsed-time scheduling remain on the experiment branch.
It does not introduce concurrent judging of the same task, unrestricted
generator registries, or a new checker trust model. The real one-hour score
and throughput still need measurement.
