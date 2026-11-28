# Precomputed expanded RAG vectors

This explicitly requested publication contains the ready-to-use numeric
vector matrix and ordered task IDs from the expanded public training index.
It contains 4,384 vectors of dimension 384 (legacy max_length=192), including
the original 4,177 embeddings and additional/relinked task embeddings.
Model: multilingual E5-small, pinned revision in manifest.json.

The SQLite database, normalized source archives, model/tokenizer files and
raw data are not included. A vector index by itself cannot retrieve tests.
Reconstruct the matching expanded database with retrieval/README.md and the
source ranges/hashes in manifest.json. The original source attribution and
dataset terms apply. Do not mix this matrix with a 512-token query encoder.

To install into a prepared matching cache without recomputing embeddings,
from repository root (with numpy and existing model/tokenizer available):

```bash
export AVITOHACK_RETRIEVAL_HOME=/path/to/expanded-cache
python - <<'PY'
from pathlib import Path
import hashlib,json,sqlite3,shutil
import numpy as np
from retrieval import rag
from retrieval.extra_sources import sha_file
bundle=Path("retrieval/precomputed")
m=json.loads((bundle/"manifest.json").read_text())
src=bundle/"vectors.npz"
assert sha_file(src)==m["sha256"], "vector checksum mismatch"
assert sha_file(rag.ROOT/"model"/"model.onnx")==m["model_sha256"], "model mismatch"
assert sha_file(rag.ROOT/"model"/"tokenizer.json")==m["tokenizer_sha256"], "tokenizer mismatch"
with sqlite3.connect(rag.DB.as_uri()+"?mode=ro",uri=True) as db:
    rows=db.execute("SELECT t.id,t.title,t.tags,t.statement,t.input_spec FROM tasks t WHERE EXISTS(SELECT 1 FROM hacks h WHERE h.task_id=t.id) ORDER BY t.id").fetchall()
h=hashlib.sha256()
for row in rows:
    h.update((json.dumps(list(row),ensure_ascii=True,separators=(",",":"))+"\n").encode())
assert h.hexdigest()==m["task_rows_sha256"], "different indexed tasks or text; rebuild matching cache first"
with np.load(src,allow_pickle=False) as data:
    assert data["ids"].tolist()==[r[0] for r in rows]
    assert data["vectors"].shape==(m["tasks"],m["dimension"])
    assert np.isfinite(data["vectors"]).all()
    assert rag.vector_length(data)==m["max_length"]
if rag.VEC.exists():
    assert sha_file(rag.VEC)==m["sha256"], "existing different index; use a new cache, do not overwrite"
else:
    tmp=rag.VEC.with_suffix(".install.npz")
    shutil.copyfile(src,tmp)
    tmp.replace(rag.VEC)
print("Ready:",rag.VEC)
PY
```

Use a new benchmark directory for any changed retrieval snapshot. No API
requests are needed to load these vectors. No database or cache files other
than the explicitly requested vector export are added to Git.
