"""Install the checked-in public RAG bundle, without network or embedding rebuild."""
import argparse
from contextlib import contextmanager
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import time

from . import rag

BUNDLE = Path(__file__).resolve().parent / "precomputed"
OUTPUTS = {"index/codehacks.sqlite": "source_database_sha256",
           "index/vectors.npz": "sha256", "model/model.onnx": "model_sha256",
           "model/tokenizer.json": "tokenizer_sha256", "extra-sources.json": None}
CHUNK = 1024 * 1024
MAX_FILE = 256 * 1024 * 1024


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def read_bundle(bundle):
    bundle = Path(bundle).resolve()
    m = json.loads((bundle/"manifest.json").read_text())
    spec = json.loads((bundle/"bundle.json").read_text())
    entries = spec.get("files", [])
    if spec.get("format") != 1 or len(entries) != len(OUTPUTS) or {e["path"] for e in entries} != set(OUTPUTS):
        raise ValueError("unexpected RAG bundle format")
    for e in entries:
        key = OUTPUTS[e["path"]]
        if key and e["sha256"] != m[key]:
            raise ValueError("bundle and vector manifest disagree: " + e["path"])
        if type(e["size"]) is not int or not 1 <= e["size"] <= MAX_FILE:
            raise ValueError("invalid bundle file size")
        if not isinstance(e["parts"], list) or not 1 <= len(e["parts"]) <= 16:
            raise ValueError("invalid bundle part count")
        for p in e["parts"]:
            f = (bundle/p["file"]).resolve()
            if bundle not in f.parents or not f.is_file() or f.stat().st_size != p["size"]:
                raise ValueError("missing or invalid bundle part: " + p["file"])
            if p["encoding"] not in ("raw","gzip") or digest(f) != p["sha256"]:
                raise ValueError("bundle part checksum/encoding mismatch: " + p["file"])
    return m, entries


def unpack(bundle, target, entries):
    for e in entries:
        out = target/e["path"]
        out.parent.mkdir(parents=True, exist_ok=True)
        size = 0
        h = hashlib.sha256()
        with out.open("xb") as dst:
            for part in e["parts"]:
                source = bundle/part["file"]
                opener = gzip.open if part["encoding"] == "gzip" else open
                with opener(source,"rb") as src:
                    for chunk in iter(lambda:src.read(CHUNK),b""):
                        size += len(chunk)
                        if size > e["size"]:
                            raise ValueError("bundle expanded beyond declared size")
                        h.update(chunk)
                        dst.write(chunk)
        if size != e["size"] or h.hexdigest() != e["sha256"]:
            raise ValueError("unpacked checksum mismatch: " + e["path"])


@contextmanager
def rag_root(root):
    # This installer is a single-process setup command, never run in a live agent.
    old = rag.ROOT, rag.DB, rag.VEC
    rag.ROOT, rag.DB, rag.VEC = root, root/"index"/"codehacks.sqlite", root/"index"/"vectors.npz"
    try:
        yield
    finally:
        rag.ROOT, rag.DB, rag.VEC = old


def verify(target, manifest, entries, *, probe=True):
    for e in entries:
        f=target/e["path"]
        if not f.is_file() or f.stat().st_size!=e["size"] or digest(f)!=e["sha256"]:
            raise ValueError("cache differs from bundle: "+e["path"])
    with rag_root(target), sqlite3.connect(rag.DB.as_uri()+"?mode=ro",uri=True) as db:
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("SQLite integrity check failed")
        rows=db.execute("SELECT t.id,t.title,t.tags,t.statement,t.input_spec FROM tasks t WHERE EXISTS(SELECT 1 FROM hacks h WHERE h.task_id=t.id) ORDER BY t.id").fetchall()
        h=hashlib.sha256()
        for row in rows:
            h.update((json.dumps(list(row),ensure_ascii=True,separators=(",",":"))+"\n").encode())
        count=db.execute("SELECT COUNT(*) FROM tasks JOIN hacks ON tasks.id=hacks.task_id").fetchone()[0]
        if h.hexdigest()!=manifest["task_rows_sha256"] or len(rows)!=manifest["tasks"] or count!=manifest["indexed_inputs"]:
            raise ValueError("indexed task content/count mismatch")
        ids,vectors,length,version=rag.load_vector_index(db)
        if (ids.tolist()!=[row[0] for row in rows] or vectors.shape!=(manifest["tasks"],manifest["dimension"])
                or str(vectors.dtype)!=manifest["dtype"] or length!=manifest["max_length"]
                or version!=manifest["embedding_version"]):
            raise ValueError("embedding metadata mismatch")
        if probe:
            rag.checked_embedder(length)
    return {"mode":"embedding","tasks":len(rows),"inputs":count,"vectors":len(ids),"max_length":length}


def install(root, *, bundle=BUNDLE, replace_existing=False):
    bundle=Path(bundle).resolve()
    root=Path(root).expanduser().resolve()
    if root==root.parent or root==bundle or root in bundle.parents or bundle in root.parents:
        raise ValueError("choose a separate cache directory")
    manifest,entries=read_bundle(bundle)
    root.parent.mkdir(parents=True,exist_ok=True)
    lock=root.with_name(root.name+".install-lock")
    # Refuse concurrent installer operations; do not break a stale lock automatically.
    lock.mkdir()
    try:
        if root.exists():
            if not root.is_dir():
                raise ValueError("cache path is not a directory")
            if any(root.iterdir()):
                try:
                    result=verify(root,manifest,entries)
                except ValueError:
                    if not replace_existing:
                        raise ValueError("Existing cache differs. Stop any active runs; use --replace-existing to preserve it as a backup, or choose a new AVITOHACK_RETRIEVAL_HOME.")
                else:
                    return dict(result,root=str(root),already_installed=True)
        with tempfile.TemporaryDirectory(prefix=root.name+".staging-",dir=root.parent) as tmp:
            stage=Path(tmp)/"cache"
            stage.mkdir()
            unpack(bundle,stage,entries)
            result=verify(stage,manifest,entries)
            backup=None
            if root.exists():
                if not any(root.iterdir()):
                    # Only remove a verified empty directory, after staged
                    # verification. rmdir also refuses a concurrent new file.
                    root.rmdir()
                else:
                    if not replace_existing:
                        raise FileExistsError(root)
                    # Retain entire old cache, including archives/custom files.
                    backup=Path(tempfile.mkdtemp(prefix=root.name+".backup-",dir=root.parent))
                    backup.rmdir()
                    root.rename(backup)
            try:
                stage.rename(root)
            except BaseException:
                if backup is not None and not root.exists():
                    backup.rename(root)
                raise
            return dict(result,root=str(root),backup=str(backup) if backup else None,already_installed=False)
    finally:
        lock.rmdir()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replace-existing",action="store_true")
    parser.add_argument("--verify-only",action="store_true")
    args=parser.parse_args()
    if args.verify_only:
        m,e=read_bundle(BUNDLE)
        result=verify(rag.ROOT,m,e)
    else:
        result=install(rag.ROOT,replace_existing=args.replace_existing)
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    main()
