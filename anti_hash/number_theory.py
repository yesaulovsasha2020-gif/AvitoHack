"""Bounded integer arithmetic for local contest input construction."""
from math import gcd

MAX_BITS = 4096
MAX_FACTOR = 10**12


def integer(args, key, low=None, high=None):
    v = args.get(key)
    if type(v) is not int or abs(v).bit_length() > MAX_BITS:
        raise ValueError(f"{key} must be a bounded integer")
    if low is not None and v < low or high is not None and v > high:
        raise ValueError(f"{key} outside allowed bounds")
    return v


def exact_keys(args, required, optional=()):
    if not isinstance(args, dict) or set(required)-args.keys() or args.keys()-set(required)-set(optional):
        raise ValueError("arguments do not match operation")


def extended_gcd(a, b):
    r, s = abs(a), abs(b)
    x, u, y, v = 1, 0, 0, 1
    while s:
        q, rem = divmod(r, s)
        r, s, x, u, y, v = s, rem, u, x-q*u, v, y-q*v
    return r, x if a >= 0 else -x, y if b >= 0 else -y


def is_prime_64(n):
    if n < 2:
        return False
    for p in (2,3,5,7,11,13,17,19,23,29,31,37):
        if n % p == 0:
            return n == p
    d, shifts = n-1, 0
    while d % 2 == 0:
        d //= 2
        shifts += 1
    for a in (2,325,9375,28178,450775,9780504,1795265022):
        if a % n == 0:
            continue
        x = pow(a,d,n)
        if x in (1,n-1):
            continue
        for _ in range(shifts-1):
            x = x*x % n
            if x == n-1:
                break
        else:
            return False
    return True


def math_operation(args):
    op = args.get("op")
    ok = {"status":"ok","op":op}
    if op in ("gcd","lcm","extended_gcd"):
        exact_keys(args,("op","a","b"))
        a,b = (integer(args,k) for k in ("a","b"))
        g,x,y = extended_gcd(a,b)
        if op == "extended_gcd":
            return dict(ok,gcd=g,x=x,y=y)
        return dict(ok,result=g if op=="gcd" else abs(a//g*b) if g else 0)
    if op == "powmod":
        exact_keys(args,("op","a","exponent","modulus"))
        return dict(ok,result=pow(integer(args,"a"),integer(args,"exponent",0,10**12),integer(args,"modulus",1)))
    if op in ("inverse","solve_congruence"):
        exact_keys(args,("op","a","modulus") if op=="inverse" else ("op","a","b","modulus"))
        a,m = integer(args,"a"),integer(args,"modulus",1)
        g = gcd(a,m)
        if op == "inverse":
            return dict(ok,result=pow(a,-1,m)) if g==1 else dict(ok,status="no_inverse",gcd=g)
        b = integer(args,"b")
        if b%g:
            return dict(ok,status="no_solution",gcd=g)
        step = m//g
        first = (b//g * pow(a//g,-1,step))%step if step>1 else 0
        return dict(ok,first=first,step=step,count=g,
                    solutions_preview=[first+i*step for i in range(min(g,32))])
    if op == "diophantine":
        exact_keys(args,("op","a","b","c"))
        a,b,c = (integer(args,k) for k in ("a","b","c"))
        g,x,y = extended_gcd(a,b)
        if not g:
            return dict(ok,status="all_pairs" if not c else "no_solution",gcd=0)
        if c%g:
            return dict(ok,status="no_solution",gcd=g)
        return dict(ok,x0=x*(c//g),y0=y*(c//g),step_x=b//g,step_y=-a//g,
                    identity="x=x0+step_x*t, y=y0+step_y*t")
    if op == "crt":
        exact_keys(args,("op","congruences"))
        rows = args["congruences"]
        if not isinstance(rows,list) or not 1<=len(rows)<=64:
            raise ValueError("CRT needs 1..64 pairs")
        validated = []
        for row in rows:
            if not isinstance(row,list) or len(row)!=2:
                raise ValueError("CRT pair must be [residue, modulus]")
            r = integer({"r":row[0]},"r")
            m = integer({"m":row[1]},"m",1)
            validated.append((r,m))
        value,combined = 0,1
        for r,m in validated:
            g = gcd(combined,m)
            if (r-value)%g:
                return dict(ok,status="no_solution",conflict_gcd=g)
            step = m//g
            t = ((r-value)//g*pow(combined//g,-1,step))%step if step>1 else 0
            combined_new = combined*step
            if combined_new.bit_length()>MAX_BITS:
                raise ValueError("combined CRT modulus exceeds 4096 bits")
            value = (value+combined*t)%combined_new
            combined = combined_new
        return dict(ok,result=value,modulus=combined)
    if op == "is_prime":
        exact_keys(args,("op","n"))
        return dict(ok,result=is_prime_64(integer(args,"n",0,2**64-1)))
    if op == "factorize":
        exact_keys(args,("op","n"))
        n = integer(args,"n",-MAX_FACTOR,MAX_FACTOR)
        if n==0:
            raise ValueError("zero has no finite prime factorization")
        factors = [-1] if n<0 else []
        k,d = abs(n),2
        if is_prime_64(k):
            return dict(ok,n=n,factors=factors+[k])
        while d*d<=k:
            while k%d==0:
                factors.append(d)
                k//=d
            d=3 if d==2 else d+2
        if k>1:
            factors.append(k)
        return dict(ok,n=n,factors=factors)
    raise ValueError("unknown math operation")
