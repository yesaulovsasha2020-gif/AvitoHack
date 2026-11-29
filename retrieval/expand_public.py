"""Reproducibly expand a public RAG cache, keeping compatible old vectors.

Offline import of revision-pinned HardTests Parquet shards. Never loads
solutions, private tests or oracle outputs into the retrieval database.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import time
import unicodedata
from urllib.parse import urlsplit

from . import rag
from .extra_sources import normalize, sha_file

DATASET = "sigcp/hardtests_problems"
REVISION = "06393e565b836f072fb5b9f18cad668e641337cd"
COLUMNS = ["pid","question_title","question_content","platform","public_test_cases","tags","url"]
ROWS = """SELECT t.id,t.title,t.tags,t.statement,t.input_spec FROM tasks t
          WHERE EXISTS(SELECT 1 FROM hacks h WHERE h.task_id=t.id) ORDER BY t.id"""


def url_key(url):
    if not url:
        return ""
    try:
        p = urlsplit(url)
        host = (p.hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""
    path = p.path.rstrip("/")
    m = re.fullmatch(r"/(?:contest/(\d+)/problem/|problemset/problem/(\d+)/)([A-Za-z][A-Za-z0-9]*)",path)
    if host=="codeforces.com" and m:
        return "cf:"+str(m.group(1) or m.group(2))+m.group(3).upper()
    return host+path if host and path else ""


def statement_key(s):
    # Conservative exact normalized content; not a fuzzy same-problem claim.
    return hashlib.sha256(" ".join(unicodedata.normalize("NFKC",s or "").casefold().split()).encode()).digest()


def task_rows(db):
    return db.execute(ROWS).fetchall()


def counts(db):
    return db.execute("SELECT COUNT(DISTINCT task_id),COUNT(*) FROM hacks WHERE task_id IN (SELECT id FROM tasks)").fetchone()


def build_index(base, output, source_dir, target=20000, shards=(0,6,7,4,5,1,2,3)):
    import pyarrow.parquet as pq
    base,output,source_dir=map(lambda p:Path(p).resolve(),(base,output,source_dir))
    if output.exists() or base==output or base in output.parents or output in base.parents:
        raise ValueError("use a new independent output directory")
    if target<1 or target>100000:
        raise ValueError("invalid target")
    source_files=json.loads((source_dir/"source-files.json").read_text())
    output.mkdir()
    (output/"index").mkdir()
    with sqlite3.connect((base/"index/codehacks.sqlite").as_uri()+"?mode=ro",uri=True) as src, sqlite3.connect(output/"index/codehacks.sqlite") as db:
        src.backup(db)
        before=counts(db)
        if target<before[0]:
            raise ValueError("target smaller than base")
        seen_urls=set()
        seen_text=set()
        for pid,s,url in db.execute("SELECT id,statement,url FROM tasks"):
            key=url_key(url)
            if key:seen_urls.add(key)
            if s:seen_text.add(statement_key(s))
            if re.fullmatch(r"\d+[A-Z][A-Z0-9]*",pid):seen_urls.add("cf:"+pid)
        seen_ids={r[0] for r in db.execute("SELECT id FROM tasks")}
        linked=before[0]
        imported=[]
        stats=Counter()
        for shard in shards:
            if linked>=target:break
            record=source_files[shard]
            expected=f"train-{shard:05d}-of-00012.parquet"
            path=source_dir/expected
            if Path(record["path"]).name!=expected or not path.is_file():
                continue
            digest=sha_file(path)
            if digest!=record["lfs"]["oid"] or path.stat().st_size!=record["size"]:
                raise ValueError("shard checksum mismatch "+expected)
            parquet=pq.ParquetFile(path)
            per=Counter()
            index=0
            for batch in parquet.iter_batches(batch_size=64,columns=COLUMNS):
                for row in batch.to_pylist():
                    idx=shard*3928+index
                    index+=1
                    per["seen"]+=1
                    normalized=normalize("hardtests",{"row_idx":idx,"row":row})
                    if not normalized:
                        per["no_usable_stdin"]+=1
                        continue
                    key=url_key(normalized["url"])
                    s_key=statement_key(normalized["statement"])
                    pid="zz:hardtests:"+hashlib.sha256(normalized["raw_id"].encode()).hexdigest()[:24]
                    if (key and key in seen_urls) or s_key in seen_text or pid in seen_ids:
                        per["duplicate"]+=1
                        continue
                    db.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?)",
                        (pid,normalized["title"],normalized["statement"],"","",normalized["tags"],
                         normalized["url"] or "https://huggingface.co/datasets/"+DATASET))
                    for case in normalized["tests"]:
                        value=case["stdin"]
                        hid=-(int.from_bytes(hashlib.sha256(("hardtests\0"+normalized["raw_id"]+"\0"+case["kind"]+"\0"+value).encode()).digest()[:8],"big")%(2**63-1)+1)
                        db.execute("INSERT INTO hacks VALUES (?,?,?,?,?,?,?)",
                            (hid,pid,"hardtests:public_tests",value,None,None,
                             f"Public archive {DATASET} row {idx} (public_tests); candidate input only"))
                    seen_ids.add(pid)
                    if key:seen_urls.add(key)
                    seen_text.add(s_key)
                    per["new_tasks"]+=1
                    per["new_inputs"]+=len(normalized["tests"])
                    per["platform:"+str(row.get("platform"))]+=1
                    linked+=1
                    if linked>=target:break
                if linked>=target:break
            db.commit()
            imported.append({"shard":shard,"filename":expected,"sha256":digest,"counts":dict(per)})
            stats.update(per)
            print("shard",shard,"linked",linked,dict(per),flush=True)
        after=counts(db)
        assert after[0]==linked
    shutil.copytree(base/"model",output/"model")
    provenance={"dataset":DATASET,"revision":REVISION,"license":"MIT (dataset card)","split":"train",
                "base_db_sha256":sha_file(base/"index/codehacks.sqlite"),
                "base_vectors_sha256":sha_file(base/"index/vectors.npz"),
                "before":{"tasks":before[0],"inputs":before[1]},
                "after":{"tasks":after[0],"inputs":after[1]},
                "requested_target":target,"shards":imported,"counts":dict(stats),
                "deduplication":"canonical URL, ID, exact NFKC/casefold/whitespace normalized statement; original base preserved",
                "note":"Only public stdin; not verified counterexamples. Near duplicates may remain."}
    (output/"extra-sources.json").write_text(json.dumps(provenance,indent=2)+"\n")
    return provenance


def embed_step(base, output, *, max_new=1024, batch_size=32):
    """Checkpoint in index/embedding-progress.npz after each completed chunk."""
    import numpy as np
    base,output=map(lambda p:Path(p).resolve(),(base,output))
    if not 1<=max_new<=20000 or not 1<=batch_size<=64:
        raise ValueError("invalid batch bounds")
    with sqlite3.connect(output/"index/codehacks.sqlite") as db:
        rows=task_rows(db)
    with sqlite3.connect(base/"index/codehacks.sqlite") as db:
        old_rows=task_rows(db)
    with np.load(base/"index/vectors.npz",allow_pickle=False) as data:
        prior=data["vectors"]; ids=data["ids"].tolist(); length=rag.vector_length(data)
    if ids!=[r[0] for r in old_rows] or prior.shape!=(len(ids),384) or not np.isfinite(prior).all():
        raise ValueError("base index mismatch")
    old_map={r[0]:r for r in old_rows}
    positions={pid:i for i,pid in enumerate(ids)}
    row_ids=[r[0] for r in rows]
    if any(old_map.get(r[0],r)!=r for r in rows):
        raise ValueError("old indexed text changed")
    if not set(ids).issubset(row_ids):
        raise ValueError("old indexed IDs missing")
    matrix=np.zeros((len(rows),384),np.float32)
    done=np.zeros(len(rows),dtype=bool)
    for i,r in enumerate(rows):
        if r[0] in positions:
            matrix[i]=prior[positions[r[0]]]; done[i]=True
    checkpoint=output/"index/embedding-progress.npz"
    identity=sha_file(output/"index/codehacks.sqlite")
    if checkpoint.exists():
        with np.load(checkpoint,allow_pickle=False) as d:
            if d["ids"].tolist()!=row_ids or str(d["db_sha"].item())!=identity or int(d["max_length"])!=length:
                raise ValueError("checkpoint index mismatch")
            matrix=d["vectors"];done=d["done"]
        if matrix.shape!=(len(rows),384) or done.shape!=(len(rows),) or not np.isfinite(matrix[done]).all():
            raise ValueError("bad checkpoint")
        for i,r in enumerate(rows):
            if r[0] in positions and (not done[i] or not np.array_equal(matrix[i],prior[positions[r[0]]])):
                raise ValueError("old vector altered")
    missing=np.flatnonzero(~done)[:max_new]
    start=time.monotonic()
    if len(missing):
        previous=rag.ROOT;rag.ROOT=output
        try:
            model=rag.checked_embedder(length)
            for i in range(0,len(missing),batch_size):
                idx=missing[i:i+batch_size]
                texts=[f"{rows[j][1]}. Topics: {rows[j][2]}. {rows[j][3]} Input: {rows[j][4]}" for j in idx]
                new=model.encode(texts,"passage: ")
                if new.shape!=(len(idx),384) or not np.isfinite(new).all():
                    raise ValueError("invalid vectors")
                matrix[idx]=new;done[idx]=True
        finally:
            rag.ROOT=previous
    temp=checkpoint.with_suffix(".tmp.npz")
    np.savez(temp,ids=np.asarray(row_ids),vectors=matrix,done=done,db_sha=np.asarray(identity),max_length=np.asarray(length))
    temp.replace(checkpoint)
    if done.all():
        final=output/"index/vectors.npz"
        temp=final.with_suffix(".tmp.npz")
        np.savez(temp,ids=np.asarray(row_ids),vectors=matrix,max_length=np.asarray(length),embedding_version=np.asarray(rag.EMBED_VERSION))
        temp.replace(final)
    result={"computed":int(len(missing)),"reused":len(ids),"complete":int(done.sum()),"target":len(rows),
            "seconds":round(time.monotonic()-start,2),"ready":bool(done.all())}
    print(json.dumps(result),flush=True)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="cmd",required=True)
    a=sub.add_parser("index");a.add_argument("--base",required=True);a.add_argument("--out",required=True);a.add_argument("--sources",required=True);a.add_argument("--target",type=int,default=20000)
    b=sub.add_parser("embed");b.add_argument("--base",required=True);b.add_argument("--out",required=True);b.add_argument("--max-new",type=int,default=1024);b.add_argument("--batch-size",type=int,default=32)
    args=parser.parse_args()
    if args.cmd=="index":build_index(args.base,args.out,args.sources,args.target)
    else:embed_step(args.base,args.out,max_new=args.max_new,batch_size=args.batch_size)


if __name__=="__main__":
    main()
