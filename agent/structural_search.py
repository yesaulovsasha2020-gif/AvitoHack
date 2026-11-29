"""Bounded format-aware proposals. No problem IDs, reference code or known answers.
Every candidate must still go through the ordinary validator and judge.
"""
import itertools
import re
from collections import defaultdict

NUM=re.compile(r"-?\d+")
WORD=re.compile(r"[a-z]+")
MAX_BYTES=2_000_000
MAX_POOL_BYTES=24_000_000


def upper_bounds(statement):
    """Advisory numerical bounds, not a parser for arbitrary mathematical prose."""
    values=set()
    statement=re.sub(r"(?<=\d)\\[, ](?=\d)","",statement)
    for match in re.finditer(r"(?:\\leq(?:slant)?|\\le|≤|<=)\s*(\d+)(?:\s*\^\s*\{?(\d+)\}?)?",statement):
        base=int(match[1]); exp=int(match[2] or 1)
        if base<=10**9 and exp<=9 and base**exp<=10**9:
            values.add(base**exp)
    for match in re.finditer(r"(?:не превыша\w*|не превосход\w*|at most|up to)\s*\$?(\d+)(?:\s*\^\s*\{?(\d+)\}?)?",statement,re.I):
        base=int(match[1]); exp=int(match[2] or 1)
        if base<=10**9 and exp<=9 and base**exp<=10**9:values.add(base**exp)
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
    sizes=sorted({1,2,3,4,8,16,32,64,100,128,256,512,1000,2048,8192,*[v for v in bounds if v<=100000]}) if performance else [1,2,3,4,5,8]
    text=statement.lower()
    seen_shapes=set()
    for sample in samples[:4]:
        rows=[l.split() for l in sample.splitlines()]
        if not rows or any(not r for r in rows) or not all(NUM.fullmatch(v) for v in rows[0]):continue
        head=list(map(int,rows[0]));n=head[0]
        if n<1:continue
        # Connected graphs, with optional source/target pair after edge rows.
        if len(head)==2 and ('граф' in text or 'graph' in text):
            m=head[1]; tail=rows[1+m:]; body=rows[1:1+m]
            if m>=1 and len(body)==m and all(len(r)==2 and all(NUM.fullmatch(v) for v in r) for r in body) and (not tail or len(tail)==1 and len(tail[0])==2 and all(NUM.fullmatch(v) for v in tail[0])):
                if 'graph' in seen_shapes:continue
                seen_shapes.add('graph')
                for size in sizes:
                    if not 2<=size<=100000:continue
                    chain=[(i,i+1) for i in range(1,size)]
                    for label,edges in [('chain',chain),('star',[(1,i) for i in range(2,size+1)]),('cycle',chain+([(size,1)] if size>2 else [])),('parallel',chain+chain[:1])]:
                        end=[[1,size]] if tail else []
                        yield 'graph_'+label,size,emit([[size,len(edges)],*edges,*end])
                    if size>=4:
                        # Two routes between opposite vertices, with optional branches.
                        diamond=[(1,2),(1,3),(2,4),(3,4)]+[(i,i+1) for i in range(4,size)]
                        yield 'graph_diamond',size,emit([[size,len(diamond)],*diamond,*([[1,4]] if tail else [])])
                continue
        # Counted names, preserve suffix count and valid query indices.
        if len(head)==1 and len(rows)>n and all(len(r)==1 and WORD.fullmatch(r[0]) for r in rows[1:n+1]):
            tail=rows[n+1:]
            if not tail or len(tail)==2 and len(tail[0])==1 and NUM.fullmatch(tail[0][0]) and all(NUM.fullmatch(v) for v in tail[1]):
                def name(i):
                    out=''
                    for _ in range(5):out=chr(97+i%26)+out;i//=26
                    return out
                if 'words' in seen_shapes:continue
                seen_shapes.add('words')
                for size in sizes:
                    if size>10000:continue
                    for prefix in ('','a'*64, 'a'*512, 'a'*1500) if performance else ('','aaa'):
                        if size*(len(prefix)+6)>MAX_BYTES:continue
                        names=[prefix+name(i) for i in range(size)]
                        suffix=[[min(size,4)],list(range(1,min(size,4)+1))] if tail else []
                        yield 'unique_words_'+str(len(prefix)),size,emit([[size],*[[v] for v in names],*suffix])
                continue
        # Score vectors constructed from actual round-robin outcomes.
        if len(head)==1 and len(rows)==2 and len(rows[1])==n and ('турнир' in text or 'tournament' in text):
            if 'tournament' in seen_shapes:continue
            seen_shapes.add('tournament')
            for size in sizes:
                if size>100:continue
                for mode in ('draws','ordered','cyclic','mixed'):
                    scores=[0]*size
                    for i,j in itertools.combinations(range(size),2):
                        a=1 if mode=='draws' else 2 if mode=='ordered' else (i+j)%3 if mode=='mixed' else (2 if (j-i)%2 else 0)
                        scores[i]+=a;scores[j]+=2-a
                    yield 'round_robin_'+mode,size,emit([[size],sorted(scores,reverse=True)])
            continue
        # Parallel counted numeric arrays and a secondary header parameter.
        if len(head)==2 and len(rows)==3 and all(len(r)==n and all(NUM.fullmatch(v) for v in r) for r in rows[1:]):
            if 'parallel_arrays' in seen_shapes:continue
            seen_shapes.add('parallel_arrays')
            for size in sizes:
                if size>10000:continue
                for weight in ([1,10,100] if performance else [1,2,5]):
                    for mode in ('equal','alternating','ordered'):
                        a=[weight if mode=='equal' else 1+(i%weight) if mode=='ordered' else weight if i%2 else 1 for i in range(size)]
                        b=[weight if mode=='equal' else a[-1-i] for i in range(size)]
                        for cap in dict.fromkeys((max(1,sum(a)//2),sum(a),max(1,min(a)-1))):
                            yield 'parallel_arrays_'+mode,size,emit([[size,cap],a,b])
            continue
        # Clock records have coupled hour/minute ranges; resize complete records.
        if len(head)==1 and len(rows)==n+1 and all(len(r)==4 and all(NUM.fullmatch(v) for v in r) for r in rows[1:]) and (('час' in text and 'минут' in text) or ('hour' in text and 'minute' in text)):
            if 'clock' in seen_shapes:continue
            seen_shapes.add('clock')
            records={'all_day':[(0,0,0,0),(12,30,12,30)],'wrap':[(23,59,0,1),(22,0,2,0)],'touch':[(0,0,12,0),(12,0,0,0)],'nested':[(8,0,18,0),(9,30,17,30)],'mixed':[(0,0,0,0),(23,59,0,0),(0,0,0,1)]}
            for size in sizes:
                if size>10000:continue
                for mode,body in records.items():
                    yield 'clock_'+mode,size,emit([[size],*[body[i%len(body)] for i in range(size)]])
            continue
        # Counted scalar records: preserve the declared number of queries.
        if len(head)==1 and len(rows)==n+1 and all(len(r)==1 and NUM.fullmatch(r[0]) for r in rows[1:]):
            if 'scalar_records' in seen_shapes:continue
            seen_shapes.add('scalar_records')
            scalar_sizes=sorted(set(sizes+([100000,250000] if performance else [])))
            for size in scalar_sizes:
                if size>250000:continue
                for mode,values in [('constant',['1']),('mixed',['0','1','2','3','5','8','13','4','7']),('wide',['9'*64,'1'+'0'*63])]:
                    if size*(max(map(len,values))+1)>MAX_BYTES:continue
                    yield 'scalar_records_'+mode,size,emit([[size],*[[values[i%len(values)]] for i in range(size)]])
            continue
        # Counted point pairs with point coordinates in header; simple polygons.
        if len(head)==3 and len(rows)==n+1 and all(len(r)==2 for r in rows[1:]) and ('многоугольник' in text or 'polygon' in text):
            if 'polygon' in seen_shapes:continue
            seen_shapes.add('polygon')
            for scale in ([1,10,100,1000,10000] if performance else [1,2,5,10]):
                for point in [(0,0),(scale,0),(scale,scale),(scale+1,0)]:
                    yield 'polygon_square',scale,emit([[4,*point],[-scale,-scale],[scale,-scale],[scale,scale],[-scale,scale]])
                    yield 'polygon_concave',scale,emit([[5,*point],[-scale,-scale],[scale,-scale],[scale,scale],[0,0],[-scale,scale]])
            continue
        # Fixed-size numeric vector with a scalar parameter. Preserve its
        # width; vary value ratios and the parameter independently.
        if len(head)==1 and len(rows)==2 and len(rows[1])>=2 and len(rows[1])!=n and all(NUM.fullmatch(v) for v in rows[1]):
            width=len(rows[1]); key=('fixed_vector',width)
            if key in seen_shapes:continue
            seen_shapes.add(key)
            scales=sorted({1,2,4,8,16,32,100,*([1000,10**5,10**8,10**9] if performance else [])})
            for scale in scales:
                vectors={'plateau':[scale]*width,'rise':[min(10**9,scale*(i+1)) for i in range(width)],'fall':[min(10**9,scale*(width-i)) for i in range(width)],'alternating':[scale if i%2 else 1 for i in range(width)],'spike_front':[scale]+[1]*(width-1),'spike_back':[1]*(width-1)+[scale]}
                for mode,vector in vectors.items():
                    for demand in dict.fromkeys((scale,max(1,scale-1),min(10**9,scale+1))):
                        yield 'fixed_vector_'+mode,scale,emit([[demand],vector])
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


def bounded_families(statement,samples,*,performance=False,limit=96,accept=None,deadline=None):
    import time
    groups=defaultdict(list); seen=set(samples); used_bytes=0
    for family,size,stdin in proposals(statement,samples,performance=performance):
        if deadline is not None and time.monotonic()>=deadline:break
        length=len(stdin.encode())
        if stdin in seen or length>MAX_BYTES:continue
        if used_bytes+length>MAX_POOL_BYTES:continue
        if accept is not None and not accept(stdin):continue
        seen.add(stdin);groups[family].append((size,stdin));used_bytes+=length
    # Round-robin families. Performance keeps the largest legal candidates
    # available even when low sizes do not yet approach the CPU threshold.
    for name,items in list(groups.items()):
        buckets=defaultdict(list)
        for size,stdin in items:buckets[size].append((size,stdin))
        ordered=[]
        sizes=sorted(buckets,reverse=performance)
        while any(buckets.values()):
            for size in sizes:
                if buckets[size]:ordered.append(buckets[size].pop(0))
        groups[name]=ordered
    out=[]
    while groups and len(out)<limit:
        for name in list(groups):
            if not groups[name]:del groups[name];continue
            size,stdin=groups[name].pop(0);out.append((name,size,stdin))
            if len(out)==limit:break
    return out
