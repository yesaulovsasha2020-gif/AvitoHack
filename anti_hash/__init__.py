"""Standalone advisory math tools for the contest agent."""
from .detector import detect
from .double_hash import find_double_hash_collision
from .generators import find_hash_collision, polynomial_hash, aggregate_examples

TOOLS = {
    "find_hash_collision": 'Find equal-length distinct strings for h=(base*h+ord(c))%mod. Args: {"base":31,"mod":1000000007,"alphabet":"abcdefghijklmnopqrstuvwxyz","length":8,"budget":100000}; optional seed, different_first, suffix, method. Candidate pair only; validate input and judge separately.',
    "find_double_hash_collision": 'Find distinct equal-length strings colliding in BOTH polynomial hashes. Args: {"base1":31,"mod1":1000000007,"base2":37,"mod2":1000000009,"length":192,"budget":200000}; optional alphabet, seed, different_first, suffix, method (auto/direct/compose). Use only if both hashes and input length fit the target. Candidate fragments only.',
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
        if name == "aggregate_examples":
            return {"status": "ok", "examples": aggregate_examples(**args)}
        return {"status": "invalid", "reason": "unknown anti-hash tool"}
    except (ValueError, TypeError) as exc:
        return {"status": "invalid", "reason": str(exc)}
