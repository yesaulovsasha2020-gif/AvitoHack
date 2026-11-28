"""Bounded composition and direct search for two polynomial hashes."""
import itertools
import math
import random
import time

from .generators import (MAX_ATTEMPTS, MAX_CHARS, MAX_LENGTH, _integer,
                         find_hash_collision, polynomial_hash)


def find_double_hash_collision(base1, mod1, base2, mod2,
                               alphabet="abcdefghijklmnopqrstuvwxyz", length=192,
                               budget=200_000, *, seed=0, different_first=False,
                               suffix="", method="auto"):
    """Return a distinct equal-length pair checked against BOTH hashes."""
    for name, value in (("base1", base1), ("base2", base2)):
        _integer(name, value, 0, 2**64 - 1)
    for name, value in (("mod1", mod1), ("mod2", mod2)):
        _integer(name, value, 2, 2**64)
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
    if method not in ("auto", "direct", "compose"):
        raise ValueError("method must be auto, direct or compose")

    attempts = 0
    work = 0
    deadline = time.monotonic() + 8.0
    width = length - len(suffix)
    rng = random.Random(seed)

    def hashes(s):
        return [polynomial_hash(s, base1, mod1), polynomial_hash(s, base2, mod2)]

    def checked(a, b, strategy):
        if a == b or len(a) != length or len(b) != length:
            return None
        if different_first and a[0] == b[0]:
            return None
        ha, hb = hashes(a), hashes(b)
        if ha != hb:
            return None
        return {"status": "found", "method": strategy, "attempts": attempts,
                "strings": [a,b], "hashes": [ha,hb],
                "parameters": [{"base":base1,"mod":mod1},{"base":base2,"mod":mod2}],
                "length": length, "verified_collision": True}

    def direct(limit):
        nonlocal attempts, work
        cap = min(limit, budget-attempts, max(0, MAX_CHARS-work)//length)
        if cap <= 0:
            return None
        space = 1
        for _ in range(width):
            space *= len(alphabet)
            if space > cap:
                break
        candidates = ("".join(c) for c in itertools.product(alphabet, repeat=width)) if space <= cap else (
            "".join(rng.choices(alphabet,k=width)) for _ in range(cap))
        seen = {}
        for prefix in candidates:
            if time.monotonic() >= deadline:
                break
            attempts += 1
            work += length
            s = prefix + suffix
            key = tuple(hashes(s))
            prev = seen.setdefault(key,s)
            if prev != s:
                found = checked(prev,s,"direct")
                if found is not None:
                    return found
        return None

    def compose():
        nonlocal attempts, work
        # First collide in the smaller modulus; the other hash is used
        # to distinguish and subsequently collide the resulting block sequences.
        (base,mod),(other,othermod) = sorted(((base1,mod1),(base2,mod2)),key=lambda p:p[1])
        block_length = max(2, math.ceil(math.log(mod)/math.log(len(alphabet))) + 1)
        block_length = min(block_length, width//2)
        if block_length < 1:
            return None
        blocks = width//block_length
        if blocks < 2:
            return None
        first_budget = min((budget-attempts)//2, max(0,MAX_CHARS-work)//block_length)
        if first_budget < 2 or time.monotonic() >= deadline:
            return None
        first = find_hash_collision(base,mod,alphabet,block_length,first_budget,
                                    seed=seed,different_first=different_first)
        attempts += first["attempts"]
        work += first["attempts"]*block_length
        if first["status"] != "found":
            return None
        a,b = first["strings"]
        tail = alphabet[0]*(width-blocks*block_length) + suffix
        if hashes(a) == hashes(b):
            return checked(a+alphabet[0]*(width-block_length)+suffix,
                           b+alphabet[0]*(width-block_length)+suffix,"single_block")
        # Each substitution a -> b preserves the first hash.
        # The second hash is a weighted sum of block hash differences.
        delta = (polynomial_hash(b,other,othermod)-polynomial_hash(a,other,othermod))%othermod
        step = pow(other,block_length,othermod)
        weights = [delta]
        for _ in range(1,blocks):
            weights.append(weights[-1]*step%othermod)
        weights.reverse()

        def materialize(mask):
            return "".join(b if (mask>>i)&1 else a for i in range(blocks))+tail

        cap = min(budget-attempts, max(0,MAX_CHARS-work)//blocks)
        space = 1 << blocks
        seen = {}
        for i in range(min(cap,space)):
            if time.monotonic() >= deadline:
                break
            attempts += 1
            work += blocks
            mask = i if space <= cap else rng.getrandbits(blocks)
            # If first symbols must differ, the two masks must differ at bit 0.
            key = 0
            remaining = mask
            while remaining:
                bit = remaining & -remaining
                key += weights[bit.bit_length()-1]
                remaining ^= bit
            key %= othermod
            prev = seen.setdefault(key,mask)
            if prev != mask and (not different_first or (prev^mask)&1):
                found = checked(materialize(prev),materialize(mask),"compose")
                if found is not None:
                    return found
        return None

    # If reduction of one polynomial hash gives the other, the pair is not
    # independent. Search one short prefix and append the shared tail. This
    # avoids wasting the budget on an impossible half-length block collision.
    dominant = None
    if mod1 % mod2 == 0 and base1 % mod2 == base2 % mod2:
        dominant = (base1, mod1)
    elif mod2 % mod1 == 0 and base2 % mod1 == base1 % mod1:
        dominant = (base2, mod2)
    if method == "auto" and dominant is not None:
        base, mod = dominant
        prefix = min(width, max(2, math.ceil(math.log(mod) / math.log(len(alphabet))) + 1))
        if mod & (mod-1) == 0:
            # Overflow hashes need enough room for a Thue-Morse construction.
            prefix = width
        single = find_hash_collision(base, mod, alphabet, prefix, budget,
                                     seed=seed, different_first=different_first)
        attempts = single["attempts"]
        if single["status"] == "found":
            a, b = single["strings"]
            tail = alphabet[0] * (width-prefix) + suffix
            found = checked(a+tail, b+tail, "single_hash_reduction")
            if found is not None:
                return found
        return {"status":"not_found", "attempts":attempts,
                "reason":"single_hash_search_exhausted"}

    if method == "direct":
        found = direct(budget)
    elif method == "compose":
        found = compose()
    else:
        # Short strings and small modulus products benefit from direct search.
        cheap_direct = mod1*mod2 <= max(1,budget//4)**2 or width < 24
        found = direct(max(1,budget//4)) if cheap_direct else None
        if found is None:
            found = compose()
        if found is None:
            found = direct(budget-attempts)
    if found is not None:
        return found
    return {"status":"not_found","attempts":attempts,
            "reason":"time_limit" if time.monotonic() >= deadline else "bounded_search_exhausted"}
