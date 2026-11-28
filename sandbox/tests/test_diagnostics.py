import unittest

from sandbox import Sandbox, run
from sandbox.diagnostics import diagnose, inspect_python


class DiagnosticsTests(unittest.TestCase):
    def test_imported_float_roots_are_advisory_and_isqrt_is_not_flagged(self):
        source='from math import sqrt as root, isqrt\nimport math as m\nx=root(81)\ny=m.sqrt(82)\nz=isqrt(82)\n'
        result=inspect_python(source)
        self.assertEqual(result['status'],'ok',result)
        self.assertTrue(result['advisory'])
        self.assertEqual([f['line'] for f in result['findings'] if f['kind']=='float_precision'],[3,4])
        self.assertNotIn('verdict',result)

    def test_ubsan_reports_zero_division_without_changing_ordinary_execution(self):
        code = '#include <iostream>\nint main(){int a,b;std::cin>>a>>b;std::cout<<a/b;}'
        report = diagnose(code, "cpp", "1 0\n")
        self.assertEqual(report["status"], "observed", report)
        self.assertTrue(report["advisory"])
        self.assertIn("division by zero", report["stderr"])
        self.assertTrue(report["findings"], report)
        self.assertNotIn("verdict", report)
        self.assertEqual(run(code, "cpp", "6 2\n")["stdout"], "3")

    def test_asan_works_with_separate_virtual_memory_policy(self):
        code = '#include <iostream>\n__attribute__((noinline,noipa)) int read_value(int *p,int i){return p[i];}\nint main(){int i;std::cin>>i;int *a=new int[2]{1,2};std::cout<<read_value(a,i);delete[] a;}'
        report = diagnose(code, "cpp", "3\n", "asan")
        self.assertEqual(report["status"], "observed", report)
        self.assertTrue(any(f["kind"]=="memory_error" for f in report["findings"]), report)
        self.assertEqual(report["findings"][0]["line"],2)

    def test_compile_cache_separates_sanitized_and_normal_binaries(self):
        code = 'int main(){return 0;}'
        with Sandbox() as pool:
            self.assertFalse(pool.run(code, "cpp")["compile_cache_hit"])
            self.assertFalse(pool.run_diagnostic(code, "cpp")["compile_cache_hit"])
            self.assertTrue(pool.run(code, "cpp")["compile_cache_hit"])
            self.assertTrue(pool.run_diagnostic(code, "cpp")["compile_cache_hit"])

    def test_python_ast_does_not_execute_source_and_runtime_has_target_line(self):
        source = 'raise RuntimeError("must not run in AST analysis")\nx=int(input())\nprint(10//x)\n'
        static = inspect_python(source)
        self.assertEqual(static["status"], "ok", static)
        self.assertEqual(static["findings"][0]["line"], 3)
        self.assertEqual(static["findings"][0]["confidence"], "static_hint")
        report = diagnose('x=int(input())\nprint(10//x)\n', "python", "0\n")
        self.assertIn("ZeroDivisionError", report["stderr"], report)
        self.assertEqual(report["findings"][0]["line"], 2)

    def test_python_development_mode_retains_isolation(self):
        code = "import os,sys,socket;print(sys.flags.dev_mode,os.getuid(),os.path.exists('/var/run/docker.sock'));print(socket.socket().connect_ex(('1.1.1.1',80))!=0)"
        report = diagnose(code, "python", "")
        self.assertEqual(report["execution_status"], "OK", report)
        self.assertIn("True 65534 False", report["stdout_preview"])
        self.assertIn("True", report["stdout_preview"].splitlines()[-1])
