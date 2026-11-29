import unittest

from sandbox import Sandbox, Workspace, run, run_script, check_test, check_all, stress_test


class SandboxTests(unittest.TestCase):
    def test_python(self):
        r = run("print(int(input()) * 2)", "python", "21\n")
        self.assertEqual((r["status"], r["stdout"].strip()), ("OK", "42"), r)

    def test_jury_python_runtime(self):
        code = ("import os,sys; "
                "n=int('9'*5000); "
                "print(sys.version_info[:3],sys.executable,sys.dont_write_bytecode,"
                "sys.get_int_max_str_digits(),os.environ.get('PYTHONINTMAXSTRDIGITS'),"
                "os.environ.get('LANG'),len(str(n)),sys.flags.isolated)")
        r = run(code, "python", timeout_s=2)
        self.assertEqual(r["status"], "OK", r)
        self.assertEqual(r["stdout"].strip(),
                         "(3, 12, 3) /usr/bin/python3 True 0 0 C.UTF-8 5000 0", r)

    def test_jury_cpp17_runtime(self):
        code = '#include <iostream>\nint main(int argc,char**){std::cout<<__cplusplus<<" "<<argc;}'
        r = run(code, "cpp", timeout_s=2)
        self.assertEqual((r["status"], r["stdout"]), ("OK", "201703 1"), r)

    def test_cpp_and_cache(self):
        code = '#include <iostream>\nint main(){int x;std::cin>>x;std::cout<<x*2;}'
        with Sandbox() as pool:
            for x in (2, 3):
                r = pool.run(code, "cpp", str(x))
                self.assertEqual((r["status"], r["stdout"]), ("OK", str(x * 2)), r)
                self.assertEqual(r["compile_cache_hit"], x == 3)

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

    def test_reuse_and_cleanup(self):
        with Sandbox(workers=2) as pool:
            a = pool.run_script("open('marker','w').write('x'); print(open('/proc/sys/kernel/hostname').read())")
            b = pool.run_script("import os; print(os.path.exists('marker')); print(open('/proc/sys/kernel/hostname').read())")
            self.assertEqual(a["status"], "OK", a)
            self.assertEqual(b["stdout"].split(), ["False", a["stdout"].strip()], b)
            self.assertEqual(len(pool._idle), 1)
            r = pool.run_script("import os,time; p=os.fork(); (os.setsid(),time.sleep(20)) if p==0 else None")
            self.assertEqual(r["status"], "OK", r)
            r = pool.run_script("import os; print(len([p for p in os.listdir('/proc') if p.isdigit()]))")
            self.assertEqual(r["stdout"].strip(), "2", r)
            results = pool.run_many([dict(code="import time; time.sleep(.2); print(open('/proc/sys/kernel/hostname').read())", language="python")] * 2)
            self.assertTrue(all(r["status"] == "OK" for r in results), results)
            self.assertEqual(len({r["stdout"] for r in results}), 2)

    def test_workspace(self):
        with Workspace() as ws:
            r = ws.run_script("open('data.txt','w').write('42')")
            self.assertEqual(r["status"], "OK", r)
            r = ws.run_script("print(open('data.txt').read())")
            self.assertEqual(r["stdout"], "42\n", r)
            self.assertEqual(ws.run("print(1)", "python")["status"], "ERROR")
            self.assertEqual(run_script("import os; print(os.path.exists('data.txt'))")["stdout"], "False\n")
        with Workspace() as ws:
            self.assertEqual(ws.run_script("import os; print(os.path.exists('data.txt'))")["stdout"], "False\n")

    def test_parallel_checker_and_stress(self):
        p = dict(code="print(int(input())+1)", language="python",
                 reference_code="print(int(input()))", input_valid=True, comparison="tokens")
        solutions = [dict(id="a", code=p["code"], language="python"),
                     dict(id="b", code=p["reference_code"], language="python")]
        r = check_all(p, "42", solutions, workers=2)
        self.assertEqual([r[k]["status"] for k in ("a", "b")], ["verified", "passed"], r)
        r = stress_test(p, [["1", "2"], ["2", "3"]], workers=2, stop_on_first=False)
        self.assertEqual(r["tests_checked"], 3)
        self.assertEqual(r["status"], "verified")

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
