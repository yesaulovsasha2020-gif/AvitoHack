import unittest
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

    def test_adapter(self):
        r=tool_call("find_hash_collision", {"base":31,"mod":101,"length":5})
        self.assertEqual(r["status"],"found")
        self.assertEqual(tool_call("unknown",{})["status"],"invalid")


if __name__ == "__main__":
    unittest.main()
