"""Build an independent expanded RAG cache from public training datasets.

Dataset code and expected outputs are not imported or executed. The existing
tasks/hacks schema is retained; new test rows carry an explicit source label,
not a fabricated WA verdict. All data remains in the external cache.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import urllib.parse
import urllib.request

SOURCES = {
    "codecontests": ("deepmind/code_contests", "CC-BY-4.0", "train"),
    "hardtests": ("sigcp/hardtests_problems", "MIT (published dataset card)", "train"),
}
PAGE = 10
MAX_RESPONSE = 32 * 1024 * 1024
MAX_INPUT = 256 * 1024
MAX_TESTS_PER_PROBLEM = 64
MAX_ROWS = 10000


def request_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "AvitoHack-public-rag/1.0"})
    with urllib.request.urlopen(req, timeout=30) as response:
        raw = response.read(MAX_RESPONSE + 1)
    if len(raw) > MAX_RESPONSE:
        raise ValueError("dataset page exceeds bounded response size")
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def metadata(dataset):
    info, _ = request_json("https://huggingface.co/api/datasets/" + dataset)
    if info.get("gated") or info.get("private") or not info.get("sha"):
        raise ValueError("expected a public dataset with identifiable revision")
    return info["sha"]


def text(value, limit):
    return value[:limit] if isinstance(value, str) else ""


def usable_input(value):
    return (isinstance(value, str) and bool(value.strip()) and
            len(value.encode("utf-8")) <= MAX_INPUT and
            "[truncated]" not in value.lower() and "\x00" not in value)


def pick_cases(values, label):
    unique = list(dict.fromkeys(v for v in values if usable_input(v)))
    unique.sort(key=lambda v: (len(v), hashlib.sha256(v.encode()).digest()))
    if len(unique) > MAX_TESTS_PER_PROBLEM:
        # Keep small examples as well as a spread of lengths.
        indices = sorted(set(range(8)) | {
            round(i * (len(unique)-1) / (MAX_TESTS_PER_PROBLEM-9))
            for i in range(MAX_TESTS_PER_PROBLEM-8)})
        unique = [unique[i] for i in indices]
    return [{"kind": label, "stdin": v} for v in unique]


def normalize(source, record):
    row = record.get("row", {})
    truncated = set(record.get("truncated_cells", []))
    idx = record.get("row_idx")
    if type(idx) is not int or idx < 0:
        return None
    tests = []
    cf = None
    if source == "codecontests":
        if {"description", "name"} & truncated or row.get("input_file") not in ("", "stdin", None):
            return None
        title, statement = text(row.get("name"), 512), text(row.get("description"), 32000)
        tags = " ".join(str(x) for x in (row.get("cf_tags") or [])[:32])
        contest, index = row.get("cf_contest_id"), row.get("cf_index")
        if type(contest) is int and contest > 0 and isinstance(index,str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", index):
            cf = str(contest) + index.upper()
        url = "https://codeforces.com/contest/" + str(contest) + "/problem/" + index if cf else ""
        for field in ("generated_tests", "public_tests"):
            if field in truncated:
                continue
            group = row.get(field)
            if isinstance(group,dict) and isinstance(group.get("input"),list):
                tests.extend(pick_cases(group["input"],field))
        raw_id = str(idx)
    elif source == "hardtests":
        if {"question_content","public_test_cases"} & truncated:
            return None
        title, statement = text(row.get("question_title"),512), text(row.get("question_content"),32000)
        tags = " ".join(str(t) for item in (row.get("tags") or [])[:16] if isinstance(item,dict)
                        for t in (item.get("content") or [])[:16])
        url = text(row.get("url"),1000)
        raw_id = text(row.get("pid"),200) or str(idx)
        tests.extend(pick_cases([x.get("input") for x in (row.get("public_test_cases") or [])
                                 if isinstance(x,dict) and x.get("testtype")=="stdin"],"public_tests"))
        m = re.search(r"https?://(?:www\.)?codeforces\.com/(?:contest/(\d+)/problem/|problemset/problem/(\d+)/)([A-Za-z][A-Za-z0-9]*)/?$",url)
        if m:
            cf = (m.group(1) or m.group(2)) + m.group(3).upper()
    else:
        raise ValueError("unknown source")
    if not statement.strip() or not tests:
        return None
    # Provenance only: no oracle output or downloaded program enters the index.
    return dict(source=source,row_index=idx,raw_id=raw_id,cf=cf,title=title or raw_id,
                statement=statement,tags=tags[:1024],url=url,tests=tests)


def fetch_source(source, output, rows, offset=0):
    dataset, license_name, split = SOURCES[source]
    if not 1 <= rows <= MAX_ROWS or not 0 <= offset <= 100000:
        raise ValueError("invalid row bounds")
    output = Path(output)
    if output.exists():
        raise FileExistsError(output)
    rev = metadata(dataset)
    def page(pos):
        query=urllib.parse.urlencode(dict(dataset=dataset,config="default",split=split,
                                         offset=pos,length=min(PAGE,offset+rows-pos)))
        obj,sha=request_json("https://datasets-server.huggingface.co/rows?"+query)
        raw=obj.get("rows",[])
        if any(not isinstance(x,dict) or x.get("row_idx")!=pos+i for i,x in enumerate(raw)):
            raise ValueError("dataset page order mismatch")
        if len(raw)>min(PAGE,offset+rows-pos):
            raise ValueError("dataset page returned too many rows")
        return pos,sha,raw,obj.get("num_rows_total")
    # Explicit bounded concurrency for downloads, never for untrusted execution.
    stats=Counter()
    pages=[]
    output.parent.mkdir(parents=True,exist_ok=True)
    tmp=output.with_suffix(output.suffix+".part")
    if tmp.exists():
        raise FileExistsError(tmp)
    try:
        with tmp.open("w",encoding="utf-8") as f, ThreadPoolExecutor(max_workers=4) as pool:
            # Work in short windows: avoid queuing a full huge archive in RAM.
            positions=list(range(offset,offset+rows,PAGE))
            for start in range(0,len(positions),4):
                for pos,sha,raw,total in pool.map(page,positions[start:start+4]):
                    pages.append({"offset":pos,"sha256":sha,"rows":len(raw)})
                    for item in raw:
                        stats["rows_seen"]+=1
                        normalized=normalize(source,item)
                        if normalized:
                            f.write(json.dumps(normalized,ensure_ascii=False)+"\n")
                            stats["tasks"]+=1
                            stats["tests"]+=len(normalized["tests"])
                        else:
                            stats["skipped"]+=1
        if metadata(dataset)!=rev:
            raise RuntimeError("dataset revision changed during fetch; retry explicitly")
        if not stats["tasks"]:
            raise RuntimeError("no usable rows")
        tmp.replace(output)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    manifest={"dataset":dataset,"source":source,"license":license_name,"revision_observed":rev,
              "split":split,"offset":offset,"requested_rows":rows,"counts":dict(stats),
              "pages":pages,"archive_sha256":sha_file(output),
              "note":"Rows API revision observed before/after; not a pinned revision endpoint. Public/generated stdin only."}
    output.with_suffix(output.suffix+".manifest.json").write_text(json.dumps(manifest,indent=2)+"\n")
    return manifest


def sha_file(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):
            h.update(chunk)
    return h.hexdigest()


def import_archive(db, path):
    path=Path(path)
    meta=json.loads(path.with_suffix(path.suffix+".manifest.json").read_text())
    source=meta.get("source")
    if source not in SOURCES or meta.get("archive_sha256")!=sha_file(path):
        raise ValueError("unrecognized or changed extra archive")
    stats=Counter()
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if len(line)>16*1024*1024:
                raise ValueError("oversized normalized record")
            row=json.loads(line)
            if row.get("source")!=source or not isinstance(row.get("tests"),list):
                raise ValueError("invalid normalized record")
            canonical=row.get("cf")
            pid=canonical if isinstance(canonical,str) and db.execute("SELECT 1 FROM tasks WHERE id=?",(canonical,)).fetchone() else None
            if pid is None and row.get("url"):
                found=db.execute("SELECT id FROM tasks WHERE url=? LIMIT 1",(row["url"],)).fetchone()
                if found:
                    pid=found[0]
            if pid is None:
                # Namespace after legacy IDs, so existing complete vectors can be reused.
                pid="zz:"+source+":"+hashlib.sha256(str(row["raw_id"]).encode()).hexdigest()[:24]
                if db.execute("INSERT OR IGNORE INTO tasks VALUES (?,?,?,?,?,?,?)",
                              (pid,row["title"],row["statement"],"","",row["tags"],row["url"] or
                               "https://huggingface.co/datasets/"+SOURCES[source][0])).rowcount:
                    stats["new_tasks"]+=1
            prior={r[0] for r in db.execute("SELECT input FROM hacks WHERE task_id=?",(pid,))}
            for case in row["tests"]:
                value=case.get("stdin")
                kind=case.get("kind")
                if not usable_input(value) or kind not in ("generated_tests","public_tests"):
                    raise ValueError("invalid case in normalized archive")
                if value in prior:
                    stats["duplicates"]+=1
                    continue
                key=f"{source}\0{row['raw_id']}\0{kind}\0{value}"
                hid=-(int.from_bytes(hashlib.sha256(key.encode()).digest()[:8],"big")%(2**63-1)+1)
                existing=db.execute("SELECT task_id,input FROM hacks WHERE id=?",(hid,)).fetchone()
                if existing is not None:
                    if existing!=(pid,value):
                        raise ValueError("extra test ID collision")
                    stats["duplicates"]+=1
                    continue
                db.execute("INSERT INTO hacks VALUES (?,?,?,?,?,?,?)",
                           (hid,pid,source+":"+kind,value,None,None,
                            f"Public archive {SOURCES[source][0]} row {row['row_index']} ({kind}); candidate input only"))
                prior.add(value)
                stats["new_tests"]+=1
    return {"archive":str(path.resolve()),"metadata":meta,"import":dict(stats)}


def build(base, output, archives, lexical_only=False):
    base,output=Path(base).resolve(),Path(output).resolve()
    if output.exists() or base==output or base in output.parents:
        raise ValueError("output must be a new independent cache outside base")
    if not archives:
        raise ValueError("at least one archive required")
    output.parent.mkdir(parents=True,exist_ok=True)
    from . import rag
    import numpy as np
    # Use an atomic directory publication; existing cache remains unchanged.
    with tempfile.TemporaryDirectory(prefix=output.name+".",dir=output.parent) as temp:
        dest=Path(temp)/"cache"
        (dest/"index").mkdir(parents=True)
        old_db=base/"index"/"codehacks.sqlite"
        if not old_db.is_file():
            raise FileNotFoundError(old_db)
        new_db=dest/"index"/"codehacks.sqlite"
        with sqlite3.connect(old_db.as_uri()+"?mode=ro",uri=True) as src, sqlite3.connect(new_db) as dst:
            src.backup(dst)
        for name in ("codeflaws.sqlite",):
            if (base/"index"/name).is_file():
                shutil.copy2(base/"index"/name,dest/"index"/name)
        with sqlite3.connect(new_db) as db:
            before=db.execute("SELECT COUNT(DISTINCT tasks.id),COUNT(*) FROM tasks JOIN hacks ON tasks.id=hacks.task_id").fetchone()
            imports=[import_archive(db,p) for p in archives]
            after=db.execute("SELECT COUNT(DISTINCT tasks.id),COUNT(*) FROM tasks JOIN hacks ON tasks.id=hacks.task_id").fetchone()
            joined=db.execute("SELECT t.id,t.title,t.tags,t.statement,t.input_spec FROM tasks t WHERE EXISTS(SELECT 1 FROM hacks h WHERE h.task_id=t.id) ORDER BY t.id").fetchall()
        vectors=0
        length=None
        if not lexical_only:
            # Keep the original tokenization; never silently mix old and new vectors.
            if not (base/"index"/"vectors.npz").is_file() or not (base/"model").is_dir():
                raise RuntimeError("base vectors/model missing: explicitly choose --lexical-only")
            shutil.copytree(base/"model",dest/"model")
            with np.load(base/"index"/"vectors.npz",allow_pickle=False) as data:
                ids=data["ids"].tolist()
                prior=data["vectors"]
                length=rag.vector_length(data)
            with sqlite3.connect(old_db.as_uri()+"?mode=ro",uri=True) as db:
                original_ids=[x[0] for x in db.execute("SELECT t.id FROM tasks t WHERE EXISTS(SELECT 1 FROM hacks h WHERE h.task_id=t.id) ORDER BY t.id")]
            if (prior.shape!=(len(ids),384) or not np.isfinite(prior).all() or
                len(ids)!=before[0] or ids!=original_ids):
                raise ValueError("base vectors do not match the complete original index")
            # An old task without hacks can become searchable after import.
            # Reuse vectors by exact ID and place every row in the new SQL order.
            positions={pid:i for i,pid in enumerate(ids)}
            missing=[(i,r) for i,r in enumerate(joined) if r[0] not in positions]
            all_vectors=np.empty((len(joined),384),dtype=np.float32)
            for i,r in enumerate(joined):
                if r[0] in positions:
                    all_vectors[i]=prior[positions[r[0]]]
            previous_root=rag.ROOT
            rag.ROOT=dest
            try:
                model=rag.checked_embedder(length)
                for i in range(0,len(missing),32):
                    chunk=missing[i:i+32]
                    texts=[f"{title}. Topics: {tags}. {statement} Input: {inp}" for _,(_,title,tags,statement,inp) in chunk]
                    all_vectors[[j for j,_ in chunk]]=model.encode(texts,"passage: ")
                if not np.isfinite(all_vectors).all():
                    raise ValueError("bad expanded vectors")
                ids=[r[0] for r in joined]
                np.savez(dest/"index"/"vectors.npz",ids=np.asarray(ids),vectors=all_vectors,
                         max_length=np.asarray(length),embedding_version=np.asarray(rag.EMBED_VERSION))
                vectors=len(ids)
            finally:
                rag.ROOT=previous_root
        result={"base":str(base),"base_db_sha256":sha_file(old_db),
                "before":{"tasks":before[0],"inputs":before[1]},
                "after":{"tasks":after[0],"inputs":after[1]},
                "imports":imports,"vector_count":vectors,"embedding_max_tokens":length}
        (dest/"extra-sources.json").write_text(json.dumps(result,indent=2)+"\n")
        dest.rename(output)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest="command",required=True)
    fetch=commands.add_parser("fetch")
    fetch.add_argument("source",choices=SOURCES)
    fetch.add_argument("--out",required=True)
    fetch.add_argument("--rows",type=int,default=200)
    fetch.add_argument("--offset",type=int,default=0)
    merge=commands.add_parser("build")
    merge.add_argument("--base",required=True)
    merge.add_argument("--out",required=True)
    merge.add_argument("--archive",action="append",required=True)
    merge.add_argument("--lexical-only",action="store_true")
    args=parser.parse_args()
    result=fetch_source(args.source,args.out,args.rows,args.offset) if args.command=="fetch" else build(args.base,args.out,args.archive,args.lexical_only)
    if args.command=="fetch":
        print(json.dumps({k:v for k,v in result.items() if k!="pages"},indent=2))
    else:
        print(json.dumps({k:v for k,v in result.items() if k!="imports"},indent=2))


if __name__=="__main__":
    main()
