"""Bounded format-aware proposals. No problem IDs, reference code or known answers.
Every candidate must still go through the ordinary validator and judge.
"""
import itertools
import re
from collections import defaultdict

NUM=re.compile(r"-?\d+")
WORD=re.compile(r"[a-z]+")
MAX_BYTES=2_000_000


def upper_bounds(statement):
    """Advisory numerical bounds, not a parser for arbitrary mathematical prose."""
    values=set()
    for match in re.finditer(r"(?:\\leq(?:slant)?|\\le|≤|<=)\s*(\d+)(?:\s*\^\s*\{?(\d+)\}?)?",statement):
        base=int(match[1]); exp=int(match[2] or 1)
        if base<=10**9 and exp<=9 and base**exp<=10**9:
            values.add(base**exp)
    return sorted(v for v in values if v>=2)


def source_hints(code):
    """Cheap hints only; no static finding is a verdict."""
    hints=[]
    if re.search(r"vector\s*<\s*vector\s*<",code) and re.search(r"\([^\n]*vector\s*<[^\n]*\(",code):
        hints.append('nested_allocation')
    if re.search(r"\b(for|while)\b",code): hints.append('loop')
    if re.search(r"\b(hash|mod|unordered_map)\b|%\s*\w+",code): hints.append('hash_or_modulo')
    if re.search(r"\b(bfs|dfs|dijkstra|queue|priority_queue)\b",code,re.I): hints.append('graph_traversal')
    return hints


def emit(rows):
    return '\n'.join(' '.join(map(str,row)) for row in rows)+'\n'


def proposals(statement,samples,*,performance=False):
    """Yield (family, size, stdin), small-to-large within each family."""
    bounds=upper_bounds(statement)
    sizes=sorted({2,3,4,8,16,32,64,128,256,512,1000,2048,8192,*[v for v in bounds if v<=100000]}) if performance else [2,3,4,5,8]
    text=statement.lower()
    for sample in samples[:4]:
        rows=[l.split() for l in sample.splitlines()]
        if not rows or any(not r for r in rows) or not all(NUM.fullmatch(v) for v in rows[0]):continue
        head=list(map(int,rows[0]));n=head[0]
        if n<1:continue
        # Connected graphs, with optional source/target pair after edge rows.
        if len(head)==2 and ('граф' in text or 'graph' in text):
            m=head[1]; tail=rows[1+m:]; body=rows[1:1+m]
            if m>=1 and len(body)==m and all(len(r)==2 and all(NUM.fullmatch(v) for v in r) for r in body) and (not tail or len(tail)==1 and len(tail[0])==2 and all(NUM.fullmatch(v) for v in tail[0])):
                for size in sizes:
                    if size>100000:continue
                    chain=[(i,i+1) for i in range(1,size)]
                    for label,edges in [('chain',chain),('star',[(1,i) for i in range(2,size+1)]),('cycle',chain+([(size,1)] if size>2 else [])),('parallel',chain+chain[:1])]:
                        end=[[1,size]] if tail else []
                        yield 'graph_'+label,size,emit([[size,len(edges)],*edges,*end])
                continue
        # Counted names, preserve suffix count and valid query indices.
        if len(head)==1 and len(rows)>n and all(len(r)==1 and WORD.fullmatch(r[0]) for r in rows[1:n+1]):
            tail=rows[n+1:]
            if not tail or len(tail)==2 and len(tail[0])==1 and NUM.fullmatch(tail[0][0]) and all(NUM.fullmatch(v) for v in tail[1]):
                def name(i):
                    out=''
                    for _ in range(5):out=chr(97+i%26)+out;i//=26
                    return out
                for size in sizes:
                    if size>10000:continue
                    for prefix in ('','a'*64, 'a'*512) if performance else ('','aaa'):
                        names=[prefix+name(i) for i in range(size)]
                        suffix=[[min(size,4)],list(range(1,min(size,4)+1))] if tail else []
                        yield 'unique_words_'+str(len(prefix)),size,emit([[size],*[[v] for v in names],*suffix])
                continue
        # Score vectors constructed from actual round-robin outcomes.
        if len(head)==1 and len(rows)==2 and len(rows[1])==n and ('турнир' in text or 'tournament' in text):
            for size in sizes:
                if size>100:continue
                for mode in ('draws','ordered','cyclic','mixed'):
                    scores=[0]*size
                    for i,j in itertools.combinations(range(size),2):
                        a=1 if mode=='draws' else 2 if mode=='ordered' else (i+j)%3 if mode=='mixed' else (2 if (j-i)%2 else 0)
                        scores[i]+=a;scores[j]+=2-a
                    yield 'round_robin_'+mode,size,emit([[size],sorted(scores,reverse=True)])
            continue
        # Counted point pairs with point coordinates in header; simple polygons.
        if len(head)==3 and len(rows)==n+1 and all(len(r)==2 for r in rows[1:]) and ('многоугольник' in text or 'polygon' in text):
            for scale in ([1,10,100,1000,10000] if performance else [1,2,5,10]):
                for point in [(0,0),(scale,0),(scale,scale),(scale+1,0)]:
                    yield 'polygon_square',scale,emit([[4,*point],[-scale,-scale],[scale,-scale],[scale,scale],[-scale,scale]])
            continue
        # Numeric scalars and fixed arrays: correlated boundary and ratios,
        # preserve header cardinality when the first row is a count.
        if all(NUM.fullmatch(v) for row in rows for v in row):
            if sum(map(len,rows))<=64:
                values=([v for v in bounds if v>=10]+[10,100,1000,10**5,10**6,10**8,10**9]) if performance else [1,2,3,4,7,10]
                counted=len(rows)>1 and (n==len(rows)-1 or n==len(rows[1])) and len(head)==1
                for v in sorted(set(values)):
                    for mode in ('equal','near','alternating'):
                        out=[[str(v if mode=='equal' else max(1,v-(i+j)%2) if mode=='near' else (v if (i+j)%2==0 else 1)) for j in range(len(row))] for i,row in enumerate(rows)]
                        if counted:out[0]=rows[0]
                        yield 'numeric_'+mode,v,emit(out)


def bounded_families(statement,samples,*,performance=False,limit=96):
    groups=defaultdict(list); seen=set(samples)
    for family,size,stdin in proposals(statement,samples,performance=performance):
        if stdin in seen or len(stdin.encode())>MAX_BYTES:continue
        seen.add(stdin);groups[family].append((size,stdin))
    # Round-robin families. Performance keeps the largest legal candidates
    # available even when low sizes do not yet approach the CPU threshold.
    for items in groups.values():items.sort(key=lambda x:x[0],reverse=performance)
    out=[]
    while groups and len(out)<limit:
        for name in list(groups):
            if not groups[name]:del groups[name];continue
            size,stdin=groups[name].pop(0);out.append((name,size,stdin))
            if len(out)==limit:break
    return out
