"""Bounded exact search in a finite toy polynomial rolling-hash domain."""
from itertools import product
import time
from .generators import polynomial_hash
from .number_theory import exact_keys, integer

MAX_CANDIDATES = 100000
MAX_WORK = 1000000
MAX_MATCHES = 32


def hash_preimage(args):
    exact_keys(args,("base","modulus","alphabet","target","max_length"),("min_length","max_candidates"))
    b = integer(args,"base",0,2**64-1)
    m = integer(args,"modulus",1,2**64)
    target = integer(args,"target",0,m-1)
    maximum = integer(args,"max_length",1,12)
    minimum = integer(args,"min_length",1,maximum) if "min_length" in args else 1
    budget = integer(args,"max_candidates",1,MAX_CANDIDATES) if "max_candidates" in args else 20000
    alphabet = args["alphabet"]
    if (not isinstance(alphabet,str) or not 1<=len(alphabet)<=64 or
        len(set(alphabet))!=len(alphabet) or any(not 32<=ord(c)<=126 for c in alphabet)):
        raise ValueError("alphabet must contain 1..64 distinct printable ASCII characters")
    total = sum(len(alphabet)**k for k in range(minimum,maximum+1))
    searched,work,match_count = 0,0,0
    matches=[]
    deadline = time.monotonic()+2
    reason=None
    for k in range(minimum,maximum+1):
        for chars in product(alphabet,repeat=k):
            if searched>=budget or work+k>MAX_WORK or time.monotonic()>=deadline:
                reason = "candidate_limit" if searched>=budget else "work_limit" if work+k>MAX_WORK else "time_limit"
                break
            s="".join(chars)
            searched+=1
            work+=k
            if polynomial_hash(s,b,m)==target:
                match_count+=1
                if len(matches)<MAX_MATCHES:
                    matches.append(s)
        if reason:
            break
    return {"status":"found" if matches else "not_found","op":"preimage","base":b,
            "modulus":m,"target":target,"min_length":minimum,"max_length":maximum,
            "searched":searched,"total_candidates":total,"truncated":searched<total,
            "reason":reason or "search_space_exhausted","match_count":match_count,"matches":matches,
            "matches_truncated":match_count>len(matches)}
