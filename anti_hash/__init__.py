"""Standalone advisory math tools for the contest agent."""
from .detector import detect
from .double_hash import find_double_hash_collision
from .generators import find_hash_collision, polynomial_hash, aggregate_examples
from .number_theory import math_operation
from .hashmap import hashmap_attack
from .preimage import hash_preimage

TOOLS = {
    "find_hash_collision": 'Find equal-length distinct strings for h=(base*h+ord(c))%mod. Args: {"base":31,"mod":1000000007,"alphabet":"abcdefghijklmnopqrstuvwxyz","length":8,"budget":100000}; optional seed, different_first, suffix, method. Candidate pair only; validate input and judge separately.',
    "find_double_hash_collision": 'Find distinct equal-length strings colliding in BOTH polynomial hashes. Args: {"base1":31,"mod1":1000000007,"base2":37,"mod2":1000000009,"length":192,"budget":200000}; optional alphabet, seed, different_first, suffix, method (auto/direct/compose). Use only if both hashes and input length fit the target. Candidate fragments only.',
    "math_operation": 'Exact bounded integers: {"op":"gcd"|"lcm"|"extended_gcd","a":12,"b":18}; powmod(a,exponent,modulus), inverse(a,modulus), solve_congruence(a,b,modulus) for ax=b mod m, diophantine(a,b,c) for ax+by=c, crt(congruences=[[residue,modulus],...]), is_prime(n<=2^64-1), factorize(|n|<=10^12). Arguments are root JSON fields. Results advisory.',
    "hashmap_attack": 'Synthetic distinct keys for FIXED identity-hash buckets: {"bucket_count":17,"count":20,"max_key":1000}; optional residue,start_index,policy modulo/mask. Returns progression, not real container behavior. Local contest inputs only; validate actual hash, resizing, constraints and judge.',
    "hash_preimage": 'Bounded finite polynomial hash h=(base*h+ord(c))%modulus: {"base":31,"modulus":101,"alphabet":"abc","target":0,"max_length":5}; optional min_length (use equal lengths for fixed length), max_candidates<=100000. At most 32 full matches, check truncated. Candidate fragments only.',
    "aggregate_examples": 'Construct equal-sum or equal-XOR distinct integer multisets. Args: {"low":0,"high":100}. Candidate fragments only.',
}


def tool_call(name, args):
    """Simple JSON adapter for a future Session registry; no target execution."""
    if not isinstance(args, dict):
        return {"status": "invalid", "reason": "args must be an object"}
    try:
        if name == "find_hash_collision":
            return find_hash_collision(**args)
        if name == "find_double_hash_collision":
            return find_double_hash_collision(**args)
        if name == "math_operation":
            return math_operation(args)
        if name == "hashmap_attack":
            return hashmap_attack(args)
        if name == "hash_preimage":
            return hash_preimage(args)
        if name == "aggregate_examples":
            return {"status": "ok", "examples": aggregate_examples(**args)}
        return {"status": "invalid", "reason": "unknown anti-hash tool"}
    except (ValueError, TypeError) as exc:
        return {"status": "invalid", "reason": str(exc)}
