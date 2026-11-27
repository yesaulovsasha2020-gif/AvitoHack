"""Codeflaws: offline source-code similarity and observed repair patterns.

Historical C pairs are read as data, never executed. A match is a hypothesis,
not evidence that the current solution contains the same bug.
"""
import argparse
from collections import Counter
import difflib
import json
import math
import re
import sqlite3
import tarfile
from pathlib import Path
from .rag import ROOT

DB = ROOT / "index" / "codeflaws.sqlite"
PAIR = re.compile(r"^(\d+)-([A-Za-z][A-Za-z0-9]*)-bug-(\d+)-(\d+)$")
TOKEN = re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|\b\d+(?:\.\d+)?\b|[A-Za-z_]\w*|==|!=|<=|>=|\+\+|--|&&|\|\||<<|>>|\+=|-=|\*=|/=|//|[^\s]')
KEYWORDS = set("if else for while do switch case break continue return int long short unsigned signed float double bool char void sizeof struct class vector sort max min abs gcd scanf printf cin cout range len sum append print input list set map dict True False def in and or not import from".split())
PATTERNS = {
    "comparison": r"<=|>=|==|!=|(?<!<)<(?!<)|(?<!>)>(?!>)",
    "arithmetic": r"\+|-|\*|/|%",
    "loop": r"\b(for|while|range)\b",
    "conditional": r"\b(if|else|switch)\b",
    "index": r"\[|\]",
    "logical": r"&&|\|\||\b(and|or|not)\b|!",
    "numeric_type": r"\b(int|long|float|double|unsigned|short)\b",
    "assignment": r"(?<![=!<>])=(?!=)|\+=|-=|\+\+|--",
    "function_call": r"\b[A-Za-z_]\w*\s*\(",
    "return": r"\breturn\b",
}
HINTS = {
    "comparison": r"compar|boundary|off.by.one|inequal|сравнен|границ|неравен",
    "arithmetic": r"arith|overflow|division|modulo|переполн|делен|арифмет",
    "loop": r"loop|iteration|cycle|цикл|итерац",
    "conditional": r"condition|branch|missing.check|услов|ветв|проверк",
    "index": r"index|array|out.of.bounds|индекс|массив",
    "logical": r"logical|boolean|logic|логичес|булев",
    "numeric_type": r"overflow|type|precision|переполн|тип|точност",
    "assignment": r"assignment|initializ|присва|инициал",
    "function_call": r"function|call|функц|вызов",
    "return": r"return|возврат",
}

def tokens(code):
    result = []
    for m in TOKEN.finditer(code[:100000]):
        t = m.group()
        if t.startswith(("/*", "//")): continue
        if t.startswith(('"', "'")): t = "STR"
        elif t[0].isdigit(): t = t if t in ("0", "1", "2") else "NUM"
        elif (t[0].isalpha() or t[0] == "_") and t not in KEYWORDS: t = "ID"
        result.append(t)
    return result

def features(code):
    ts = tokens(code)
    c = Counter("u:"+t for t in ts)
    for n in (2, 3):
        c.update(str(n)+":"+ " ".join(ts[i:i+n]) for i in range(len(ts)-n+1))
    return {k: 1+math.log(v) for k,v in c.items()}

def repair(before, after):
    a,b=before.splitlines(), after.splitlines()
    changes=[]
    for tag,i,j,k,l in difflib.SequenceMatcher(None,a,b,autojunk=False).get_opcodes():
        if tag != "equal":
            old="\n".join(a[i:j]).strip(); new="\n".join(b[k:l]).strip()
            if old != new:
                changes.append({"before":old[:450],"after":new[:450]})
    kinds=set()
    for change in changes:
        x,y=change["before"],change["after"]
        for name,pattern in PATTERNS.items():
            if Counter(re.findall(pattern,x)) != Counter(re.findall(pattern,y)): kinds.add(name)
    return sorted(kinds) or ["other"],changes[:5]

def build():
    if DB.exists(): return
    DB.parent.mkdir(parents=True,exist_ok=True)
    records={}
    # Read regular members only. No extraction to disk and no execution.
    with tarfile.open(ROOT/"data"/"codeflaws.tar.gz","r|gz") as archive:
        for member in archive:
            parts=member.name.split("/")
            if len(parts)!=3 or parts[0]!="codeflaws" or not member.isfile(): continue
            match=PAIR.fullmatch(parts[1])
            if not match: continue
            contest,index,bad,good=match.groups()
            name=parts[2]
            allowed={f"{contest}-{index}-{bad}.c":"bad",f"{contest}-{index}-{good}.c":"good"}
            field=allowed.get(name)
            if field is None and re.fullmatch(r"(?:input|output)-neg\d+",name): field=name
            if field is None or member.size>1000000: continue
            f=archive.extractfile(member)
            if f is None: continue
            records.setdefault(parts[1],{})[field]=f.read().decode("utf-8","replace")
    tmp=DB.with_suffix(".tmp")
    if tmp.exists(): tmp.unlink()
    db=sqlite3.connect(tmp)
    db.executescript("""
    CREATE TABLE bugs(id TEXT PRIMARY KEY, task_id TEXT, bad TEXT, good TEXT,
                      kinds TEXT, changes TEXT, tests TEXT);
    """)
    count=0; with_tests=0
    for pid,r in sorted(records.items()):
        if not r.get("bad") or not r.get("good"): continue
        task=PAIR.fullmatch(pid)
        kinds,changes=repair(r["bad"],r["good"])
        tests=[]
        for key in sorted(r):
            if key.startswith("input-neg") and r[key].strip():
                tests.append({"input":r[key],"expected":r.get(key.replace("input","output",1))})
        db.execute("INSERT INTO bugs VALUES(?,?,?,?,?,?,?)",(pid,task[1]+task[2],r["bad"],r["good"],json.dumps(kinds),json.dumps(changes),json.dumps(tests)))
        count+=1; with_tests+=bool(tests)
    db.commit(); db.close(); tmp.replace(DB)
    print("Codeflaws:",count,"pairs;",with_tests,"with negative inputs",flush=True)

class BugSearch:
    def __init__(self):
        if not DB.is_file(): raise FileNotFoundError("Run python -m retrieval.setup to index Codeflaws")
        with sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True) as db:
            self.rows=db.execute("SELECT id,task_id,bad,kinds FROM bugs ORDER BY id").fetchall()
        self.vectors=[features(row[2]) for row in self.rows]
        self.norms=[math.sqrt(sum(v*v for v in x.values())) or 1 for x in self.vectors]

    def search(self, code, hypothesis="", top_k=3, task_ids=()):
        if not 1<=top_k<=10: raise ValueError("top_k must be 1..10")
        if not code.strip() and not hypothesis.strip(): return []
        q=features(code); norm=math.sqrt(sum(v*v for v in q.values())) or 1
        kinds={name for name,pattern in HINTS.items() if re.search(pattern,hypothesis,re.I)}
        ids=set(task_ids)
        ranked=[]
        for row,v,n in zip(self.rows,self.vectors,self.norms):
            similarity=sum(w*v.get(t,0) for t,w in q.items())/(norm*n)
            labels=json.loads(row[3])
            overlap=len(kinds.intersection(labels))/max(1,len(kinds))
            if not q and not overlap and row[1] not in ids: continue
            score=similarity+0.12*overlap+0.18*(row[1] in ids)
            ranked.append((score,similarity,row[0],row[1],labels))
        ranked.sort(key=lambda x:(-x[0],x[2]))
        result=[]; seen_tasks=set()
        with sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True) as db:
            for score,sim,pid,task,labels in ranked:
                if task in seen_tasks: continue
                if q and sim<0.20 and task not in ids and not kinds.intersection(labels): continue
                changes,tests=db.execute("SELECT changes,tests FROM bugs WHERE id=?",(pid,)).fetchone()
                cases=[x for x in json.loads(tests) if len(x["input"])<=350]
                cases.sort(key=lambda x:len(x["input"]))
                for case in cases:
                    if case["expected"] is not None and len(case["expected"])>350: case["expected"]=None
                result.append({"source":"Codeflaws","id":pid,"task_id":task,
                    "url":"https://codeforces.com/problemset/problem/"+re.sub(r"^(\d+)(.*)$",r"\1/\2",task),
                    "code_similarity":round(sim,4),"repair_categories":labels,
                    "repair_examples":json.loads(changes)[:2],"countertests":cases[:1]})
                seen_tasks.add(task)
                if len(result)>=top_k: break
        return result

def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="cmd",required=True)
    sub.add_parser("build")
    s=sub.add_parser("search"); s.add_argument("--file",type=Path,required=True)
    s.add_argument("--hypothesis",default=""); s.add_argument("--top-k",type=int,default=3)
    a=p.parse_args()
    if a.cmd=="build": build()
    else:
        if not 1<=a.top_k<=10: p.error("top-k must be 1..10")
        print(json.dumps(BugSearch().search(a.file.read_text(),a.hypothesis,a.top_k),ensure_ascii=False,indent=2))
if __name__=="__main__": main()
