"""Property tests for the three new bounded mathematical tools."""
import itertools
import math
import random
import unittest
from unittest.mock import patch

from anti_hash import tool_call, polynomial_hash
from anti_hash.number_theory import is_prime_64
from anti_hash.preimage import MAX_WORK


def call(op,**args):
    return tool_call("math_operation",dict(op=op,**args))


class NumberTheoryTests(unittest.TestCase):
    def test_signed_gcd_lcm_bezout(self):
        for a,b in itertools.product(range(-15,16),repeat=2):
            g=math.gcd(a,b)
            self.assertEqual(call("gcd",a=a,b=b)["result"],g)
            self.assertEqual(call("lcm",a=a,b=b)["result"],abs(a*b)//g if g else 0)
            r=call("extended_gcd",a=a,b=b)
            self.assertEqual(r["gcd"],g)
            self.assertEqual(a*r["x"]+b*r["y"],g)

    def test_inverse_powmod_and_congruence_exhaustive(self):
        for m,a in itertools.product(range(1,16),range(-12,13)):
            r=call("inverse",a=a,modulus=m)
            expected=[i for i in range(m) if a*i%m==1%m]
            if expected:
                self.assertEqual(r["result"],expected[0])
            else:
                self.assertEqual(r["status"],"no_inverse")
            for b in range(-5,6):
                result=call("solve_congruence",a=a,b=b,modulus=m)
                expected=[i for i in range(m) if (a*i-b)%m==0]
                if not expected:
                    self.assertEqual(result["status"],"no_solution")
                else:
                    self.assertEqual([result["first"]+i*result["step"] for i in range(result["count"])],expected)
            for e in (0,1,7,40):
                self.assertEqual(call("powmod",a=a,exponent=e,modulus=m)["result"],a**e%m)

    def test_diophantine_signed_zero_and_family(self):
        for a,b,c in itertools.product(range(-4,5),repeat=3):
            r=call("diophantine",a=a,b=b,c=c)
            g=math.gcd(a,b)
            if not g:
                self.assertEqual(r["status"],"all_pairs" if not c else "no_solution")
            elif c%g:
                self.assertEqual(r["status"],"no_solution")
            else:
                self.assertEqual(r["status"],"ok")
                self.assertEqual(math.gcd(r["step_x"],r["step_y"]),1)
                for t in (-10,0,9):
                    self.assertEqual(a*(r["x0"]+r["step_x"]*t)+b*(r["y0"]+r["step_y"]*t),c)

    def test_generalized_crt(self):
        for m,n,r,s in itertools.product(range(1,8),range(1,8),range(-2,4),range(-2,4)):
            actual=call("crt",congruences=[[r,m],[s,n]])
            l=m*n//math.gcd(m,n)
            expected=[i for i in range(l) if i%m==r%m and i%n==s%n]
            if expected:
                self.assertEqual((actual["result"],actual["modulus"]),(expected[0],l))
            else:
                self.assertEqual(actual["status"],"no_solution")
        self.assertEqual(call("crt",congruences=[[2,3],[3,5],[2,7]])["result"],23)
        self.assertEqual(call("crt",congruences=[[0,2],[1,2],[1,0]])["status"],"invalid")

    def test_prime_and_factorization(self):
        def slow(n):
            return n>=2 and all(n%d for d in range(2,math.isqrt(n)+1))
        for n in range(5000):
            self.assertEqual(call("is_prime",n=n)["result"],slow(n),n)
        for n in (341550071728321,3825123056546413051,2**64-1):
            self.assertFalse(call("is_prime",n=n)["result"])
        self.assertTrue(call("is_prime",n=18446744073709551557)["result"])
        rng=random.Random(193)
        values=list(range(-150,0))+list(range(1,151))+[10**12,999983*999979,999999996989]
        values.extend(rng.randrange(1,10**12) for _ in range(30))
        for n in values:
            r=call("factorize",n=n)
            self.assertEqual(r["status"],"ok",r)
            self.assertEqual(math.prod(r["factors"]),n)
            self.assertTrue(all(is_prime_64(x) for x in r["factors"] if x!=-1))
            self.assertEqual(r["factors"],sorted(r["factors"]))
        self.assertEqual(call("factorize",n=1)["factors"],[])
        self.assertEqual(call("factorize",n=-1)["factors"],[-1])

    def test_large_bounds_and_malformed(self):
        x=2**4095
        self.assertEqual(call("gcd",a=x,b=x-1)["result"],1)
        self.assertEqual(call("lcm",a=x,b=x-1)["result"],x*(x-1))
        self.assertEqual(call("powmod",a=-x,exponent=10**12,modulus=x-1)["result"],1)
        r=call("solve_congruence",a=0,b=0,modulus=x)
        self.assertEqual((r["first"],r["step"],r["count"],len(r["solutions_preview"])),(0,1,x,32))
        for op,args in (
            ("gcd",dict(a=True,b=1)),("gcd",dict(a=2**4096,b=1)),("gcd",dict(a=1,b=1,extra=0)),
            ("inverse",dict(a=2,modulus=0)),("powmod",dict(a=1,exponent=-1,modulus=2)),
            ("powmod",dict(a=1,exponent=10**12+1,modulus=2)),("factorize",dict(n=0)),
            ("factorize",dict(n=10**12+1)),("is_prime",dict(n=2**64)),
            ("crt",dict(congruences=[])),("crt",dict(congruences=[[0,1]]*65)),
            ("crt",dict(congruences=[[1,x],[1,x-1]])),("crt",dict(congruences=[[True,3]])),
            ("diophantine",dict(a=1,b=1)),("unknown",{})):
            self.assertEqual(call(op,**args)["status"],"invalid",(op,args))
        self.assertEqual(tool_call("math_operation",[])["status"],"invalid")


class BucketTests(unittest.TestCase):
    def test_progressions_and_policy(self):
        for b in (1,2,7,16,101):
            for r in range(min(b,4)):
                for policy in ("modulo","mask"):
                    if policy=="mask" and b & (b-1):
                        continue
                    a=tool_call("hashmap_attack",dict(bucket_count=b,count=100,residue=r,start_index=3,policy=policy,max_key=20000))
                    self.assertEqual(a["status"],"ok",a)
                    keys=[a["first_key"]+i*a["step"] for i in range(a["count"])]
                    self.assertEqual(len(set(keys)),100)
                    self.assertEqual(keys[-1],a["last_key"])
                    self.assertEqual(keys[:32],a["keys_preview"])
                    self.assertTrue(all((k%b if policy=="modulo" else k&(b-1))==r for k in keys))
        self.assertEqual(tool_call("hashmap_attack",dict(bucket_count=1,count=1,start_index=2**63-1))["last_key"],2**63-1)
        self.assertEqual(len(tool_call("hashmap_attack",dict(bucket_count=100,count=100000))["keys_preview"]),32)

    def test_rejects_bad_bounds(self):
        base=dict(bucket_count=16,count=5)
        for bad in (dict(bucket_count=0),dict(bucket_count=10**9+1),dict(count=100001),
                    dict(residue=16),dict(residue=-1),dict(start_index=-1),dict(max_key=63),
                    dict(start_index=2**63-1),dict(policy="other"),dict(count=True),dict(extra=1),
                    dict(bucket_count=3,policy="mask")):
            self.assertEqual(tool_call("hashmap_attack",{**base,**bad})["status"],"invalid",bad)


class PreimageTests(unittest.TestCase):
    def test_exhaustive_matches_and_fixed_length(self):
        for b,m in itertools.product((0,1,2,31),(1,2,7,17)):
            for target in range(m):
                for minimum in (1,3):
                    a=dict(base=b,modulus=m,alphabet="abc",target=target,max_length=3,min_length=minimum)
                    r=tool_call("hash_preimage",a)
                    expected=["".join(s) for l in range(minimum,4) for s in itertools.product("abc",repeat=l)
                              if polynomial_hash("".join(s),b,m)==target]
                    self.assertEqual(r["matches"],expected[:32])
                    self.assertEqual(r["match_count"],len(expected))
                    self.assertEqual(r["matches_truncated"],len(expected)>32)
                    self.assertEqual(r["status"],"found" if expected else "not_found")
                    self.assertEqual(r["searched"],r["total_candidates"])
                    self.assertFalse(r["truncated"])

    def test_budget_and_time_distinguish_incomplete(self):
        args=dict(base=31,modulus=101,alphabet="abcd",target=100,max_length=12,max_candidates=7)
        r=tool_call("hash_preimage",args)
        self.assertEqual((r["searched"],r["truncated"],r["reason"]),(7,True,"candidate_limit"))
        with patch("anti_hash.preimage.time.monotonic",side_effect=[0,3]):
            r=tool_call("hash_preimage",args)
        self.assertEqual((r["searched"],r["truncated"],r["reason"]),(0,True,"time_limit"))
        args.update(max_candidates=100000,min_length=12)
        r=tool_call("hash_preimage",args)
        self.assertLessEqual(r["searched"]*12,MAX_WORK)
        self.assertTrue(r["truncated"])

    def test_invalid_args(self):
        base=dict(base=31,modulus=101,alphabet="abc",target=0,max_length=3)
        for bad in (dict(base=-1),dict(modulus=0),dict(modulus=2**64+1),
                    dict(alphabet="aa"),dict(alphabet=""),dict(alphabet="a\n"),
                    dict(target=101),dict(target=-1),dict(max_length=13),dict(min_length=4),
                    dict(max_candidates=100001),dict(target=True),dict(extra=1)):
            self.assertEqual(tool_call("hash_preimage",{**base,**bad})["status"],"invalid",bad)
