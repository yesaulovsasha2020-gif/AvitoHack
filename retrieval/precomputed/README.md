# Complete precomputed RAG bundle

All public retrieval assets are checked in, not only the vector matrix.
No original archives, contest submissions, private datasets, API credentials
or quota files are included. The normalized public historical SQLite index
and exact model/tokenizer bytes are gzip-compressed in parts smaller than
the GitHub single-file limit. All checksums are in bundle.json and
manifest.json. The installed files are byte-identical to the validated source.

## Install from repository root

Use the same Python environment that runs the agent. Stop active benchmark
runs before changing the cache; a changed retrieval snapshot requires a new run.

```bash
python -m pip install -r requirements.txt
python -m retrieval.setup --precomputed --replace-existing
python -m retrieval.install_bundle --verify-only
```

By default the target is retrieval/.cache (or AVITOHACK_RETRIEVAL_HOME if set).
Without --replace-existing, a different existing cache is not overwritten.
With it, the old entire cache is moved to a sibling backup only after the
new staged cache passes all verification, including real ONNX inference.
A matching cache is reused. No network downloads or embedding computation
are required for bundle installation itself; pip may need network access
to install platform-specific dependencies. The regular setup command now
defaults to the bundle. To build an independent fresh source index instead,
use --build-from-source with a different AVITOHACK_RETRIEVAL_HOME.

Verified counts: 22,000 tasks, 321,500 linked historical/additional stdin
records, 22,000 float32 vectors of dimension 384. All 4,384 previous vectors are
bit-identical; 17,616 new vectors were calculated on M1 Pro. The published matrix uses
max_length=192; the query encoder automatically uses that same setting.
Additional ordinary/generated inputs are not verified counterexamples.

## Sources and attribution

* Max Hort and Leon Moonen, *Codehacks: A Dataset of Adversarial Tests For
  Competitive Programming Problems Obtained From Codeforces*,
  https://doi.org/10.6084/m9.figshare.24773754 — CC BY 4.0
  (https://creativecommons.org/licenses/by/4.0/). Converted to SQLite,
  with unsuccessful/unusable protocols excluded by the existing parser.
* DeepMind CodeContests, https://huggingface.co/datasets/deepmind/code_contests
  — CC BY 4.0; selected training generated/public stdin, no solutions or
  private tests imported. Exact ranges and source revision in manifest.json.
* HardTests Problems, https://huggingface.co/datasets/sigcp/hardtests_problems
  — MIT per dataset card; selected training public stdin. Exact ranges/shards
  and pinned source revision in manifest.json; see assets/extra-sources.json
  for import counts and deduplication details.
* multilingual-E5-small (intfloat), https://huggingface.co/intfloat/multilingual-e5-small,
  MIT; quantized ONNX conversion by Xenova at
  https://huggingface.co/Xenova/multilingual-e5-small/tree/761b726dd34fb83930e26aab4e9ac3899aa1fa78.
  See LICENSE-E5.txt (Microsoft unilm MIT notice). Model and tokenizer are
  unmodified copies of the pinned files; only storage compression changed.

See assets/extra-sources.json for additional data provenance. The source
license terms and attribution continue to apply to the derived index.
