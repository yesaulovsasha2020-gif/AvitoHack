import unittest

from sandbox import run, run_script, check_test, check_all
from sandbox.runner import _compile


class SandboxTests(unittest.TestCase):
    def test_python(self):
        r = run("print(int(input()) * 2)", "python", "21\n")
        self.assertEqual((r["status"], r["stdout"].strip()), ("OK", "42"), r)

    def test_cpp_and_cache(self):
        code = '#include <iostream>\nint main(){int x;std::cin>>x;std::cout<<x*2;}'
        _compile.cache_clear()
        for x in (2, 3):
            r = run(code, "cpp", str(x))
            self.assertEqual((r["status"], r["stdout"]), ("OK", str(x * 2)), r)
        self.assertEqual(_compile.cache_info().hits, 1)

    def test_tle(self):
        r = run("while True: pass", "python", timeout_s=0.2)
        self.assertEqual(r["status"], "TLE", r)
        self.assertEqual(r["timeout_kind"], "cpu", r)

    def test_re_ce(self):
        self.assertEqual(run("raise ValueError()", "python")["status"], "RE")
        self.assertEqual(run("not C++", "cpp")["status"], "CE")

    def test_generator(self):
        r = run_script("print(3); print(*range(3))")
        self.assertEqual(r["stdout"], "3\n0 1 2\n")

    def test_isolation(self):
        code = "import os,socket; print(os.getuid()); print(os.path.exists('/home/grig')); print(os.path.exists('/var/run/docker.sock')); s=socket.socket(); print(s.connect_ex(('1.1.1.1',80)) != 0)"
        r = run_script(code)
        self.assertEqual(r["stdout"].split(), ["65534", "False", "False", "True"], r)

    def test_checker(self):
        p = dict(code="print(1)", language="python", reference_code="print(2)",
                 input_valid=True, comparison="tokens")
        self.assertEqual(check_test(p, "")["status"], "verified")
        self.assertEqual(check_test(dict(p, input_valid=False), "")["status"], "candidate")
        self.assertEqual(check_test(dict(p, validator=lambda _: False), "")["status"], "invalid")
        results = check_all(p, "", [dict(id="a", code="print(1)", language="python"),
                                    dict(id="b", code="print(2)", language="python")])
        self.assertEqual([results[x]["status"] for x in ("a", "b")], ["verified", "passed"])


if __name__ == "__main__":
    unittest.main()
