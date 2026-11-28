"""Bounded generators for local competitive-programming countertest candidates."""
import itertools
import random
import time

MAX_ATTEMPTS = 200_000
MAX_LENGTH = 4096
MAX_CHARS = 8_000_000


def polynomial_hash(text, base, mod):
    value = 0
    for ch in text:
        value = (value * base + ord(ch)) % mod
    return value


def _integer(name, value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} must be an integer in {low}..{high}")


def find_hash_collision(base, mod, alphabet="abcdefghijklmnopqrstuvwxyz", length=8,
                        budget=100_000, *, seed=0, different_first=False,
                        suffix="", method="auto"):
    """Find distinct equal-length strings; length includes suffix.
    Never returns a pair without recomputing both hash values.
    """
    _integer("base", base, 0, 2**64 - 1)
    _integer("mod", mod, 2, 2**64)
    _integer("length", length, 1, MAX_LENGTH)
    _integer("budget", budget, 1, MAX_ATTEMPTS)
    _integer("seed", seed, 0, 2**64 - 1)
    if (not isinstance(alphabet, str) or not 2 <= len(alphabet) <= 95
            or len(set(alphabet)) != len(alphabet)
            or any(not 32 <= ord(ch) <= 126 for ch in alphabet)):
        raise ValueError("alphabet must contain 2..95 distinct printable ASCII characters")
    if (not isinstance(suffix, str) or len(suffix) >= length
            or any(ch not in alphabet for ch in suffix)):
        raise ValueError("suffix must use alphabet and be shorter than length")
    if type(different_first) is not bool:
        raise ValueError("different_first must be a boolean")
    if method not in ("auto", "birthday", "thue_morse"):
        raise ValueError("method must be auto, birthday or thue_morse")
    width = length - len(suffix)
    attempts = 0

    def result(a, b, strategy):
        if a == b or len(a) != length or len(b) != length:
            return None
        if different_first and a[0] == b[0]:
            return None
        ha, hb = polynomial_hash(a, base, mod), polynomial_hash(b, base, mod)
        if ha != hb:
            return None
        return {"status": "found", "method": strategy, "attempts": attempts,
                "strings": [a, b], "hashes": [ha, hb],
                "base": base, "mod": mod, "length": length,
                "verified_collision": True}

    # For arithmetic modulo 2^k, try complementary Thue-Morse blocks,
    # verifying the actual chosen base rather than assuming success.
    if method in ("auto", "thue_morse") and mod & (mod - 1) == 0:
        a, b = alphabet[:2]
        s, t = a, b
        while len(s) <= width and attempts < budget:
            attempts += 1
            tail = a * (width - len(s)) + suffix
            found = result(s + tail, t + tail, "thue_morse")
            if found is not None:
                return found
            s, t = s + t, t + s
    if method == "thue_morse":
        return {"status": "not_found", "attempts": attempts, "reason": "no fitting verified Thue-Morse pair"}

    # Bound stored characters and the number of hash computations.
    cap = min(budget - attempts, MAX_CHARS // length)
    if cap <= 0:
        return {"status": "not_found", "attempts": attempts, "reason": "budget_exhausted"}
    space = 1
    for _ in range(width):
        space *= len(alphabet)
        if space > cap:
            break
    rng = random.Random(seed)
    if space <= cap:
        candidates = ("".join(chars) for chars in itertools.product(alphabet, repeat=width))
    else:
        candidates = ("".join(rng.choices(alphabet, k=width)) for _ in range(cap))
    seen = {}
    deadline = time.monotonic() + 4.0
    reason = "budget_exhausted"
    for prefix in candidates:
        if time.monotonic() >= deadline:
            reason = "time_limit"
            break
        attempts += 1
        s = prefix + suffix
        key = polynomial_hash(s, base, mod)
        previous = seen.get(key)
        if previous is None:
            seen[key] = s
        elif previous != s and (not different_first or previous[0] != s[0]):
            found = result(previous, s, "birthday")
            if found is not None:
                return found
    else:
        if space <= cap:
            reason = "search_space_exhausted"
    return {"status": "not_found", "attempts": attempts, "reason": reason}


def aggregate_examples(low=0, high=100):
    """Equal sum / XOR, distinct multisets, in a caller-supplied integer range."""
    _integer("low", low, -(2**63), 2**63 - 1)
    _integer("high", high, low, 2**63 - 1)
    result = []
    if high - low >= 2:
        a, b = [low, low + 2], [low + 1, low + 1]
        result.append({"method": "sum", "arrays": [a, b], "values": [sum(a), sum(b)]})
    if high > low:
        a, b = [low, low], [high, high]
        result.append({"method": "xor", "arrays": [a, b], "values": [a[0]^a[1], b[0]^b[1]]})
    return result
