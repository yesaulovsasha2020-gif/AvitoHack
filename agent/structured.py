"""Deterministic, format-aware mutations, independent of problem IDs and source code.

Candidates are only proposals; the caller must validate them. No task-specific
answers or generators are included. Keep input size and work bounded.
"""
import itertools
import re

INT=re.compile(r"[+-]?[0-9]{1,10}")
WORD=re.compile(r"[a-z]{1,100}")


def proposals(text):
    if len(text)>4096:
        return
    lines=[line.split() for line in text.splitlines()]
    if not lines or any(not row for row in lines) or len(lines)>80:
        return
    def emit(rows):
        return "\n".join(" ".join(row) for row in rows)+"\n"
    def change(row,col,value):
        out=[r.copy() for r in lines]
        out[row][col]=str(value)
        return emit(out)

    # Counted homogeneous records and parallel vectors: resize while updating
    # the count. The validator rejects formats with additional dependencies.
    for h in range(min(2,len(lines[0]))):
        if not INT.fullmatch(lines[0][h]):
            continue
        n=int(lines[0][h])
        if not 1<=n<=64:
            continue
        for trailing in range(min(3,len(lines)-1)):
            body=lines[1:len(lines)-trailing if trailing else None]
            tail=lines[len(lines)-trailing:] if trailing else []
            if len(body)==n and len({len(r) for r in body})==1:
                for size in (1,2,3,n+1,n*2,min(64,n*4)):
                    if size==n or size>64:
                        continue
                    header=lines[0].copy()
                    header[h]=str(size)
                    yield emit([header]+[body[i%n] for i in range(size)]+tail)
            if body and all(len(r)==n for r in body):
                for size in (1,2,3,n+1,n*2,min(64,n*4)):
                    if size==n or size>64:
                        continue
                    header=lines[0].copy()
                    header[h]=str(size)
                    yield emit([header]+[[r[i%n] for i in range(size)] for r in body]+tail)

    # Preserve totals by transferring units between fields. Sorted variants
    # also suit input specifications requiring ordered numeric sequences.
    for i,row in enumerate(lines):
        if 2<=len(row)<=32 and all(INT.fullmatch(v) for v in row):
            a=list(map(int,row))
            for j,k in itertools.islice(itertools.combinations(range(len(a)),2),32):
                for delta in (1,-1,2,-2):
                    b=a.copy()
                    b[j]+=delta
                    b[k]-=delta
                    for vals in (b,sorted(b,reverse=True)):
                        out=[r.copy() for r in lines]
                        out[i]=list(map(str,vals))
                        yield emit(out)

    # Change whole vectors and relationships, not just individual values.
    for i,row in enumerate(lines):
        if len(row)>64 or not all(INT.fullmatch(v) for v in row):
            continue
        a=list(map(int,row))
        variants=[a[::-1],sorted(a),sorted(a,reverse=True)]
        if len(a)>1:
            variants.extend([[v]*len(a) for v in dict.fromkeys((min(a),max(a),1,2))])
        variants.extend([[v+d for v in a] for d in (-1,1)])
        for vals in variants:
            out=[r.copy() for r in lines]
            out[i]=list(map(str,vals))
            yield emit(out)

    # Prefix relationships, empty-prefix boundary (one character), and
    # repeated patterns. Keep distinct-name constraints to the validator.
    words=[(i,j,v) for i,row in enumerate(lines) for j,v in enumerate(row) if WORD.fullmatch(v)]
    for i,j,w in words[:24]:
        for v in (w[:1],w[:-1],w+"a","a"+w,w*2,w[::-1]):
            if v:
                yield change(i,j,v)
        for ii,jj,v in words[:8]:
            if (i,j)!=(ii,jj):
                yield change(i,j,v+"a")
                yield change(i,j,v[:1]+w)
    # Coupled replacement of numeric fields is useful when equalities or
    # invariants matter. Leave individual numeric steps to neighbors().
    nums=[(i,j,int(v)) for i,r in enumerate(lines) for j,v in enumerate(r) if INT.fullmatch(v)]
    for (i,j,a),(k,l,b) in itertools.islice(itertools.combinations(nums[:24],2),48):
        for x,y in ((b,a),(a,a),(b,b),(a+1,b+1),(a-1,b-1)):
            out=[r.copy() for r in lines]
            out[i][j],out[k][l]=str(x),str(y)
            yield emit(out)


def structured_neighbors(text,accept,limit=24,attempt_limit=2500):
    if not 1<=limit<=64:
        raise ValueError("limit must be 1..64")
    seen={text}
    result=[]
    for candidate in itertools.islice(proposals(text),attempt_limit):
        if candidate in seen or len(candidate)>16384:
            continue
        seen.add(candidate)
        if accept(candidate):
            result.append(candidate)
            if len(result)>=limit:
                break
    return result


def mixed_neighbors(text,accept,limit=24):
    from .neighbors import neighbors
    result=[]
    def unique(candidate):
        return candidate not in result and accept(candidate)
    # Split the budget between local and structural changes; preserve the
    # proven numeric-neighbor strategy, with structural fallback.
    result.extend(neighbors(text,unique,max(1,limit//2)))
    remaining=limit-len(result)
    if remaining:
        result.extend(structured_neighbors(text,unique,remaining))
    remaining=limit-len(result)
    if remaining:
        result.extend(neighbors(text,unique,remaining))
    return result
