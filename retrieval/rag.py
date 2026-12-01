import argparse, collections, hashlib, importlib.metadata, json, os, platform, re, sqlite3, zipfile, math
from pathlib import Path
from contextlib import closing
import numpy as np
from html.parser import HTMLParser

ROOT = Path(os.environ.get("AVITOHACK_RETRIEVAL_HOME", str(Path(__file__).resolve().parent / ".cache"))).expanduser().resolve()
DB = ROOT / "index" / "codehacks.sqlite"
VEC = ROOT / "index" / "vectors.npz"
EMBED_MAX_LENGTH = 512
EMBED_VERSION = "e5-small:761b726dd34fb83930e26aab4e9ac3899aa1fa78:mean-l2"


def vector_length(data):
    # Old indexes used 192 tokens. Their query encoding must remain compatible
    # until an explicit rebuild; never silently mix old passages/new queries.
    value = int(data["max_length"]) if "max_length" in data else 192
    if not 32 <= value <= 512:
        raise ValueError("invalid vector tokenizer length")
    if "embedding_version" in data and str(data["embedding_version"]) != EMBED_VERSION:
        raise ValueError("incompatible embedding version")

    return value


_FILE_HASH_CACHE = {}


def _file_identity(path):
    path = Path(path)
    if not path.is_file():
        return {"path": str(path), "exists": False}
    stat = path.stat()
    key = (str(path.resolve()), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, getattr(stat, "st_ino", 0))
    sha = _FILE_HASH_CACHE.get(key)
    if sha is None:
        h = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                h.update(chunk)
        sha = h.hexdigest()
        _FILE_HASH_CACHE[key] = sha
    return {"path": str(path.resolve()), "exists": True,
            "size_bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns, "sha256": sha}


def _package_version(name):
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def load_vector_index(db):
    """Use exactly the same validation for preflight and retrieval."""
    with np.load(VEC,allow_pickle=False) as data:
        max_length=vector_length(data)
        ids=data["ids"]
        vectors=data["vectors"]
        version=str(data["embedding_version"].item()) if "embedding_version" in data else "legacy-unspecified"
    if (ids.ndim!=1 or not len(ids) or vectors.shape!=(len(ids),384)
            or not np.issubdtype(vectors.dtype,np.floating) or not np.isfinite(vectors).all()):
        raise ValueError("invalid vector index shape or values")
    expected=[row[0] for row in db.execute(
        "SELECT t.id FROM tasks t WHERE EXISTS "
        "(SELECT 1 FROM hacks h WHERE h.task_id=t.id) ORDER BY t.id")]
    if ids.tolist()!=expected[:len(ids)]:
        raise ValueError("vector IDs do not match ordered SQLite task index")
    return ids,vectors,max_length,version


def checked_embedder(max_length):
    model=Embedder(max_length=max_length)
    probe=model.encode(["retrieval preflight"],"query: ")
    if probe.shape!=(1,384) or not np.isfinite(probe).all():
        raise ValueError("invalid embedding probe")
    return model


def runtime_snapshot(*, verify_embedding=False):
    """Report RAG availability and the immutable environment/index resume key."""
    paths = {
        "database": DB,
        "vectors": VEC,
        "model": ROOT / "model" / "model.onnx",
        "tokenizer": ROOT / "model" / "tokenizer.json",
    }
    if (ROOT / "extra-sources.json").is_file():
        paths["extra_sources"] = ROOT / "extra-sources.json"
    files = {name: _file_identity(path) for name, path in paths.items()}
    packages = {"numpy": getattr(np, "__version__", None),
                "onnxruntime": _package_version("onnxruntime"),
                "tokenizers": _package_version("tokenizers")}
    database = {"ok": False, "tasks": 0, "countertests": 0}
    database_error = None
    if files["database"]["exists"]:
        try:
            with closing(sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)) as db:
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                if not {"tasks", "hacks"}.issubset(tables):
                    raise ValueError("missing tasks/hacks tables")
                # Verify the actual retrieval columns as well as table names.
                db.execute("SELECT id,title,tags,url,statement,input_spec FROM tasks LIMIT 0")
                db.execute("SELECT id,task_id,verdict,input,expected,actual,checker FROM hacks LIMIT 0")
                database["tasks"], database["countertests"] = db.execute(
                    "SELECT COUNT(DISTINCT tasks.id),COUNT(*) FROM tasks "
                    "JOIN hacks ON tasks.id=hacks.task_id").fetchone()
                database["ok"] = database["tasks"] > 0 and database["countertests"] > 0
                if not database["ok"]:
                    database_error = "no joined tasks/countertests"
        except Exception as exc:
            database_error = f"{type(exc).__name__}: {str(exc)[:180]}"

    lexical_available = bool(database["ok"])
    lexical_reason = None if lexical_available else (
        database_error or "Codehacks SQLite index is missing")
    vector = {"ok": False, "max_length": None, "embedding_version": None,
              "ids": 0, "shape": None, "dimension": None}
    vector_error = "vector index is missing"
    if files["vectors"]["exists"] and lexical_available:
        try:
            with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True)) as db:
                ids,vectors,max_length,version=load_vector_index(db)
            vector.update(ok=True,max_length=max_length,embedding_version=version,
                          ids=int(len(ids)),shape=list(vectors.shape),dimension=int(vectors.shape[1]))
        except Exception as exc:
            vector_error=f"{type(exc).__name__}: {str(exc)[:180]}"

    embedding_dependencies = {
        "onnxruntime": packages["onnxruntime"] is not None,
        "tokenizers": packages["tokenizers"] is not None,
        "model": files["model"]["exists"],
        "tokenizer": files["tokenizer"]["exists"],
        "vectors": vector["ok"],
    }
    embedding_prerequisites = lexical_available and all(embedding_dependencies.values())
    embedding_available = embedding_prerequisites
    embedding_error = None
    if not embedding_prerequisites:
        missing = [key for key, value in embedding_dependencies.items() if not value]
        embedding_error = vector_error if "vectors" in missing else (
            "missing embedding prerequisites: " + ", ".join(missing))
    elif verify_embedding:
        try:
            checked_embedder(vector["max_length"])
        except Exception as exc:
            embedding_available = False
            embedding_error = f"{type(exc).__name__}: {str(exc)[:180]}"

    configured_mode = "embedding" if embedding_prerequisites else (
        "lexical" if lexical_available else "unavailable")
    mode = "embedding" if embedding_available else (
        "lexical" if lexical_available else "unavailable")
    code_root = Path(__file__).resolve().parents[1]
    code_files = {
        "rag": _file_identity(Path(__file__)),
        "replay": _file_identity(code_root / "agent" / "rag_replay.py"),
        "retrieval_api": _file_identity(code_root / "retrieval" / "__init__.py"),
        "agent_tool": _file_identity(code_root / "retrieval" / "agent_tool.py"),
    }
    material = {
        "root": str(ROOT),
        "environment_home": os.environ.get("AVITOHACK_RETRIEVAL_HOME"),
        "files": files,
        "database": database,
        "vector": vector,
        "packages": packages,
        "runtime": {"python":platform.python_version(),"system":platform.system(),
                    "architecture":platform.machine(),"sqlite":sqlite3.sqlite_version},
        "embedding": {"version": EMBED_VERSION, "default_max_length": EMBED_MAX_LENGTH,
                      "dimension": 384, "configured_mode": configured_mode, "mode":mode},
        "code": {key: value.get("sha256") for key, value in code_files.items()},
    }
    resume_fingerprint = hashlib.sha256(
        json.dumps(material, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "root": str(ROOT),
        "environment_home": os.environ.get("AVITOHACK_RETRIEVAL_HOME"),
        "rag_available": lexical_available,
        "lexical_available": lexical_available,
        "lexical_reason": lexical_reason,
        "embedding_available": embedding_available,
        "embedding_prerequisites": embedding_prerequisites,
        "embedding_reason": embedding_error,
        "mode": mode,
        "configured_mode": configured_mode,
        "database": database,
        "vector_index": vector,
        "embedding": material["embedding"],
        "packages": packages,
        "runtime": material["runtime"],
        "files": files,
        "code": code_files,
        "resume_fingerprint": resume_fingerprint,
    }


class Plain(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
    def handle_data(self, data):
        self.parts.append(data)
def clean(s):
    p = Plain()
    p.feed(s or "")
    return " ".join(" ".join(p.parts).replace("$$$", "").split())

def build():
    DB.parent.mkdir(parents=True, exist_ok=True)
    if DB.exists():
        raise SystemExit("Index database already exists. Delete it manually if rebuilding is intended.")
    tmp = DB.with_suffix(".tmp")
    if tmp.exists():
        tmp.unlink()
    db = sqlite3.connect(tmp)
    db.executescript("""
    CREATE TABLE tasks(id TEXT PRIMARY KEY,title TEXT,statement TEXT,input_spec TEXT,output_spec TEXT,tags TEXT,url TEXT);
    CREATE TABLE hacks(id INTEGER PRIMARY KEY,task_id TEXT,verdict TEXT,input TEXT,expected TEXT,actual TEXT,checker TEXT);
    CREATE INDEX by_task ON hacks(task_id);
    """)
    z = zipfile.ZipFile(ROOT / "data" / "Codehacks.zip")
    prefix = "Codehacks-updated/"
    desc = json.load(z.open(prefix+"problemDescriptions.json"))
    for d in desc:
        pid = str(d.get("contestId")) + str(d.get("index"))
        db.execute("INSERT OR IGNORE INTO tasks VALUES (?,?,?,?,?,?,?)", (pid,clean(d.get("title")),clean(d.get("statement")),clean(d.get("inputSpecification")),clean(d.get("outputSpecification")),"",d.get("url")))
    hacks = json.load(z.open(prefix+"codehacks.json"))
    pattern = re.compile(r"^Solution verdict:\s*(.*?)\n\s*Checker:\n(.*?)\n\s*Input:\n(.*?)\n\s*Output:\n(.*?)(?:\n\s*Answer:\n(.*?))?\n\s*Time:", re.S)
    count = collections.Counter()
    tags = {}
    for h in hacks:
        if h.get("verdict") != "HACK_SUCCESSFUL":
            continue
        p = h["problem"]
        pid = str(p["contestId"])+p["index"]
        tags[pid] = (p.get("name","")," ".join(p.get("tags",[])))
        protocol = h["judgeProtocol"]["protocol"].replace("\r\n","\n")
        m = pattern.search(protocol)
        if not m:
            count["unparsed"] += 1
            continue
        verdict, checker, inp, actual, expected = (x.strip("\n") if x is not None else None for x in m.groups())
        if not inp.strip():
            count["empty"] += 1
            continue
        if "[truncated]" in inp.lower() or "...[truncated]" in inp.lower():
            count["truncated"] += 1
            continue
        db.execute("INSERT OR IGNORE INTO hacks VALUES (?,?,?,?,?,?,?)",(h["id"],pid,verdict.strip(),inp,expected,actual,checker))
        count["parsed"] += 1
    for pid,(name,t) in tags.items():
        db.execute("UPDATE tasks SET tags=? WHERE id=?",(t,pid))
    db.commit()
    print("Archive records",len(hacks),"parse counts",dict(count))
    print("Matched tasks and hacks",db.execute("SELECT COUNT(DISTINCT tasks.id),COUNT(*) FROM tasks JOIN hacks ON tasks.id=hacks.task_id").fetchone())
    db.close()
    tmp.replace(DB)

class Embedder:
    def __init__(self, max_length=EMBED_MAX_LENGTH):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self.tok = Tokenizer.from_file(str(ROOT/"model"/"tokenizer.json"))
        self.tok.enable_truncation(max_length=max_length)
        self.tok.enable_padding(pad_id=1,pad_token="<pad>")
        options = ort.SessionOptions()
        threads=int(os.environ.get("AVITOHACK_EMBED_THREADS","4"))
        options.intra_op_num_threads = max(1,min(16,threads))
        options.inter_op_num_threads = 1
        if threads<=2:
            options.add_session_config_entry("session.intra_op.allow_spinning","0")
            options.add_session_config_entry("session.inter_op.allow_spinning","0")
        self.session = ort.InferenceSession(str(ROOT/"model"/"model.onnx"),sess_options=options,providers=["CPUExecutionProvider"])
    def encode(self,texts,prefix):
        batch = self.tok.encode_batch([prefix+t for t in texts])
        ids = np.asarray([t.ids for t in batch],dtype=np.int64)
        mask = np.asarray([t.attention_mask for t in batch],dtype=np.int64)
        feeds = {"input_ids":ids,"attention_mask":mask,"token_type_ids":np.zeros_like(ids)}
        out = self.session.run(None,{i.name:feeds[i.name] for i in self.session.get_inputs()})[0]
        if out.ndim==3:
            out = (out * mask[:,:,None]).sum(1) / mask.sum(1)[:,None]
        out = out.astype(np.float32)
        return out / np.maximum(np.linalg.norm(out,axis=1,keepdims=True),1e-12)

def build_vectors(limit=None, rebuild=False):
    db = sqlite3.connect(DB)
    rows = db.execute("SELECT t.id,t.title,t.tags,t.statement,t.input_spec FROM tasks t WHERE EXISTS(SELECT 1 FROM hacks h WHERE h.task_id=t.id) ORDER BY t.id").fetchall()
    if limit:
        rows = rows[:limit]
    model = Embedder()
    ids = []
    vs = []
    if VEC.exists() and not rebuild:
        prior = np.load(VEC,allow_pickle=False)
        if vector_length(prior) != EMBED_MAX_LENGTH:
            raise RuntimeError("Legacy 192-token index: use python -m retrieval.rag embed --rebuild")
        ids = prior["ids"].tolist()
        vs = [prior["vectors"]]
        if len(ids) > len(rows) or ids != [r[0] for r in rows[:len(ids)]]:
            raise RuntimeError("Existing index does not match requested data")
    for start in range(len(ids),len(rows),32):
        chunk=rows[start:start+32]
        texts=[f"{title}. Topics: {tags}. {statement} Input: {inp}" for _,title,tags,statement,inp in chunk]
        vs.append(model.encode(texts,"passage: "))
        ids.extend(r[0] for r in chunk)
        if len(ids)%256==0 or len(ids)==len(rows):
            tmp = VEC.with_suffix(".tmp.npz")
            np.savez(tmp,ids=np.asarray(ids),vectors=np.concatenate(vs),
                     max_length=np.asarray(EMBED_MAX_LENGTH),embedding_version=np.asarray(EMBED_VERSION))
            tmp.replace(VEC)
            print("Embedded",len(ids),"/",len(rows),flush=True)

# Generic bilingual algorithm vocabulary; used to improve retrieval, not as ground truth.
CONCEPTS = [
 (r"\b(?:gcd|greatest common divisor)\b|наибольш\w* общ\w* делител|\bнод\b|евклид", "greatest common divisor gcd Euclidean algorithm", ["number theory", "math"], ["greatest common divisor", "gcd", "euclidean"]),
 (r"рюкзак|knapsack|\b(?:weight|mass)\b.*\b(?:value|cost)\b", "0/1 knapsack maximize total value with weight capacity dynamic programming", ["dp"], ["knapsack", "weight", "capacity", "backpack", "total value"]),
 (r"кратчайш\w* пут|shortest path|shortest paths", "shortest paths in graph vertices edges BFS distance", ["graphs", "shortest paths", "dfs and similar"], ["shortest path", "shortest paths", "distance", "edges"]),
 (r"фибоначчи|fibonacci", "Fibonacci numbers recurrence", ["math", "number theory"], ["fibonacci"]),
 (r"многоугольник|polygon", "point in polygon computational geometry", ["geometry"], ["polygon", "point"]),
 (r"палиндром|palindrome", "palindrome strings", ["strings"], ["palindrome"]),
 (r"дерев\w*|\btree\b", "tree graph vertices edges", ["trees", "dfs and similar"], ["tree", "vertices"]),
 (r"подстрок|substring", "substring string matching", ["strings"], ["substring"]),
 (r"динамическ\w* программирован|dynamic programming", "dynamic programming states recurrence", ["dp"], []),
]

def query_features(text):
    text=re.split(r"(?im)^#{1,4}\s*(?:пример|examples?)",text,maxsplit=1)[0]
    text=re.sub(r"(?im)^лимиты первого этапа:.*$", "",text).strip()
    concepts=[c for c in CONCEPTS if re.search(c[0],text,re.I|re.S)]
    hints="; ".join(c[1] for c in concepts)
    tags={t for c in concepts for t in c[2]}
    terms={t for c in concepts for t in c[3]}
    return text,hints,tags,terms

class CountertestSearch:
    def __init__(self):
        self.db = sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)
        self.db.row_factory = sqlite3.Row
        self.model = None
        self.mode = "lexical"
        self.max_length = None
        if VEC.is_file() and (ROOT/"model"/"model.onnx").is_file() and (ROOT/"model"/"tokenizer.json").is_file():
            try:
                self.ids,self.vectors,self.max_length,_=load_vector_index(self.db)
                self.model = checked_embedder(self.max_length)
                self.mode = "embedding"
            except Exception:
                # The optional embedding path may fail; preflight reports the
                # underlying reason and the benchmark pins the selected mode.
                self.model = None
                self.max_length = None
        if self.model is None:
            rows = self.db.execute("""SELECT id,title,tags,statement,input_spec FROM tasks t
                WHERE EXISTS(SELECT 1 FROM hacks h WHERE h.task_id=t.id) ORDER BY id""").fetchall()
            self.ids = np.asarray([r["id"] for r in rows])
            self.docs = []
            self.df = collections.Counter()
            for row in rows:
                # Boost titles/tags; bilingual concept hints bridge Russian to English.
                terms = collections.Counter(self._words(" ".join([row["statement"],row["input_spec"]])))
                terms.update(self._words((row["title"]+" "+row["tags"]+" ")*3))
                self.docs.append(terms)
                self.df.update(terms.keys())

    @staticmethod
    def _words(text):
        stop={"the","and","for","with","that","this","you","are","from","have",
              "given","number","input","output","print","each","can","will","one"}
        return [w for w in re.findall(r"[a-zа-яё]{3,}",text.lower()) if w not in stop]

    def _lexical_scores(self,text,hints):
        query=collections.Counter(self._words(text))
        query.update(self._words((hints+" ")*4))
        n=len(self.docs)
        scores=np.zeros(n,dtype=float)
        if not n:
            return scores
        for i,doc in enumerate(self.docs):
            for term,count in query.items():
                tf=doc.get(term,0)
                if tf:
                    scores[i] += (1+math.log(count)) * math.log(1+(n+0.5)/(self.df[term]+0.5)) * tf/(tf+1.5)
            scores[i]/=math.sqrt(max(1,len(doc)))
        best=float(scores.max()) if len(scores) else 0
        return scores/best if best>0 else scores
    def search(self,statement,top_k=5,tests_per_task=3,max_chars=700):
        if not 1<=top_k<=30 or not 1<=tests_per_task<=10:
            raise ValueError("Invalid search limits")
        text,hints,tags,terms=query_features(statement)
        if self.model is None:
            semantic=self._lexical_scores(text,hints)
            if hints:
                semantic=0.25*semantic+0.75*self._lexical_scores("",hints)
            if not len(semantic) or not np.any(semantic>0):
                return []
            scores=semantic.copy()
        else:
            q = self.model.encode([text],"query: ")[0]
            semantic=self.vectors@q
            scores=semantic.copy()
            if hints:
                h=self.model.encode([hints],"query: ")[0]
                scores=0.45*semantic+0.55*(self.vectors@h)
        if hints:
            metadata={r[0]:(r[1],r[2],r[3]) for r in self.db.execute("SELECT id,title,tags,statement FROM tasks")}
            for i,pid in enumerate(self.ids):
                title,tasktags,body=metadata[str(pid)]
                title=title.lower(); body=body.lower(); tasktags=tasktags.lower()
                tag_bonus=sum(t in tasktags for t in tags)/max(1,len(tags))
                term_bonus=sum(t in title or t in body for t in terms)/max(1,len(terms))
                scores[i]+=0.09*tag_bonus+0.15*term_bonus

        result=[]
        for i in np.argsort(-scores)[:top_k]:
            pid=str(self.ids[i])
            task=dict(self.db.execute("SELECT id,title,tags,url,statement,input_spec FROM tasks WHERE id=?",(pid,)).fetchone())
            task["similarity"]=round(float(semantic[i]),4)
            task["search_mode"]=self.mode
            task["embedding_max_tokens"]=self.max_length
            task["ranking_score"]=round(float(scores[i]),4)
            task["countertests"]=[]
            seen=set()
            # Small, diverse real tests; never silently truncate an input.
            rows=self.db.execute("SELECT id,verdict,input,expected,actual,checker FROM hacks WHERE task_id=? AND length(input)<=? ORDER BY length(input),id LIMIT 500",(pid,max_chars)).fetchall()
            groups=collections.defaultdict(list)
            for row in rows:
                if row["input"] not in seen:
                    seen.add(row["input"])
                    groups[row["verdict"]].append(row)
            while groups and len(task["countertests"])<tests_per_task:
                for v in list(groups):
                    row=groups[v].pop(0)
                    d=dict(row)
                    d["checker"]=d["checker"][:240]
                    for key in ("expected","actual"):
                        if d[key] is not None and len(d[key])>max_chars:
                            d[key]=None
                    task["countertests"].append(d)
                    if not groups[v]: del groups[v]
                    if len(task["countertests"])>=tests_per_task: break
            result.append(task)
        return result

def main():
    p=argparse.ArgumentParser()
    sub=p.add_subparsers(dest="cmd",required=True)
    sub.add_parser("build")
    b=sub.add_parser("embed"); b.add_argument("--limit",type=int)
    b.add_argument("--rebuild",action="store_true",help="explicitly rebuild vectors with the current tokenizer settings")
    q=sub.add_parser("search"); q.add_argument("query",nargs="?"); q.add_argument("--file",type=Path); q.add_argument("--top-k",type=int,default=5); q.add_argument("--tests",type=int,default=3)
    a=p.parse_args()
    if a.cmd=="build": build()
    elif a.cmd=="embed": build_vectors(a.limit,rebuild=a.rebuild)
    else:
        text=a.file.read_text() if a.file else a.query
        if not text: p.error("provide a query or --file")
        print(json.dumps(CountertestSearch().search(text,a.top_k,a.tests),ensure_ascii=False,indent=2))
if __name__=="__main__":
    main()
