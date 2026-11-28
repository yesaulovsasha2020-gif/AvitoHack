"""Deterministic generic stress generators, with no contest-specific formats.

The model supplies serialization and task constraints. Seeds are explicit.
The same module is available as "stress" inside isolated generator scripts.
"""
import random
import itertools


def counted_lines(records):
    """One stdin for N followed by N single-line string records; not validation."""
    if not isinstance(records,(list,tuple)) or len(records)>1000000:
        raise ValueError("records must be a bounded list/tuple of single-line strings")
    if any(not isinstance(x,str) or "\n" in x or "\r" in x for x in records):
        raise ValueError("each record must be a single-line string")
    header=str(len(records))+"\n"
    if len(header)+sum(len(x.encode("utf-8"))+1 for x in records)>4000000:
        raise ValueError("counted input exceeds 4 million bytes")
    return header+"".join(x+"\n" for x in records)


def decimal_string(digits,kind="random",seed=0):
    """Positive decimal token, exact length, no leading zero or bigint conversion."""
    _check(digits,1,1,1000000)
    if type(seed) is not int or not 0<=seed<=2**31-1:
        raise ValueError("invalid decimal seed")
    if kind=="nines":
        return "9"*digits
    if kind=="power_of_ten":
        return "1"+"0"*(digits-1)
    if kind=="alternating":
        return ("90"*((digits+1)//2))[:digits]
    if kind!="random":
        raise ValueError("unknown decimal kind")
    rng=random.Random(seed)
    return str(rng.randrange(1,10))+"".join(rng.choices("0123456789",k=digits-1))


def prefix_strings(n,length,common=0,alphabet="abcdefghijklmnopqrstuvwxyz",seed=0):
    """n distinct equal-length strings, at least common shared prefix, <=4M chars."""
    _check(n,1,1,1000000)
    _check(length,1,1,1000000)
    if (type(common) is not int or not 0<=common<=length or n*length>4000000 or
        not isinstance(alphabet,str) or not 2<=len(alphabet)<=95 or
        len(set(alphabet))!=len(alphabet) or
        any(not 33<=ord(c)<=126 for c in alphabet) or
        type(seed) is not int or not 0<=seed<=2**31-1):
        raise ValueError("invalid prefix family bounds/alphabet/seed")
    needed=0;capacity=1
    while capacity<n:
        needed+=1;capacity*=len(alphabet)
    if needed>length-common:
        raise ValueError("suffix too short for distinct strings")
    prefix=alphabet[0]*(length-needed)
    result=[]
    for i in range(n):
        value=i;tail=[]
        for _ in range(needed):
            value,digit=divmod(value,len(alphabet));tail.append(alphabet[digit])
        result.append(prefix+"".join(reversed(tail)))
    random.Random(seed).shuffle(result)
    return result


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


# Extended generators return data fragments, never assume a task's stdin format.
# Existing public helpers above retain their signatures and behavior.


def _integer(value, name):
    if type(value) is not int or not -(1<<63)<=value<=(1<<63)-1:
        raise ValueError(name+" must be a signed 64-bit integer")


def _bounds(lo, hi):
    _integer(lo,"lo")
    _integer(hi,"hi")
    if lo>hi:
        raise ValueError("lo > hi")


def sizes(lo, hi):
    """Useful sizes: ends, near ends, small sizes and power-of-two neighbors."""
    _bounds(lo,hi)
    if lo<0 or hi>1000000:
        raise ValueError("sizes must be in 0..1000000")
    values=set(numbers(lo,hi))
    k=1
    while k<=hi:
        values.update(x for x in (k-1,k,k+1) if lo<=x<=hi)
        k*=10
    return sorted(values)


def array(n, lo=0, hi=100, kind="random", seed=0):
    """One integer array; choose a pattern instead of materializing a whole suite."""
    _bounds(lo,hi)
    _check(n,lo,hi)
    r=random.Random(seed)
    if kind=="random":
        return [r.randint(lo,hi) for _ in range(n)]
    if kind=="equal":
        return [r.randint(lo,hi)]*n
    if kind=="few":
        pool=[r.randint(lo,hi) for _ in range(min(n,3))]
        return [r.choice(pool) for _ in range(n)]
    if kind=="alternating":
        return [(lo,hi)[i%2] for i in range(n)]
    if kind=="saw":
        return [lo+i%min(hi-lo+1,7) for i in range(n)]
    if kind=="mountain":
        return [lo+min(i,n-1-i,hi-lo) for i in range(n)]
    if kind=="outlier":
        a=[lo]*n
        a[r.randrange(n)]=hi
        return a
    if kind in ("ascending","descending","almost_sorted"):
        a=sorted(r.randint(lo,hi) for _ in range(n))
        if kind=="descending":
            a.reverse()
        elif kind=="almost_sorted" and n>1:
            i,j=r.sample(range(n),2)
            a[i],a[j]=a[j],a[i]
        return a
    if kind=="distinct":
        if n>hi-lo+1:
            raise ValueError("not enough distinct values")
        # Floyd sampling does not depend on len(range()) fitting Py_ssize_t.
        chosen=set()
        a=[]
        for j in range(hi-lo+1-n,hi-lo+1):
            t=r.randrange(j+1)
            v=j if t in chosen else t
            chosen.add(v)
            a.append(lo+v)
        r.shuffle(a)
        return a
    raise ValueError("unknown array kind")


def permutation(n, kind="random", seed=0):
    """One 1-based permutation; includes low-disorder and high-disorder patterns."""
    _check(n,1,1)
    a=list(range(1,n+1))
    r=random.Random(seed)
    if kind=="identity":
        return a
    if kind=="reverse":
        return a[::-1]
    if kind=="random":
        r.shuffle(a)
        return a
    if kind=="rotate":
        k=r.randrange(n)
        return a[k:]+a[:k]
    if kind=="adjacent":
        if n>1:
            k=r.randrange(n-1)
            a[k],a[k+1]=a[k+1],a[k]
        return a
    if kind=="zigzag":
        return [i//2+1 if i%2==0 else n-i//2 for i in range(n)]
    raise ValueError("unknown permutation kind")


def _edge_rank(n,a,b):
    # Rank of 1 <= a < b <= n in lexicographic upper triangle.
    return (a-1)*(2*n-a)//2+b-a-1


def _edge_at(n,k):
    lo,hi=1,n-1
    while lo<hi:
        mid=(lo+hi+1)//2
        if (mid-1)*(2*n-mid)//2<=k:
            lo=mid
        else:
            hi=mid-1
    return lo,lo+1+k-(lo-1)*(2*n-lo)//2


def edges(n, m, kind="undirected", seed=0):
    """Exactly m unique 1-based edges. No self-loops.
    kinds: undirected, connected, disconnected, dag, directed, bipartite.
    """
    _check(n,1,1,100000)
    if type(m) is not int or not 0<=m<=1000000:
        raise ValueError("invalid edge count")
    r=random.Random(seed)
    total=n*(n-1)//2
    if kind=="directed":
        total*=2
    elif kind=="bipartite":
        total=(n//2)*(n-n//2)
    elif kind=="disconnected":
        if n<2:
            raise ValueError("disconnected graph requires at least two vertices")
        left=n//2
        left_total=left*(left-1)//2
        total=left_total+(n-left)*(n-left-1)//2
    elif kind not in ("undirected","connected","dag"):
        raise ValueError("unknown edge kind")
    if m>total or (kind=="connected" and m<n-1):
        raise ValueError("impossible edge count")
    # Sample ranks, never enumerate the entire O(n^2) edge space.
    if kind=="connected":
        out=graphs(n,"tree",seed=seed)
        blocked=sorted(_edge_rank(n,a,b) for a,b in out)
        # Map a rank in the complement to the original rank by binary search.
        import bisect
        for k in r.sample(range(total-len(blocked)),m-len(out)):
            left,right=k,k+len(blocked)
            while left<right:
                mid=(left+right)//2
                if mid-bisect.bisect_right(blocked,mid)>=k:
                    right=mid
                else:
                    left=mid+1
            out.append(_edge_at(n,left))
        r.shuffle(out)
        return out
    out=[]
    for k in r.sample(range(total),m):
        if kind=="directed":
            a,b=divmod(k,n-1)
            out.append((a+1,b+1+(b>=a)))
        elif kind=="bipartite":
            a,b=divmod(k,n-n//2)
            out.append((a+1,b+n//2+1))
        elif kind=="disconnected":
            if k<left_total:
                out.append(_edge_at(left,k))
            else:
                a,b=_edge_at(n-left,k-left_total)
                out.append((a+left,b+left))
        else:
            out.append(_edge_at(n,k))
    if kind=="dag":
        order=permutation(n,seed=seed)
        out=[(order[a-1],order[b-1]) for a,b in out]
    return out


def weighted_edges(edge_list, lo=0, hi=100, kind="random", seed=0):
    """Add integer weights to existing edges; preserve orientation and endpoints."""
    _bounds(lo,hi)
    if not isinstance(edge_list,(list,tuple)) or len(edge_list)>1000000:
        raise ValueError("invalid edges")
    if not edge_list:
        return []
    weights=array(len(edge_list),lo,hi,kind,seed)
    return [(u,v,w) for (u,v),w in zip(edge_list,weights)]


def ranges(n, q, kind="random", seed=0):
    """q inclusive 1-based ranges in [1,n], useful for query workloads."""
    _check(n,1,1)
    _check(q,1,1)
    r=random.Random(seed)
    if kind=="random":
        return [tuple(sorted((r.randint(1,n),r.randint(1,n)))) for _ in range(q)]
    if kind=="full":
        return [(1,n)]*q
    if kind=="point":
        return [(i%n+1,i%n+1) for i in range(q)]
    if kind=="nested":
        return [(1+i%((n+1)//2),n-i%((n+1)//2)) for i in range(q)]
    if kind=="alternating":
        return [(1,n) if i%2==0 else (i%n+1,i%n+1) for i in range(q)]
    if kind=="prefix":
        return [(1,i%n+1) for i in range(q)]
    if kind=="suffix":
        return [(i%n+1,n) for i in range(q)]
    raise ValueError("unknown range kind")


def pairs(n, lo=1, hi=100, kind="random", seed=0):
    """Integer pairs: equal, consecutive, shared factors, extremes, random."""
    _bounds(lo,hi)
    _check(n,lo,hi)
    r=random.Random(seed)
    if kind=="equal":
        return [(v,v) for v in array(n,lo,hi,seed=seed)]
    if kind=="consecutive":
        if lo==hi:
            raise ValueError("consecutive pairs require two values")
        return [(v,v+1) for v in array(n,lo,hi-1,seed=seed)]
    if kind=="extremes":
        return [(lo,hi) if i%2==0 else (hi,lo) for i in range(n)]
    if kind=="common_factor":
        # Explicit common factor 2; no promise of exact gcd.
        a,b=-((-lo)//2),hi//2
        if a>b:
            raise ValueError("no multiple of two in bounds")
        return [(2*r.randint(a,b),2*r.randint(a,b)) for _ in range(n)]
    if kind=="random":
        return [(r.randint(lo,hi),r.randint(lo,hi)) for _ in range(n)]
    raise ValueError("unknown pair kind")


def exhaustive(n, values, limit=64):
    """Bounded lexicographic prefix of Cartesian product, as lists."""
    if type(n) is not int or not 0<=n<=64 or type(limit) is not int or not 1<=limit<=64:
        raise ValueError("invalid exhaustive size/limit")
    if not isinstance(values,(list,tuple,str)) or not 1<=len(values)<=64:
        raise ValueError("values must contain 1..64 symbols")
    if any(type(x) not in (int,str) or isinstance(x,str) and len(x)>16 for x in values):
        raise ValueError("invalid exhaustive symbol")
    return [list(row) for row in itertools.islice(itertools.product(values,repeat=n),limit)]


def partition(total, n, minimum=0, seed=0):
    """n nonnegative parts summing to total, each >= minimum."""
    _integer(total,"total")
    _integer(minimum,"minimum")
    _check(n,0,0)
    if minimum<0 or total<n*minimum:
        raise ValueError("impossible partition")
    rest=total-n*minimum
    # Stars and bars, no large population allocation.
    r=random.Random(seed)
    if rest+n-1>(1<<63)-1:
        raise ValueError("partition range too large")
    cuts=sorted(r.sample(range(rest+n-1),n-1))
    return [b-a-1+minimum for a,b in zip([-1]+cuts,cuts+[rest+n-1])]


def matrix(rows, cols, lo=0, hi=1, kind="random", seed=0):
    """One bounded grid, with patterns for connectivity and DP workloads."""
    _bounds(lo,hi)
    _check(rows,lo,hi)
    _check(cols,lo,hi)
    if rows*cols>1000000:
        raise ValueError("matrix too large")
    r=random.Random(seed)
    if kind=="random":
        return [[r.randint(lo,hi) for _ in range(cols)] for _ in range(rows)]
    if kind=="equal":
        value=r.randint(lo,hi)
        return [[value]*cols for _ in range(rows)]
    if kind=="checkerboard":
        return [[(lo,hi)[(i+j)%2] for j in range(cols)] for i in range(rows)]
    if kind=="border":
        return [[hi if i in (0,rows-1) or j in (0,cols-1) else lo
                 for j in range(cols)] for i in range(rows)]
    if kind=="stripes":
        return [[(lo,hi)[i%2]]*cols for i in range(rows)]
    if kind=="diagonal":
        return [[hi if i==j else lo for j in range(cols)] for i in range(rows)]
    if kind in ("sparse","dense"):
        a,b=(lo,hi) if kind=="sparse" else (hi,lo)
        return [[b if r.randrange(10)==0 else a for _ in range(cols)] for _ in range(rows)]
    raise ValueError("unknown matrix kind")


def points(n,lo=-100,hi=100,kind="random",seed=0):
    """2D integer points; repeats allowed except in distinct mode."""
    _bounds(lo,hi)
    _check(n,lo,hi)
    r=random.Random(seed)
    if kind=="random":
        return [(r.randint(lo,hi),r.randint(lo,hi)) for _ in range(n)]
    if kind=="collinear":
        y=r.randint(lo,hi)
        return [(r.randint(lo,hi),y) for _ in range(n)]
    if kind=="diagonal":
        return [(x,x) for x in array(n,lo,hi,seed=seed)]
    if kind=="corners":
        pool=[(lo,lo),(lo,hi),(hi,hi),(hi,lo)]
        return [pool[i%4] for i in range(n)]
    if kind=="equal":
        return [(r.randint(lo,hi),r.randint(lo,hi))]*n
    if kind=="distinct":
        width=hi-lo+1
        total=width*width
        if n>total:
            raise ValueError("not enough distinct points")
        chosen=set()
        out=[]
        for j in range(total-n,total):
            t=r.randrange(j+1)
            k=j if t in chosen else t
            chosen.add(k)
            x,y=divmod(k,width)
            out.append((lo+x,lo+y))
        r.shuffle(out)
        return out
    raise ValueError("unknown point kind")


def brackets(pairs,kind="random",seed=0):
    """Balanced parentheses with exactly pairs opening and closing characters."""
    _check(pairs,1,1,500000)
    if kind=="nested":
        return "("*pairs+")"*pairs
    if kind=="flat":
        return "()"*pairs
    if kind!="random":
        raise ValueError("unknown bracket kind")
    r=random.Random(seed)
    opens=closes=pairs
    out=[]
    while opens or closes:
        if opens and (opens==closes or r.randrange(2)==0):
            out.append("(")
            opens-=1
        else:
            out.append(")")
            closes-=1
    return "".join(out)


def _graph_limits(n, m, seed, max_n, max_m):
    if (type(max_n) is not int or not 1<=max_n<=100000 or
        type(max_m) is not int or not 1<=max_m<=1000000 or
        type(seed) is not int or not 0<=seed<=2**31-1 or
        not 1<=n<=max_n or not 0<=m<=max_m):
        raise ValueError("graph exceeds explicit vertex/edge limits or invalid seed")


def parallel_edges(n, m, seed=0, *, max_n=100000, max_m=1000000):
    """Connected undirected multigraph, exactly n vertices and m edges.
    Requires n>=2, m>=n; at least one repeated edge, no self-loops.
    All extra edges repeat a spanning-tree edge. Only for tasks allowing this.
    """
    if type(n) is not int or type(m) is not int or n<2 or m<n:
        raise ValueError("parallel edges require n>=2 and m>=n")
    _graph_limits(n,m,seed,max_n,max_m)
    out=graphs(n,"tree",seed=seed)
    r=random.Random(seed)
    out.extend(out[r.randrange(n-1)] for _ in range(m-n+1))
    r.shuffle(out)
    return out


def _layered_labels(n, seed):
    r=random.Random(seed)
    interior=list(range(2,n))
    r.shuffle(interior)
    return [1]+interior+[n],r


def layered_graph(width, layers, seed=0, *, max_n=100000, max_m=1000000, directed=False):
    """Simple unit-edge graph: source=1, sink=n, width>=2, layers>=1.
    n=2+width*layers; m=2*width+(layers-1)*width**2.
    Exactly width**layers shortest paths of length layers+1.
    Directed mode is a DAG; default is undirected and connected.
    """
    if (type(width) is not int or type(layers) is not int or
        not 2<=width<=100000 or not 1<=layers<=100000 or type(directed) is not bool):
        raise ValueError("invalid width/layers/directed")
    n=2+width*layers
    m=2*width+(layers-1)*width*width
    _graph_limits(n,m,seed,max_n,max_m)
    labels,r=_layered_labels(n,seed)
    out=[]
    prev=[1]
    for i in range(layers):
        curr=labels[1+i*width:1+(i+1)*width]
        out.extend((u,v) for u in prev for v in curr)
        prev=curr
    out.extend((u,n) for u in prev)
    if not directed:
        out=[(min(u,v),max(u,v)) for u,v in out]
    r.shuffle(out)
    return out


def diamond_chain(k, seed=0, *, max_n=100000, max_m=1000000, directed=False):
    """k serial diamonds: n=3*k+1, m=4*k, source=1, sink=n.
    Simple unit-edge graph with exactly 2**k shortest paths of length 2*k.
    Undirected connected or directed DAG; no parallel edges or self-loops.
    """
    if type(k) is not int or not 1<=k<=100000 or type(directed) is not bool:
        raise ValueError("invalid diamond count/directed")
    n,m=3*k+1,4*k
    _graph_limits(n,m,seed,max_n,max_m)
    labels,r=_layered_labels(n,seed)
    out=[]
    for i in range(k):
        a,b,c,d=labels[3*i:3*i+4]
        out.extend(((a,b),(a,c),(b,d),(c,d)))
    if not directed:
        out=[(min(u,v),max(u,v)) for u,v in out]
    r.shuffle(out)
    return out
