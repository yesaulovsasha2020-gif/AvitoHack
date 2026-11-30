"""Generate candidate stdin from a declarative validator contract.

No model calls, no validator execution, no solution execution, no judge or
scheduler access. The caller must independently validate the returned inputs.
"""
import argparse
import ast
import json
import random
from collections import defaultdict
from pathlib import Path

from . import stress_templates as stress
from .constraint_validator import validate_schema

MAX_INPUT = 4_000_000
MAX_BATCH = 8_000_000
MAX_ITEMS = 1_000_000
MAX_WIDE_INTEGER_BYTES = 32_000_000
MODES = {"random", "boundary", "structured", "stress", "exhaustive"}
PATTERNS = ("equal", "alternating", "few", "outlier", "ascending",
            "descending", "almost_sorted", "saw", "mountain", "random")


class GenerationError(ValueError):
    """The contract or requested profile cannot be constructed by this engine."""


def _value(expr, env):
    """Evaluate the validator's restricted integer expression language."""
    if type(expr) is int:
        return expr
    def visit(node):
        if isinstance(node, ast.Constant) and type(node.value) is int:
            value = node.value
        elif isinstance(node, ast.Name):
            value = env[node.id]
        elif isinstance(node, ast.UnaryOp):
            x = visit(node.operand)
            value = x if isinstance(node.op, ast.UAdd) else -x
        elif isinstance(node, ast.BinOp):
            a, b = visit(node.left), visit(node.right)
            op = node.op
            if isinstance(op, ast.Add): value = a+b
            elif isinstance(op, ast.Sub): value = a-b
            elif isinstance(op, ast.Mult): value = a*b
            elif isinstance(op, ast.FloorDiv): value = a//b
            elif isinstance(op, ast.Mod): value = a%b
            elif isinstance(op, ast.Pow) and 0 <= b <= 64: value = a**b
            else: raise GenerationError("unsupported arithmetic expression")
        else:
            raise GenerationError("unsupported arithmetic expression")
        if type(value) is not int or abs(value).bit_length() > 4096:
            raise GenerationError("arithmetic expression outside supported integer range")
        return value
    return visit(ast.parse(expr, mode="eval").body)


def _names(expr):
    if type(expr) is int:
        return set()
    return {n.id for n in ast.walk(ast.parse(expr, mode="eval")) if isinstance(n, ast.Name)}


def _direct(expr):
    return expr if isinstance(expr, str) and expr.isidentifier() else None


def _bounds(field, env):
    lo = _value(field["min"], env) if field.get("min") is not None else None
    hi = _value(field["max"], env) if field.get("max") is not None else None
    # Finite sampling windows, never extra validation restrictions.
    if lo is None:
        lo = min(-100, hi-100) if hi is not None else -100
    if hi is None:
        hi = max(100, lo+100)
    if lo > hi:
        raise GenerationError("empty integer domain")
    return lo, hi


def _pick(lo, hi, rng, mode, index, dimension=False, scale=1):
    if lo > hi:
        raise GenerationError("empty sampling domain")
    if dimension:
        if mode == "stress":
            # Use large but bounded sizes. Later retry may reduce automatic size.
            top = min(hi, max(lo, MAX_ITEMS//scale))
            options = [top, max(lo, top-1), max(lo, top//2)]
            return options[index % len(options)]
        if mode in ("random", "structured"):
            hi = min(hi, max(lo, 32//scale))
        else:
            # Boundary includes legal large sizes, not just small examples.
            hi = min(hi, max(lo, 100000//scale))
    if mode == "boundary":
        values = [lo, hi, min(hi, lo+1), max(lo, hi-1)]
        values += [v for v in stress.numbers(lo, hi) if v not in values]
        return values[index % len(values)]
    return rng.randint(lo, hi)


def _excluded_int(lo, hi, forbidden, rng, preferred=None):
    excluded = sorted({v for v in forbidden if type(v) is int and lo <= v <= hi})
    if preferred is not None and lo <= preferred <= hi and preferred not in excluded:
        return preferred
    if hi-lo+1 <= len(excluded):
        raise GenerationError("distinctness leaves no integer value")
    v = lo + rng.randrange(hi-lo+1-len(excluded))
    for blocked in excluded:
        if blocked > v:
            break
        v += 1
    return v


def _integer_array(n, lo, hi, kind, rng):
    if n == 0:
        return []
    if -(1<<63) <= lo <= hi < (1<<63):
        return stress.array(n, lo, hi, kind, rng.randrange(1<<31))
    if kind == "distinct":
        if hi-lo+1 < n:
            raise GenerationError("not enough distinct integers")
        chosen = set()
        out = []
        for j in range(hi-lo+1-n, hi-lo+1):
            t = rng.randrange(j+1)
            v = j if t in chosen else t
            chosen.add(v)
            out.append(lo+v)
        rng.shuffle(out)
        return out
    if kind == "equal":
        return [rng.randint(lo, hi)]*n
    if kind == "alternating":
        return [(lo, hi)[i%2] for i in range(n)]
    return [rng.randint(lo, hi) for _ in range(n)]


def _bounded_sum(n, lo, hi, total, rng, mode):
    if n == 0:
        if total == 0:
            return []
        raise GenerationError("nonzero sum for empty array")
    if not n*lo <= total <= n*hi:
        raise GenerationError("sum outside feasible interval")
    out = []
    remaining = total
    for i in range(n):
        k = n-i-1
        a, b = max(lo, remaining-k*hi), min(hi, remaining-k*lo)
        v = (a if i%2 == 0 else b) if mode in ("boundary", "structured") else rng.randint(a, b)
        out.append(v)
        remaining -= v
    return out


def _word_domain(f, env, n, byte_cap):
    alphabet = "".join(dict.fromkeys(f.get("alphabet", "abcdefghijklmnopqrstuvwxyz")))
    alphabet = "".join(c for c in alphabet if not c.isspace())
    lo = max(1, _value(f.get("min_length", 1) if f.get("min_length") is not None else 1, env))
    enum = f.get("enum")
    default_hi = max([lo,32]+[len(w) for w in enum]) if enum is not None else max(lo,32)
    hi = _value(f["max_length"], env) if f.get("max_length") is not None else default_hi
    per = byte_cap//max(n,1)
    if enum is not None:
        allowed = set(alphabet) if "alphabet" in f else None
        enum = list(dict.fromkeys(w for w in enum if lo <= len(w) <= hi
                   and len(w.encode("utf-8"))<=per
                   and (allowed is None or all(c in allowed for c in w))))
        if n and not enum:
            raise GenerationError("empty word enum after length/alphabet/byte constraints")
    else:
        if n and not alphabet:
            raise GenerationError("empty word alphabet")
        unit=max((len(c.encode("utf-8")) for c in alphabet),default=1)
        hi=min(hi,per//unit)
    if n and lo > hi:
        raise GenerationError("word length cannot fit generation byte budget")
    return lo, hi, alphabet, enum

def _words(f, env, n, rng, mode, index, unique, byte_cap):
    if not n:
        return []
    lo, hi, alphabet, enum = _word_domain(f, env, n, byte_cap)
    if enum is not None:
        if unique:
            if len(enum)<n:
                raise GenerationError("not enough distinct words in enum")
            return rng.sample(enum,n)
        return [enum[(index+i)%len(enum)] if mode!="random" else rng.choice(enum)
                for i in range(n)]
    length = _pick(lo, hi, rng, "boundary" if mode=="stress" else mode, index)
    if mode=="stress":
        length=hi
    elif mode in ("random","structured"):
        length=min(length,max(lo,32))
    if unique:
        if len(alphabet)==1:
            if hi-lo+1<n or n*(2*lo+n-1)//2*len(alphabet.encode("utf-8"))>byte_cap:
                raise GenerationError("not enough distinct unary words within byte budget")
            return [alphabet*length for length in range(lo,lo+n)]
        digits, capacity = 0, 1
        while capacity<n:
            capacity*=len(alphabet)
            digits+=1
        length=max(length,digits)
        if length>hi or n*length*max(len(c.encode("utf-8")) for c in alphabet)>byte_cap:
            raise GenerationError("not enough distinct words within byte budget")
        if all(33<=ord(c)<=126 for c in alphabet) and len(alphabet)<=95:
            return stress.prefix_strings(n,length,common=length-digits,alphabet=alphabet,
                                         seed=rng.randrange(1<<31))
        result=[]
        for i in range(n):
            suffix=[]
            for _ in range(digits):
                i,j=divmod(i,len(alphabet))
                suffix.append(alphabet[j])
            result.append(alphabet[0]*(length-digits)+"".join(reversed(suffix)))
        rng.shuffle(result)
        return result
    if mode=="structured":
        return [(alphabet[i%len(alphabet)]*length) for i in range(n)]
    return ["".join(rng.choices(alphabet,k=length)) for _ in range(n)]


def _decimal_tokens(f, env, n, rng, mode, index, byte_cap):
    if not n:
        return []
    per = byte_cap//n
    cap = min(_value(f["max_digits"],env), per,MAX_ITEMS)
    if cap<1:
        raise GenerationError("decimal tokens cannot fit generation byte budget")
    out=[]
    kinds=("nines","power_of_ten","alternating","random")
    for i in range(n):
        negative=(index+i)%4==1 and per>=2
        upper=min(cap,per-int(negative))
        length=upper if mode=="stress" else _pick(1,upper if mode=="boundary" else min(upper,32),rng,mode,index+i)
        token=stress.decimal_string(length,kinds[(index+i)%4] if mode!="random" else "random",rng.randrange(1<<31))
        if mode in ("boundary","structured") and (index+i)%5==0:
            token="0"
        elif negative:
            token="-"+token
        out.append(token)
    return out


def _perimeter_points(n,lo,hi,rng):
    """Construct distinct points in cyclic square-boundary order, not a validator."""
    if n==0:
        return []
    if n==1:
        return [(rng.randint(lo,hi),rng.randint(lo,hi))]
    if hi<=lo:
        raise GenerationError("polygon profile needs a nontrivial coordinate domain")
    if n==2:
        x=rng.randint(lo,hi-1); y=rng.randint(lo,hi)
        return [(x,y),(x+1,y)]
    needed=max(1,(n+3)//4)
    if hi-lo<needed:
        raise GenerationError("polygon perimeter cannot fit requested vertex count")
    span=rng.randint(needed,min(hi-lo,max(needed,10000)))
    x=rng.randint(lo,hi-span); y=rng.randint(lo,hi-span)
    ranks=[0,span,2*span,3*span]
    if n==3:
        ranks.pop(rng.randrange(4))
    elif n>4:
        for rank in rng.sample(range(4*(span-1)),n-4):
            side,pos=divmod(rank,span-1)
            ranks.append(side*span+pos+1)
        ranks.sort()
    points=[]
    for rank in ranks:
        side,pos=divmod(rank,span)
        points.append(((x+pos,y),(x+span,y+pos),(x+span-pos,y+span),(x,y+span-pos))[side])
    start=rng.randrange(len(points))
    points=points[start:]+points[:start]
    if rng.randrange(2): points.reverse()
    return points

def _tournament(n, rng, mode, index):
    # Construct scores from actual match outcomes, not from a guessed total.
    if n==0:
        return []
    pattern=index%3 if mode!="random" else 2
    if pattern==0:
        return [n-1]*n
    if pattern==1:
        out=[2*i for i in range(n)]
        rng.shuffle(out)
        return out
    if n>1000:
        # A randomly relabelled dominance ordering is still a valid tournament.
        out=[2*i for i in range(n)]
        rng.shuffle(out)
        return out
    out=[0]*n
    for i in range(n):
        for j in range(i):
            p=rng.randrange(3)
            out[i]+=p
            out[j]+=2-p
    return out


def _contract_spec(contract):
    if not isinstance(contract,dict):
        raise GenerationError("contract must be an object")
    if contract.get("status") in ("unverified","independent_test_failed"):
        raise GenerationError("unverified contract is not eligible for automatic generation")
    spec={key:contract.get(key,[]) for key in ("blocks","rules","unsupported")}
    validate_schema(spec)
    if spec["unsupported"]:
        raise GenerationError("contract has unsupported requirements: "+"; ".join(spec["unsupported"])[:400])
    return spec


class _Builder:
    def __init__(self,spec,rng,mode,index,size,scale,byte_cap,family):
        self.spec=spec
        self.rng=rng
        self.mode=mode
        self.index=index
        self.size=size
        self.scale=scale
        self.byte_cap=byte_cap
        self.family=family
        self.scalar_bytes=0
        self.env={}
        self.fields={}
        self.layout=[]
        self.dimensions=set()
        self.graphs=[]
        self.rules=defaultdict(list)
        self.diff=defaultdict(list)
        self.graph_fields=set()
        self.primary=None
        self.items=0
        self.graph_count={}
        direct_dims=set()
        order=[]
        for block in spec["blocks"]:
            repeat=block.get("repeat",1)
            self.dimensions.update(_names(repeat))
            if _direct(repeat): direct_dims.add(repeat)
            for f in block["fields"]:
                name=f["name"]
                order.append(name)
                count=f.get("count",1)
                self.dimensions.update(_names(count))
                if _direct(count): direct_dims.add(count)
                self.fields[name]=(f,block)
        for rule in spec["rules"]:
            op=rule["op"]
            if op=="different":
                if rule["a"]==rule["b"]: raise GenerationError("self distinctness is impossible")
                self.diff[rule["a"]].append(rule["b"])
                self.diff[rule["b"]].append(rule["a"])
            elif op=="connected_undirected":
                n,u,v=rule["n"],rule["u"],rule["v"]
                if u==v or {u,v}&self.graph_fields:
                    raise GenerationError("overlapping graph predicates")
                self.graph_fields.update((u,v))
                self.graphs.append((n,u,v))
                self.dimensions.add(n)
                direct_dims.add(n)
                fu,bu=self.fields[u]
                fv,bv=self.fields[v]
                if bu is bv and fu.get("count",1)==fv.get("count",1):
                    expr=bu.get("repeat",1)
                    if expr==1: expr=fu.get("count",1)
                    elif fu.get("count",1)!=1: expr=None
                    if _direct(expr):
                        self.graph_count[expr]=n
            elif op!="input_bytes_max":
                self.rules[rule["field"]].append(rule)
        self.direct_dims=direct_dims
        self.primary=next((x for x in order if x in direct_dims),None)
        if size is not None and self.primary is None:
            raise GenerationError("explicit size requires a direct scalar dimension")

    def scalar(self,f):
        name=f["name"]
        forbidden=[self.env[x] for x in self.diff[name] if x in self.env]
        if f["kind"]=="int":
            lo,hi=_bounds(f,self.env)
            if name in self.direct_dims:
                lo=max(0,lo)
                hi=min(hi,MAX_ITEMS,self.byte_cap)
            if name in self.graph_count:
                n=self.env.get(self.graph_count[name])
                if type(n) is int:
                    lo=max(lo,n-1)
            if self.size is not None and name==self.primary:
                if not lo<=self.size<=hi or self.size in forbidden:
                    raise GenerationError("explicit size is outside feasible scalar domain")
                return self.size
            preferred=_pick(lo,hi,self.rng,self.mode,self.index+len(self.env)*3,name in self.dimensions,self.scale)
            return _excluded_int(lo,hi,forbidden,self.rng,preferred)
        if f["kind"]=="decimal":
            return _decimal_tokens(f,self.env,1,self.rng,self.mode,self.index,self.byte_cap-self.scalar_bytes)[0]
        lo,hi,alphabet,enum=_word_domain(f,self.env,1,self.byte_cap-self.scalar_bytes)
        if enum is not None:
            options=[x for x in enum if x not in forbidden]
            if not options: raise GenerationError("distinctness leaves no word")
            return self.rng.choice(options)
        for i in range(12):
            word=_words(f,self.env,1,self.rng,self.mode,self.index+i,False,self.byte_cap-self.scalar_bytes)[0]
            if word not in forbidden: return word
        raise GenerationError("could not construct distinct scalar word")

    def plan(self):
        for block in self.spec["blocks"]:
            repeat_expr=block.get("repeat",1)
            repeat=_value(repeat_expr,self.env)
            if not 0<=repeat<=MAX_ITEMS:
                raise GenerationError("row count outside generation resource limits")
            shapes=[]
            for f in block["fields"]:
                name=f["name"]
                count_expr=f.get("count",1)
                count=_value(count_expr,self.env)
                n=repeat*count
                if count<0 or n>MAX_ITEMS or self.items+n>MAX_ITEMS:
                    raise GenerationError("token count outside generation resource limits")
                self.items+=n
                scalar=repeat_expr==1 and count_expr==1
                shapes.append((name,count,scalar))
                if scalar:
                    self.env[name]=self.scalar(f)
                    self.scalar_bytes+=len(str(self.env[name]).encode("utf-8"))
                    if self.scalar_bytes>self.byte_cap:
                        raise GenerationError("scalar fields exceed byte budget")
            self.layout.append((repeat,shapes))
        if sum(r for r,_ in self.layout)>MAX_ITEMS:
            raise GenerationError("too many rows")
        self.shapes={name:repeat*count for repeat,fields in self.layout
                     for name,count,scalar in fields if not scalar}
        # Account for row separators before allocating any arrays. Reserve
        # at least one byte per token still to be generated.
        overhead=sum(repeat*max(1,sum(count for _,count,_ in fields)) for repeat,fields in self.layout)
        self.token_bytes_left=self.byte_cap-overhead-self.scalar_bytes
        self.remaining_tokens=sum(self.shapes.values())
        if self.token_bytes_left<self.remaining_tokens:
            raise GenerationError("minimum input layout exceeds byte budget")

    def available(self,n):
        return self.token_bytes_left-(self.remaining_tokens-n)

    def store(self,name,values):
        n=self.shapes[name]
        if len(values)!=n:
            raise GenerationError("constructor returned wrong number of tokens")
        used=sum(len(str(v).encode("utf-8")) for v in values)
        if used>self.available(n):
            raise GenerationError("generated fields exceed byte budget")
        self.env[name]=values
        self.token_bytes_left-=used
        self.remaining_tokens-=n

    def geometry(self):
        # This is an optional generation family, not a constraint inferred
        # from the existence of two columns. No task IDs or names are used.
        candidates=[]
        for block in self.spec["blocks"]:
            fs=block["fields"]
            if len(fs)!=2 or block.get("repeat",1)==1:
                continue
            if any(f["kind"]!="int" or f.get("count",1)!=1 for f in fs):
                continue
            u,v=(f["name"] for f in fs)
            if any(x in self.env or self.rules[x] or self.diff[x] for x in (u,v)):
                continue
            lo,hi=_bounds(fs[0],self.env)
            if (lo,hi)!=_bounds(fs[1],self.env):
                continue
            if not -(1<<63)<=lo<=hi<(1<<63):
                continue
            candidates.append((u,v,lo,hi))
        if self.family=="polygon" and len(candidates)!=1:
            raise GenerationError("polygon family requires one unambiguous repeated integer pair")
        for u,v,lo,hi in candidates:
            n=self.shapes[u]
            if not n:
                if self.family=="polygon":
                    self.store(u,[]);self.store(v,[])
                continue
            if self.family=="polygon":
                points=_perimeter_points(n,lo,hi,self.rng)
            elif self.mode=="structured":
                kind=("perimeter","distinct","diagonal","perimeter","corners",
                      "collinear","perimeter","equal","random")[self.index%9]
                if kind=="perimeter" and hi-lo>=max(1,(n+3)//4):
                    points=_perimeter_points(n,lo,hi,self.rng)
                else:
                    if kind=="perimeter" or (kind=="distinct" and n>(hi-lo+1)**2):
                        kind="random"
                    points=stress.points(n,lo,hi,kind,self.rng.randrange(1<<31))
            else:
                continue
            self.store(u,[x for x,y in points])
            self.store(v,[y for x,y in points])

    def graph(self,n_name,u,v):
        n=self.env[n_name]
        m=self.shapes[u]
        if self.shapes[v]!=m or not 1<=n<=100000 or m<n-1:
            raise GenerationError("infeasible connected graph dimensions")
        if self.rules[u] or self.rules[v]:
            raise GenerationError("additional per-column graph predicates unsupported")
        if any(other!=v for other in self.diff[u]) or any(other!=u for other in self.diff[v]):
            raise GenerationError("additional graph endpoint distinctness unsupported")
        for field in (u,v):
            lo,hi=_bounds(self.fields[field][0],self.env)
            if lo>1 or hi<n:
                raise GenerationError("graph endpoint domain does not contain 1..n")
        if not m:
            self.store(u,[]);self.store(v,[])
            return
        if n==1:
            if v in self.diff[u]: raise GenerationError("loop-free graph with one vertex and positive edge count")
            self.store(u,[1]*m);self.store(v,[1]*m)
            return
        family=("path","star","tree")[self.index%3]
        if m==n-1:
            edges=stress.graphs(n,family,seed=self.rng.randrange(1<<31))
        elif m<=n*(n-1)//2 and self.index%3!=0:
            edges=stress.edges(n,m,"connected",self.rng.randrange(1<<31))
        else:
            # The declarative connected_undirected operation permits multiedges.
            edges=stress.graphs(n,family,seed=self.rng.randrange(1<<31))
            base=tuple(edges)
            while len(edges)<m:
                edges.append(self.rng.choice(base))
        self.rng.shuffle(edges)
        self.store(u,[a for a,b in edges])
        self.store(v,[b for a,b in edges])

    def array(self,name):
        f,_=self.fields[name]
        n=self.shapes[name]
        rules=self.rules[name]
        ops={r["op"] for r in rules}
        unique="unique" in ops
        coupled=[self.env[other] for other in self.diff[name] if other in self.env]
        if any(not isinstance(x,list) or len(x)!=n for x in coupled):
            raise GenerationError("mismatched distinctness array dimensions")
        if coupled and (ops or f["kind"]!="int"):
            raise GenerationError("combined array distinctness constraints unsupported")
        if f["kind"]=="word":
            return _words(f,self.env,n,self.rng,self.mode,self.index,unique,self.available(n))
        if f["kind"]=="decimal":
            return _decimal_tokens(f,self.env,n,self.rng,self.mode,self.index,self.available(n))
        lo,hi=_bounds(f,self.env)
        if n*max(8,(max(abs(lo),abs(hi)).bit_length()+7)//8)>MAX_WIDE_INTEGER_BYTES:
            raise GenerationError("wide integer array allocation exceeds resource budget")
        sums={_value(r["value"],self.env) for r in rules if r["op"]=="sum_eq"}
        if len(sums)>1:
            raise GenerationError("conflicting sum constraints")
        if "tournament2" in ops:
            if unique:
                raise GenerationError("unique tournament scores not supported")
            if sums and sums!={n*(n-1)}:
                raise GenerationError("incompatible tournament sum")
            if n and (lo>0 or hi<2*(n-1)):
                if lo<=n-1<=hi:
                    values=[n-1]*n
                else:
                    raise GenerationError("restricted tournament score domain unsupported")
            else:
                values=_tournament(n,self.rng,self.mode,self.index)
        elif "nonincreasing" in ops and "nondecreasing" in ops:
            if unique and n>1: raise GenerationError("constant ordering conflicts with uniqueness")
            if sums and n:
                target=next(iter(sums))
                if target%n or not lo<=target//n<=hi:
                    raise GenerationError("constant array cannot have required sum")
                values=[target//n]*n
            elif sums and next(iter(sums))!=0:
                raise GenerationError("nonzero sum for empty array")
            else:
                values=[self.rng.randint(lo,hi)]*n
        elif sums:
            if unique:
                raise GenerationError("combined unique and sum constraints unsupported")
            values=_bounded_sum(n,lo,hi,next(iter(sums)),self.rng,self.mode)
        else:
            kind="distinct" if unique else PATTERNS[self.index%len(PATTERNS)] if self.mode in ("structured","stress") else "alternating" if self.mode=="boundary" else "random"
            values=_integer_array(n,lo,hi,kind,self.rng)
        if coupled:
            values=[_excluded_int(lo,hi,(x[i] for x in coupled),self.rng,v) for i,v in enumerate(values)]
        if "nonincreasing" in ops and "nondecreasing" in ops:
            if len(set(values))>1:
                raise GenerationError("both orderings require a constant array")
        elif "nonincreasing" in ops:
            values.sort(reverse=True)
        elif "nondecreasing" in ops:
            values.sort()
        return values

    def build(self):
        self.plan()
        for graph in self.graphs:
            self.graph(*graph)
        if self.family=="polygon" or self.mode=="structured":
            self.geometry()
        for name in self.shapes:
            if name not in self.env:
                self.store(name,self.array(name))
        # Serialization only; no validation predicate or judge is run.
        rows=[]
        total=0
        for repeat,fields in self.layout:
            for i in range(repeat):
                tokens=[]
                for name,count,scalar in fields:
                    v=self.env[name]
                    tokens.extend([str(v)] if scalar else map(str,v[i*count:(i+1)*count]))
                line=" ".join(tokens)+"\n"
                total+=len(line.encode("utf-8"))
                if total>self.byte_cap:
                    raise GenerationError("serialized input exceeds byte budget")
                rows.append(line)
        return "".join(rows)


def _exhaustive(spec, seed, count, byte_cap):
    """Exact bounded enumeration of fixed scalar integer layouts only."""
    if spec["rules"] and any(r["op"]!="input_bytes_max" for r in spec["rules"]):
        raise GenerationError("exhaustive mode supports independent scalar domains only")
    fields=[]
    layout=[]
    for block in spec["blocks"]:
        if block.get("repeat",1)!=1:
            raise GenerationError("exhaustive mode requires fixed scalar layout")
        layout.append(len(block["fields"]))
        for f in block["fields"]:
            if f["kind"]!="int" or f.get("count",1)!=1 or type(f.get("min")) is not int or type(f.get("max")) is not int:
                raise GenerationError("exhaustive mode requires finite constant integer bounds")
            lo,hi=f["min"],f["max"]
            fields.append((lo,hi))
    total=1
    for lo,hi in fields: total*=hi-lo+1
    cases=[]
    for rank in range(seed,min(total,seed+count)):
        values=[]
        for lo,hi in reversed(fields):
            rank,offset=divmod(rank,hi-lo+1)
            values.append(str(lo+offset))
        values.reverse()
        offset=0
        rows=[]
        for width in layout:
            rows.append(" ".join(values[offset:offset+width])+"\n")
            offset+=width
        text="".join(rows)
        if len(text.encode("utf-8"))<=byte_cap:
            cases.append(text)
    return cases,total


def generate_report(contract,seed,count,*,size=None,mode="random",family="auto"):
    """Return unique candidate stdin strings and generation-only diagnostics."""
    if type(seed) is not int or not 0<=seed<=2**31-1 or type(count) is not int or not 1<=count<=64:
        raise GenerationError("seed/count outside supported range")
    if not isinstance(mode,str) or mode not in MODES:
        raise GenerationError("unknown generation mode")
    if family not in ("auto","polygon"):
        raise GenerationError("unknown generation family")
    if size is not None and (type(size) is not int or not 1<=size<=MAX_ITEMS):
        raise GenerationError("size outside supported range")
    spec=_contract_spec(contract)
    cap=min([MAX_INPUT]+[r["value"] for r in spec["rules"] if r["op"]=="input_bytes_max"])
    report={"mode":mode,"family":family,"seed":seed,"requested":count,"size":size,"cases":[],
            "attempts":0,"duplicates":0,"failures":{},"validation":"not_run"}
    if mode=="exhaustive":
        if size is not None or family!="auto":
            raise GenerationError("size and family are not used in fixed-domain exhaustive mode")
        cases,total=_exhaustive(spec,seed,count,cap)
        report["domain_size"]=str(total) if total.bit_length()<4096 else "large"
        for text in cases:
            if sum(len(x.encode("utf-8")) for x in report["cases"])+len(text.encode("utf-8"))>MAX_BATCH: break
            report["cases"].append(text)
        report["attempts"]=len(cases)
        report["bytes"]=sum(len(x.encode("utf-8")) for x in report["cases"])
        report["generated"]=len(report["cases"])
        return report
    rng=random.Random(seed)
    seen=set()
    used=0
    failure_streak=0
    stalled=0
    # Bounded construction retries; failures are not validator rejections.
    for attempt in range(min(256,count*4+8)):
        if len(report["cases"])>=count or used>=MAX_BATCH or stalled>=20:
            break
        report["attempts"]+=1
        remaining=min(cap,MAX_BATCH-used)
        # Alternate sizes and patterns; after infeasible automatic attempts,
        # reduce only the internal size window, never an explicit size request.
        scale=1 if size is not None else 1 << min(7,failure_streak//2)
        try:
            case=_Builder(spec,rng,mode,seed+attempt,size,scale,remaining,family).build()
        except (ValueError,TypeError,KeyError,ArithmeticError,OverflowError) as exc:
            reason=str(exc)[:160] or type(exc).__name__
            report["failures"][reason]=report["failures"].get(reason,0)+1
            failure_streak+=1
            stalled+=1
            continue
        failure_streak=0
        if case in seen:
            report["duplicates"]+=1
            stalled+=1
            continue
        stalled=0
        seen.add(case)
        report["cases"].append(case)
        used+=len(case.encode("utf-8"))
    report["bytes"]=used
    report["generated"]=len(report["cases"])
    return report


def generate(contract,seed,count,*,size=None,mode="random",family="auto"):
    """Generation only, same seed/count/size/mode vocabulary as existing tools."""
    return generate_report(contract,seed,count,size=size,mode=mode,family=family)["cases"]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("contract",type=Path)
    parser.add_argument("--seed",type=int,default=0)
    parser.add_argument("--count",type=int,default=16)
    parser.add_argument("--size",type=int)
    parser.add_argument("--mode",choices=sorted(MODES),default="random")
    parser.add_argument("--family",choices=("auto","polygon"),default="auto")
    parser.add_argument("--out",type=Path,help="write JSON report instead of stdout")
    args=parser.parse_args()
    try:
        report=generate_report(json.loads(args.contract.read_text(encoding="utf-8")),
                               args.seed,args.count,size=args.size,mode=args.mode,family=args.family)
    except (OSError,ValueError,TypeError,KeyError) as exc:
        parser.error(str(exc))
    content=json.dumps(report,ensure_ascii=False,indent=2)+"\n"
    if args.out:
        args.out.write_text(content,encoding="utf-8")
    else:
        print(content,end="")


if __name__=="__main__":
    main()
