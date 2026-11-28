"""Supplied reference memory must follow the manifest, not sandbox defaults."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evaluation.external import load_manifest, expected_output, execute, check_external


def fixture(root, memory, timeout=2):
    path=Path(root)/"manifest.json"
    path.write_text(json.dumps({"problems":[{
        "id":"931","statement":"Read an integer and print 1.",
        "time_limit_s":timeout,"memory_limit_mb":memory,"comparison":"tokens",
        "validator":{"language":"python","code":"print('VALID')"},
        "oracle":{"language":"python","code":"a=bytearray(280*1024*1024)\nprint(1)"},
        "solutions":[{"id":"931-1","language":"python","code":"print(0)"}]
    }]}))
    return load_manifest(path,trust_judge=True)["931"]


class ReferenceLimitsTests(unittest.TestCase):
    def test_explicit_memory_and_unchanged_target_limits(self):
        with TemporaryDirectory() as d:
            for memory,timeout in ((128,0.5),(512,2),(768,12)):
                with self.subTest(memory=memory,timeout=timeout):
                    task=fixture(d,memory,timeout)
                    calls=[]
                    def run(code,language,stdin,*,timeout_s,memory_mb):
                        calls.append((code,timeout_s,memory_mb))
                        return {"status":"OK","stdout":"1\n" if "bytearray" in code else "0\n"}
                    with patch("evaluation.external.sandbox.run",side_effect=run):
                        result=check_external(task,task.solutions[0],"2\n",{},
                                              prepared=("trusted_validator",*expected_output(task,"2\n",{})))
                    self.assertEqual(result["status"],"verified")
                    self.assertEqual(result["verdict"],"WA")
                    self.assertEqual(calls,[(task.supplied["oracle"]["code"],max(8,timeout),memory),
                        ("print(0)",timeout,memory),("print(0)",timeout,memory)])

    def test_memory_is_already_in_fingerprint(self):
        with TemporaryDirectory() as d:
            a=fixture(d,256)
            b=fixture(d,512)
            self.assertNotEqual(a.fingerprint(a.solutions[0]),b.fingerprint(b.solutions[0]))
            self.assertEqual(a.fingerprint(a.solutions[0]),
                             fixture(d,256).fingerprint(a.solutions[0]))

    def test_real_docker_reference_280_mib(self):
        with TemporaryDirectory() as d:
            task=fixture(d,512)
            oracle=task.supplied["oracle"]
            low=execute(oracle,"2\n",memory=256)
            self.assertNotEqual(low["status"],"ERROR",low)
            self.assertNotEqual(low["status"],"OK",low)
            high=execute(oracle,"2\n",memory=512)
            self.assertEqual(high["status"],"OK",high)
            self.assertEqual(expected_output(task,"2\n",{}),("1\n","trusted_oracle"))
            result=check_external(task,task.solutions[0],"2\n",{})
            self.assertEqual((result["status"],result.get("verdict")),("verified","WA"),result)

if __name__=="__main__":
    unittest.main()
