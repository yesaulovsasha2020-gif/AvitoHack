"""Trusted, conservative validators for the local contest dataset.

Only evaluation uses these task-specific rules; the agent never sees the
reference source. Keep line structure consistent with the statements.
"""
import re

INT = re.compile(r"[+-]?[0-9]+")
NAME = re.compile(r"[a-z]{1,2000}")


def nums(line, count, lo, hi):
    fields = line.split()
    if len(fields) != count:
        raise ValueError("wrong number of fields")
    if any(len(x) > 16 or not INT.fullmatch(x) for x in fields):
        raise ValueError("invalid integer")
    values = list(map(int, fields))
    if any(not lo <= v <= hi for v in values):
        raise ValueError("integer out of bounds")
    return values


def exact(lines, count):
    if len(lines) != count:
        raise ValueError("wrong line count")


def task1(lines):
    exact(lines, 1)
    nums(lines[0], 5, 1, 10**6)
    # Contradictory building information is explicitly allowed.


def task2(lines):
    exact(lines, 2)
    for line in lines:
        nums(line, 1, 1, 10**9)


def task3(lines):
    n, = nums(lines[0], 1, 1, 1000)
    exact(lines, n + 3)
    names = [s.strip() for s in lines[1:n+1]]
    if any(not NAME.fullmatch(s) for s in names) or len(set(names)) != n:
        raise ValueError("invalid or duplicate filenames")
    k, = nums(lines[n+1], 1, 1, 10)
    nums(lines[n+2], k, 1, n)


def task4(lines):
    exact(lines, 3)
    n, m = nums(lines[0], 2, 1, 10000)
    if n > 100:
        raise ValueError("too many items")
    nums(lines[1], n, 1, 100)
    nums(lines[2], n, 1, 100)


def task5(lines):
    n, = nums(lines[0], 1, 1, 1000)
    exact(lines, n+1)
    for line in lines[1:]:
        h1, m1, h2, m2 = nums(line, 4, 0, 59)
        if max(h1, h2) > 23:
            raise ValueError("invalid hour")


def task6(lines):
    exact(lines, 2)
    nums(lines[0], 1, 1, 10**9)
    nums(lines[1], 31, 1, 10**9)


def task7(lines):
    exact(lines, 2)
    n, = nums(lines[0], 1, 1, 100)
    scores = nums(lines[1], n, 0, 2*(n-1))
    if scores != sorted(scores, reverse=True):
        raise ValueError("scores not sorted")
    total = 0
    # Generalized tournament score sequence: each pair contributes 2,
    # including draws. Prefix inequalities are necessary and sufficient.
    for k, score in enumerate(reversed(scores), 1):
        total += score
        if total < k*(k-1):
            raise ValueError("impossible tournament")
    if total != n*(n-1):
        raise ValueError("wrong total score")


def task8(lines):
    n, m = nums(lines[0], 2, 1, 100000)
    if n < 2:
        raise ValueError("too few vertices")
    exact(lines, m+2)
    parent = list(range(n+1))
    size = [1]*(n+1)
    components = n
    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    for line in lines[1:m+1]:
        a, b = nums(line, 2, 1, n)
        if a == b:
            raise ValueError("self-loop")
        a, b = find(a), find(b)
        if a != b:
            if size[a] < size[b]:
                a, b = b, a
            parent[b] = a
            size[a] += size[b]
            components -= 1
    s, t = nums(lines[-1], 2, 1, n)
    if s == t or components != 1:
        raise ValueError("bad terminals or disconnected graph")


def task9(lines):
    n, = nums(lines[0], 1, 1, 10**6)
    exact(lines, n+1)
    for line in lines[1:]:
        value = line.strip()
        if not INT.fullmatch(value) or len(value.lstrip("+-")) > 5000:
            raise ValueError("invalid big integer")


def cross(a, b, c):
    return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])


def on(a, b, c):
    return (cross(a,b,c) == 0 and
            min(a[0], b[0]) <= c[0] <= max(a[0], b[0]) and
            min(a[1], b[1]) <= c[1] <= max(a[1], b[1]))


def intersects(a,b,c,d):
    x,y,z,w = cross(a,b,c),cross(a,b,d),cross(c,d,a),cross(c,d,b)
    return ((x*y < 0 and z*w < 0) or on(a,b,c) or on(a,b,d)
            or on(c,d,a) or on(c,d,b))


def hull(points):
    def chain(seq):
        out = []
        for p in seq:
            while len(out) >= 2 and cross(out[-2],out[-1],p) <= 0:
                out.pop()
            out.append(p)
        return out
    seq = sorted(points)
    return chain(seq)[:-1] + chain(reversed(seq))[:-1]


def task10(lines):
    n, px, py = nums(lines[0], 3, -10000, 90000)
    if not 1 <= n <= 90000 or max(abs(px),abs(py)) > 10000:
        raise ValueError("bad vertex count or point")
    exact(lines,n+1)
    p = [tuple(nums(line,2,-10000,10000)) for line in lines[1:]]
    if n <= 2:
        return
    if len(set(p)) != n:
        raise ValueError("repeated vertices")
    if n > 400:
        # Conservative fast path: prove strict convexity via exact hull order.
        # Large nonconvex polygons are not yet certified by this validator.
        h = hull(p)
        if len(h) != n:
            raise ValueError("large nonconvex polygon not certified")
        i = p.index(h[0])
        q = p[i:] + p[:i]
        if q != h and q != h[:1]+h[:0:-1]:
            raise ValueError("vertices not in hull order")
        return
    # Prove simplicity for small polygons; reject collinear backtracking.
    area = sum(p[i][0]*p[(i+1)%n][1]-p[i][1]*p[(i+1)%n][0]
               for i in range(n))
    if not area:
        raise ValueError("degenerate polygon")
    for i in range(n):
        a,b,c = p[i-1],p[i],p[(i+1)%n]
        if cross(a,b,c)==0 and (on(a,b,c) or on(b,c,a)):
            raise ValueError("overlapping adjacent edges")
        for j in range(i+2,n):
            if i==0 and j==n-1:
                continue
            if intersects(p[i],p[(i+1)%n],p[j],p[(j+1)%n]):
                raise ValueError("self-intersection")


VALIDATORS = {str(i): fn for i, fn in enumerate(
    [task1,task2,task3,task4,task5,task6,task7,task8,task9,task10],1)}


def validate(problem_id, stdin):
    """Return bool; unknown task raises rather than silently accepting."""
    fn = VALIDATORS[str(problem_id)]
    if not isinstance(stdin,str) or not stdin.isascii():
        return False
    if any(ord(c)<32 and c not in "\r\n\t" for c in stdin):
        return False
    if len(stdin) > (1_000_000 if str(problem_id)=="9" else 4_000_000):
        return False
    try:
        lines = stdin.splitlines()
        fn(lines)
    except (ValueError, IndexError, OverflowError):
        return False
    return True


def validator_for(problem_id):
    if str(problem_id) not in VALIDATORS:
        raise KeyError(problem_id)
    return lambda stdin: validate(problem_id,stdin)
