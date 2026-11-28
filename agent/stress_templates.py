"""Deterministic generic stress generators, with no contest-specific formats.

The model supplies serialization and task constraints. Seeds are explicit.
The same module is available as "stress" inside isolated generator scripts.
"""
import random
import itertools


def _check(n, lo, hi, maximum=1000000):
    if type(n) is not int or not 1<=n<=maximum or lo>hi:
        raise ValueError("invalid size or bounds")


def arrays(n,lo=0,hi=100,seed=0):
    """Yield varied integer arrays of length n in [lo,hi]."""
    _check(n,lo,hi)
    r=random.Random(seed)
    a=[r.randint(lo,hi) for _ in range(n)]
    yield a
    yield sorted(a)
    yield sorted(a,reverse=True)
    yield [lo]*n
    yield [hi]*n
    yield [(lo,hi)[i%2] for i in range(n)]
    yield [lo]*(n-1)+[hi]
    yield [hi]*(n-1)+[lo]
    yield [r.choice((lo,min(lo+1,hi),max(lo,hi-1),hi)) for _ in range(n)]


def graphs(n,kind="path",extra=0,seed=0):
    """Return unique 1-based undirected edges; path, star, tree, cycle, complete, connected."""
    _check(n,1,1,100000)
    if type(extra) is not int or not 0<=extra<=1000000:
        raise ValueError("invalid extra edge count")
    r=random.Random(seed)
    if kind=="complete":
        if n*(n-1)//2>1000000:
            raise ValueError("too many complete graph edges")
        return list(itertools.combinations(range(1,n+1),2))
    if kind=="star":
        return [(1,i) for i in range(2,n+1)]
    if kind in ("path","cycle"):
        out=[(i,i+1) for i in range(1,n)]
        if kind=="cycle" and n>=3:
            out.append((1,n))
        return out
    if kind not in ("tree","connected"):
        raise ValueError("unknown graph kind")
    out=[(r.randrange(1,i),i) for i in range(2,n+1)]
    if kind=="tree":
        return out
    extra=min(extra,n*(n-1)//2-len(out))
    used=set(out)
    # Bounded rejection sampling, with deterministic completion for dense cases.
    for _ in range(extra*8+32):
        if not extra:
            break
        a,b=sorted(r.sample(range(1,n+1),2))
        if (a,b) not in used:
            used.add((a,b))
            out.append((a,b))
            extra-=1
    if extra:
        for edge in itertools.combinations(range(1,n+1),2):
            if edge not in used:
                out.append(edge)
                extra-=1
                if not extra:
                    break
    return out


def strings(n,alphabet="abc",seed=0):
    """Yield varied length-n strings over the provided alphabet."""
    _check(n,1,1)
    if not alphabet:
        raise ValueError("empty alphabet")
    r=random.Random(seed)
    a,b=alphabet[0],alphabet[-1]
    s="".join(r.choice(alphabet) for _ in range(n))
    half=s[:(n+1)//2]
    yield s
    yield a*n
    yield b*n
    yield (alphabet*((n+len(alphabet)-1)//len(alphabet)))[:n]
    yield a*(n-1)+b
    yield b+a*(n-1)
    yield half+half[:n//2][::-1]


def matrices(rows,cols,lo=0,hi=1,seed=0):
    """Yield random, constant, checkerboard, diagonal and sparse matrices."""
    _check(rows,lo,hi)
    _check(cols,lo,hi)
    if rows*cols>1000000:
        raise ValueError("matrix too large")
    r=random.Random(seed)
    yield [[r.randint(lo,hi) for _ in range(cols)] for _ in range(rows)]
    yield [[lo]*cols for _ in range(rows)]
    yield [[hi]*cols for _ in range(rows)]
    yield [[(lo,hi)[(i+j)%2] for j in range(cols)] for i in range(rows)]
    yield [[hi if i==j else lo for j in range(cols)] for i in range(rows)]


def numbers(lo,hi):
    """Bounds, near bounds, zero/small values, powers of two and neighbors."""
    if lo>hi:
        raise ValueError("invalid bounds")
    values={lo,hi,lo+1,hi-1,-1,0,1,2,-2}
    for i in range(min(256,max(abs(lo),abs(hi)).bit_length()+1)):
        k=1<<i
        values.update((k-1,k,k+1,-k-1,-k,-k+1))
    return sorted(x for x in values if lo<=x<=hi)


def intervals(n,lo=0,hi=100,seed=0):
    """Yield interval lists with valid inclusive endpoints."""
    _check(n,lo,hi)
    r=random.Random(seed)
    yield [tuple(sorted((r.randint(lo,hi),r.randint(lo,hi)))) for _ in range(n)]
    yield [(lo,hi)]*n
    yield [(lo,lo)]*n
    yield [(lo+i%(hi-lo+1),lo+i%(hi-lo+1)) for i in range(n)]
    yield [(lo+min(i,(hi-lo)//2),hi-min(i,(hi-lo)//2)) for i in range(n)]
