# Public RAG expansion to 22,000 linked tasks

Base main: 1256fb0. Expanded cache: 22,000 distinct linked task IDs, 321,500
historical/additional stdin rows (+17,616 tasks, +30,757 inputs over the
previous 4,384-task version). The additional data is pinned HardTests train
public stdin only, not verified counterexamples. Exact URL/ID/normalized
statement duplicates are excluded during import; semantic near-duplicates
may remain. Existing 4,384 vectors are bit-identical. All vectors are
float32, dimension 384, max_length 192, using the existing quantized E5 model.

M1 Pro (10 CPU cores, 16 GiB RAM), CPU ONNX runtime. Observed sustained
batches of 2,048–3,072 new vectors took 53–80 seconds (roughly 38/s).
The current tree ZIP before this short report was 144,121,395 bytes;
publication requires the complete committed ZIP to remain <=150,000,000 bytes.

Validation: fresh offline bundle installation and verify-only both passed
with real ONNX inference, exact hashes, SQLite integrity and ID alignment.
15 retrieval unit tests passed. No Qwen/API calls, no judge changes, no
private tests or solution source imported from HardTests. Existing caches
remain unchanged.

## Retrieval smoke comparison (not a quality benchmark)

Top-3 search on the same four public statements, with both caches using
embedding mode and the existing ranker:

- Task 3: old top-3 649C, 66C, 94C; new top-3 Text Editor, Regional Planning,
  Rush hour (new HardTests records).
- Task 6: old Coincidence, 649A, 1141F2; new Arithmetic Sequence,
  Sequence, Resource Collection (new HardTests records).
- Task 8: unchanged 350E, 545E, 1566G.
- Task 9: new Fibonacci (ICPC2020 Shanghai R), 2033F, 226C; old top-3
  2033F, 226C, 633D.

Larger index changes the retrieved neighbors; higher similarity does not
prove more useful tests. Task 3 and 6 in particular need an equal-budget
judge-based comparison against the old cache before claiming score gain.
No such judge-based quality benchmark was performed here. The old bundle
can be recovered from base commit 1256fb0. Use a new run directory after
changing the retrieval snapshot.
