"""Only fixed, trusted fixture programs are executed directly in unit tests."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

from coverage_engine import collect, CoverageTracker
from coverage_engine.harness import parse_gcov

PYTHON_FIXTURE = "x = int(input())\nif x > 0:\n    print(x)\nelse:\n    print(-x)\n"
CPP_FIXTURE = "#include <cstdio>\nint main(){\n int x; scanf(\"%d\", &x);\n if(x>0) puts(\"yes\");\n else puts(\"no\");\n}\n"

def trusted_fixture_runner(script, stdin, **kwargs):
    # This runner is ONLY for the fixed test constants above. No production fallback.
    req = json.loads(stdin)
    if req["code"] not in (PYTHON_FIXTURE, CPP_FIXTURE):
        raise AssertionError("Only trusted fixture code allowed")
    path = Path(__file__).with_name("harness.py")
    p = subprocess.run([sys.executable,str(path)],input=stdin,text=True,capture_output=True,timeout=30)
    return {"status":"OK" if p.returncode==0 else "ERROR","stdout":p.stdout}


class CoverageTests(unittest.TestCase):
    def test_python_branches_and_accumulation(self):
        report=collect(PYTHON_FIXTURE,"python",["5\n","-5\n"],runner=trusted_fixture_runner)
        self.assertEqual(report["status"],"ok")
        t=CoverageTracker(PYTHON_FIXTURE,"python")
        self.assertEqual(t.update(report["runs"][0]),{"new_lines":3,"new_branches":1})
        self.assertEqual(t.feedback()["missing_lines"],[5])
        self.assertEqual(t.feedback()["missing_branches"][0]["line"],2)
        self.assertEqual(t.update(report["runs"][1])["new_branches"],1)
        self.assertEqual(t.feedback()["branches_hit"],2)
        self.assertEqual(t.feedback()["missing_branches"],[])
        self.assertEqual(t.update(report["runs"][1])["new_lines"],0)

    def test_gcov_parser_filters_headers_and_exception_edges(self):
        r=parse_gcov({"files":[{"file":"main.cpp","lines":[{"line_number":2,"count":3,
            "branches":[{"count":3},{"count":0},{"count":0,"throw":True}]},
            {"line_number":3,"count":0}]},{"file":"header.h","lines":[{"line_number":9,"count":1}]}]})
        self.assertEqual(r["lines"],[2,3])
        self.assertEqual(r["hit_lines"],[2])
        self.assertEqual([b["hit"] for b in r["branches"]],[True,False])

    def test_cpp_fixture_on_gnu_gcc(self):
        if not shutil.which("g++") or not shutil.which("gcov"):
            self.skipTest("GNU GCC/gcov not available")
        version=subprocess.run(["gcov","--version"],capture_output=True,text=True).stdout
        if "Free Software Foundation" not in version:
            self.skipTest("GNU gcov JSON not available")
        report=collect(CPP_FIXTURE,"cpp",["5\n","-5\n"],runner=trusted_fixture_runner)
        self.assertEqual(report["status"],"ok")
        t=CoverageTracker(CPP_FIXTURE,"cpp")
        self.assertGreater(t.update(report["runs"][0])["new_branches"],0)
        self.assertGreater(t.update(report["runs"][1])["new_branches"],0)
        self.assertEqual(t.feedback()["missing_branches"],[])

    def test_unavailable_never_invents_coverage(self):
        r=collect(PYTHON_FIXTURE,"python",["5"],runner=lambda *a,**k:{"status":"TLE"})
        self.assertEqual(r["status"],"unavailable")
        self.assertEqual(r["runs"],[])

    def test_invalid_input_limits(self):
        with self.assertRaises(ValueError):
            collect(PYTHON_FIXTURE,"python",[""]*9)

    def test_bad_report_is_discarded(self):
        r=collect(PYTHON_FIXTURE,"python",["5"],runner=lambda *a,**k:{"status":"OK","stdout":json.dumps({"status":"ok","runs":[{"status":"observed","lines":[-1,999],"hit_lines":[999],"branches":[]}]})})
        self.assertEqual(r["runs"],[{"status":"unavailable"}])

class SandboxIntegrationTest(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("AVITOHACK_TEST_COVERAGE_SANDBOX")=="1", "requires merged sandbox and Docker image")
    def test_real_sandbox(self):
        for lang,code in (("python",PYTHON_FIXTURE),("cpp",CPP_FIXTURE)):
            with self.subTest(language=lang):
                result=collect(code,lang,["5\n","-5\n"])
                self.assertEqual(result["status"],"ok",result)
                t=CoverageTracker(code,lang)
                self.assertGreater(t.update(result["runs"][0])["new_branches"],0)
                self.assertGreater(t.update(result["runs"][1])["new_branches"],0)
                self.assertEqual(t.feedback()["missing_branches"],[])

if __name__=="__main__":
    unittest.main()
