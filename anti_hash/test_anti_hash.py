import unittest
from anti_hash import find_double_hash_collision
from anti_hash import detect, find_hash_collision, aggregate_examples, tool_call


class AntiHashTests(unittest.TestCase):
    def assert_pair(self, r, base, mod, alphabet, length):
        self.assertEqual(r["status"], "found", r)
        a, b = r["strings"]
        self.assertNotEqual(a, b)
        self.assertEqual(len(a), length)
        self.assertEqual(len(b), length)
        self.assertTrue(set(a+b) <= set(alphabet))
        # Independent direct polynomial, not the generator implementation.
        values = [sum(ord(c)*pow(base, length-i-1, mod)
                      for i,c in enumerate(s)) % mod for s in (a,b)]
        self.assertEqual(values[0], values[1])
        self.assertEqual(values, r["hashes"])

    def test_fixed_small_mods(self):
        for base, mod in [(31, 101), (37, 1009), (0, 97), (1, 257)]:
            with self.subTest(base=base,mod=mod):
                r = find_hash_collision(base, mod, "abcd", 7, 10000)
                self.assert_pair(r, base, mod, "abcd", 7)

    def test_large_prime(self):
        r = find_hash_collision(911382323, 1000000007, length=10, budget=150000, seed=7)
        self.assert_pair(r, 911382323, 1000000007, "abcdefghijklmnopqrstuvwxyz", 10)

    def test_suffix_and_first(self):
        r = find_hash_collision(31, 101, "abc", 9, 10000, suffix="cc", different_first=True)
        self.assert_pair(r,31,101,"abc",9)
        a,b = r["strings"]
        self.assertNotEqual(a[0], b[0])
        self.assertTrue(a.endswith("cc") and b.endswith("cc"))

    def test_overflow(self):
        for base in (2, 31, 911382323, 18446744073709551615):
            r = find_hash_collision(base, 2**64, "ab", 1024, method="thue_morse")
            self.assert_pair(r,base,2**64,"ab",1024)
            self.assertEqual(r["method"],"thue_morse")

    def test_not_found(self):
        for r in (find_hash_collision(31, 1000000007, "ab", 1, 2),
                  find_hash_collision(31, 101, "ab", 8, 1)):
            self.assertEqual(r["status"],"not_found")
            self.assertNotIn("strings",r)
            self.assertLessEqual(r["attempts"],2)

    def test_invalid(self):
        for args in ({"base":True}, {"mod":1}, {"alphabet":"aa"}, {"length":0},
                     {"budget":200001}, {"suffix":"?"}, {"different_first":1},
                     {"method":"unknown"}, {"seed":-1}):
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    find_hash_collision(**dict({"base":31,"mod":101}, **args))
        self.assertEqual(tool_call("find_hash_collision", {})["status"],"invalid")

    def test_aggregate(self):
        for item in aggregate_examples(-5,5):
            a,b = item["arrays"]
            self.assertNotEqual(sorted(a), sorted(b))
            op = sum if item["method"] == "sum" else lambda x:x[0]^x[1]
            self.assertEqual(op(a),op(b))
        self.assertEqual(aggregate_examples(1,1),[])

    def test_detector(self):
        ids = {x["id"] for x in detect("uint64_t hash; unordered_map<int,int> m;")}
        self.assertTrue({"rolling_birthday","overflow_thue_morse","unordered_container"} <= ids)
        self.assertEqual(detect("int main() { return 0; }"), [])

    def assert_double_pair(self, r, params, alphabet, length):
        self.assertEqual(r["status"], "found", r)
        a,b = r["strings"]
        self.assertNotEqual(a,b)
        self.assertEqual(len(a),length)
        self.assertEqual(len(b),length)
        self.assertTrue(set(a+b) <= set(alphabet))
        values = [[sum(ord(c)*pow(base,length-i-1,mod)
                        for i,c in enumerate(s))%mod for base,mod in params]
                  for s in (a,b)]
        self.assertEqual(values[0],values[1])
        self.assertEqual(values,r["hashes"])

    def test_double_small(self):
        r=find_double_hash_collision(31,101,37,103,length=8,budget=10000)
        self.assert_double_pair(r,[(31,101),(37,103)],"abcdefghijklmnopqrstuvwxyz",8)
        self.assertLessEqual(r["attempts"],10000)

    def test_double_large_composition(self):
        r=find_double_hash_collision(31,1000000007,37,1000000009,length=160,seed=7)
        self.assert_double_pair(r,[(31,1000000007),(37,1000000009)],
                                "abcdefghijklmnopqrstuvwxyz",160)
        self.assertEqual(r["method"],"compose")
        self.assertLessEqual(r["attempts"],200000)

    def test_redundant_hashes_use_full_available_prefix(self):
        for params in ((31,1000000007,31,1000000007),
                       (31,101,31,202),(132,101,31,101)):
            r=find_double_hash_collision(*params,length=10,budget=150000,seed=7,
                                         different_first=True,suffix="ab")
            self.assert_double_pair(r,[params[:2],params[2:]],"abcdefghijklmnopqrstuvwxyz",10)
            self.assertEqual(r["method"],"single_hash_reduction")
            self.assertTrue(all(s.endswith("ab") for s in r["strings"]))
            self.assertNotEqual(r["strings"][0][0],r["strings"][1][0])
            self.assertLessEqual(r["attempts"],150000)

    def test_redundant_hash_budget_and_explicit_methods(self):
        r=find_double_hash_collision(31,1000000007,31,1000000007,
                                     alphabet="ab",length=1,budget=1)
        self.assertEqual(r["status"],"not_found")
        self.assertLessEqual(r["attempts"],1)
        r=find_double_hash_collision(31,101,31,101,length=8,method="direct")
        self.assertEqual(r["method"],"direct")
        r=find_double_hash_collision(31,2**64,31,2**64,
                                     alphabet="ab",length=1024,budget=100)
        self.assert_double_pair(r,[(31,2**64),(31,2**64)],"ab",1024)
        self.assertEqual(r["method"],"single_hash_reduction")

    def test_double_large_suffix(self):
        r=find_double_hash_collision(911382323,1000000007,972663749,1000000009,
                                     length=192,seed=7,suffix="abc",different_first=True)
        self.assert_double_pair(r,[(911382323,1000000007),(972663749,1000000009)],
                                "abcdefghijklmnopqrstuvwxyz",192)
        a,b=r["strings"]
        self.assertNotEqual(a[0],b[0])
        self.assertTrue(a.endswith("abc") and b.endswith("abc"))
        self.assertLessEqual(r["attempts"],200000)

    def test_double_detector(self):
        self.assertTrue(any(x["tool"]=="find_double_hash_collision"
                            for x in detect("int mod1, mod2;")))
        self.assertEqual(detect("std::pair<int,int> x;"),[])

    def test_double_exhaustion_and_invalid(self):
        r=find_double_hash_collision(31,1000000007,37,1000000009,
                                     alphabet="ab",length=1,budget=2)
        self.assertEqual(r["status"],"not_found")
        self.assertNotIn("strings",r)
        self.assertLessEqual(r["attempts"],2)
        for args in ({"mod2":1},{"budget":200001},{"length":0},
                     {"alphabet":"aa"},{"different_first":1},{"suffix":"?"},{"method":"bad"}):
            result=tool_call("find_double_hash_collision",
                             dict({"base1":31,"mod1":101,"base2":37,"mod2":103},**args))
            self.assertEqual(result["status"],"invalid",result)

    def test_double_adapter_and_suffix(self):
        r=tool_call("find_double_hash_collision",{"base1":31,"mod1":101,
                    "base2":37,"mod2":103,"length":10,"budget":20000,
                    "suffix":"abc","different_first":True})
        self.assert_double_pair(r,[(31,101),(37,103)],"abcdefghijklmnopqrstuvwxyz",10)
        a,b=r["strings"]
        self.assertNotEqual(a[0],b[0])
        self.assertTrue(a.endswith("abc") and b.endswith("abc"))

    def test_adapter(self):
        r=tool_call("find_hash_collision", {"base":31,"mod":101,"length":5})
        self.assertEqual(r["status"],"found")
        self.assertEqual(tool_call("unknown",{})["status"],"invalid")


if __name__ == "__main__":
    unittest.main()
