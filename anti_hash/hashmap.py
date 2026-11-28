"""Synthetic keys for a fixed identity-hash bucket model (local judge only)."""
from .number_theory import exact_keys, integer


def hashmap_attack(args):
    exact_keys(args,("bucket_count","count"),("op","residue","start_index","policy","max_key"))
    if args.get("op","integer_bucket")!="integer_bucket":
        raise ValueError("op must be integer_bucket")
    b = integer(args,"bucket_count",1,10**9)
    count = integer(args,"count",1,100000)
    residue = integer(args,"residue",0,b-1) if "residue" in args else 0
    start = integer(args,"start_index",0,2**63-1) if "start_index" in args else 0
    max_key = integer(args,"max_key",0,2**63-1) if "max_key" in args else 2**63-1
    policy = args.get("policy","modulo")
    if policy not in ("modulo","mask"):
        raise ValueError("policy must be modulo or mask")
    if policy=="mask" and b & (b-1):
        raise ValueError("mask requires power-of-two bucket_count")
    first = residue+start*b
    last = first+(count-1)*b
    if last>max_key:
        raise ValueError("keys exceed max_key")
    return {"status":"ok","op":"integer_bucket","hash_model":"identity","policy":policy,
            "bucket_count":b,"bucket":residue,"count":count,"first_key":first,"step":b,
            "last_key":last,"keys_preview":[first+i*b for i in range(min(count,32))],
            "formula":"key = first_key + i * step, 0 <= i < count",
            "assumption":"fixed bucket_count and hash(key)=key; real containers may resize or use another hash; not proof of TLE"}
