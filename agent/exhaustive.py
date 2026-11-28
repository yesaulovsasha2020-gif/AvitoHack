"""Finite sample-shaped input families; no model code runs on the controller.

Only enumerate documented small domains, never claim coverage of the full
unknown task. Every proposed stdin needs the existing ordinary judge.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import product
import math
import re
import time

SMALL = ("0","1","2","-1","3")
MAX_FAMILIES = 32
MAX_FIELDS = 6
MAX_TOKENS = 64
MAX_SAMPLES = 8
INT = re.compile(r"[+-]?[0-9]{1,10}")
WORD = re.compile(r"[a-z]{1,8}")


@dataclass
class Family:
    name: str
    count: int
    case: object


def grid_family(name, lines, positions, domains):
    """Index the finite Cartesian product without materializing it."""
    count = math.prod(len(d) for d in domains)
    def case(rank):
        out=[r.copy() for r in lines]
        for (i,j),domain in reversed(list(zip(positions,domains))):
            rank,index=divmod(rank,len(domain))
            out[i][j]=domain[index]
        return "\n".join(" ".join(row) for row in out)+"\n"
    return Family(name,count,case)


def families(samples):
    result=[]
    seen=set()
    def add(family,key):
        if key not in seen and len(result)<MAX_FAMILIES:
            seen.add(key)
            result.append(family)
    for sample in samples[:MAX_SAMPLES]:
        if not isinstance(sample,str) or len(sample)>4096:
            continue
        lines=[r.split() for r in sample.splitlines()]
        if not lines or any(not r for r in lines) or sum(map(len,lines))>MAX_TOKENS:
            continue
        # A recognizable n m / m edge-pairs shape. This is a proposal, not
        # inference of graph constraints. Canonical edge order, no loops.
        if len(lines[0])==2 and all(INT.fullmatch(v) for v in lines[0]):
            n,m=map(int,lines[0])
            if (n>=1 and m==len(lines)-1 and m>0 and
                all(len(r)==2 and all(INT.fullmatch(v) and 1<=int(v)<=n for v in r)
                    for r in lines[1:])):
                for vertices in range(1,5):
                    for directed in (False,True):
                        edges=[(u,v) for u in range(1,vertices+1) for v in range(1,vertices+1)
                               if u!=v and (directed or u<v)]
                        def graph(rank,vertices=vertices,edges=edges):
                            selected=[e for i,e in enumerate(edges) if rank>>i&1]
                            return f"{vertices} {len(selected)}\n"+"".join(f"{u} {v}\n" for u,v in selected)
                        add(Family(f"graph:{vertices}:{'directed' if directed else 'undirected'}",
                                   1<<len(edges),graph),("graph",vertices,directed))
        # Counted one-line numeric vector. Explore every sequence in the
        # explicit small domain for n=1..4; never guess additional fields.
        if (len(lines)==2 and len(lines[0])==1 and INT.fullmatch(lines[0][0]) and
            int(lines[0][0])==len(lines[1]) and all(INT.fullmatch(v) for v in lines[1])):
            for n in range(1,5):
                add(grid_family(f"vector:{n}",[[str(n)],["0"]*n],
                                [(1,j) for j in range(n)],[SMALL]*n),("vector",n))
        # Fixed format, fixed other fields. Preserve a multiline header by
        # default; explore up to six numeric/string fields per family.
        positions=[(i,j) for i,row in enumerate(lines) if i or len(lines)==1
                   for j,v in enumerate(row) if INT.fullmatch(v) or WORD.fullmatch(v)]
        for start in range(0,len(positions),MAX_FIELDS):
            fields=positions[start:start+MAX_FIELDS]
            domains=[]
            for i,j in fields:
                v=lines[i][j]
                base=SMALL if INT.fullmatch(v) else ("a","b","aa","ab","ba","bb")
                domains.append(tuple(dict.fromkeys((*base,v))))
            key=("fixed",tuple(map(tuple,lines)),tuple(fields))
            add(grid_family("fixed:"+str(start),lines,fields,domains),key)
    return result


def next_cases(items,cursor,limit,*,skip_slots=()):
    """Round robin ranks; return exact continuation after each unique proposal."""
    if not items or len(skip_slots)>=len(items):
        return [],cursor,True
    end=max(f.count for i,f in enumerate(items) if i not in skip_slots)*len(items)
    result=[]
    seen=set()
    while cursor<end and len(result)<limit:
        rank,slot=divmod(cursor,len(items))
        cursor+=1
        f=items[slot]
        if slot in skip_slots or rank>=f.count:
            continue
        value=f.case(rank)
        if value not in seen:
            seen.add(value)
            result.append((cursor,value))
    return result,cursor,cursor>=end


def overlap_chat(chat,request,*,work,**kwargs):
    """One existing provider call on a thread; judge stays on controller thread.

    The caller owns reservation/settlement. Always join the existing request,
    even if local work closes the target; never start another provider call.
    """
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(chat,request,**kwargs)
        while not future.done():
            if not work():
                break
        return future.result()
