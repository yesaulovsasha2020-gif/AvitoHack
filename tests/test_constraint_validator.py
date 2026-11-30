"""Regression coverage for the declarative validator integration (no model API)."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent import bench
from agent.constraint_validator import build_validator, load_contract, contract_path
from agent.external import ExternalSession
from agent.quota import Quota
from agent.setup_protocol import parse_setup
from evaluation.external import load_manifest, validator_result, validity


STATEMENT = r"""# Example
## Input
One integer $N$ ($1 \le N \le 10$).
## Output
Print the integer.
"""
SPEC = {"blocks":[{"fields":[{"name":"n","kind":"int","min":1,"max":10}]}],
        "rules":[],"unsupported":[]}
LEGACY = "import sys\nprint('VALID' if sys.stdin.read().strip() == '3' else 'INVALID')"
SRC=lambda code: {"language":"python","code":code}


def fixture(directory, supplied=False, comparison="tokens"):
    row={"id":"71","statement":STATEMENT,"comparison":comparison,
         "samples":[{"stdin":"3\n","stdout":"3\n"}],
         "oracle":SRC("print(input())"),"solutions":[{"id":"71-1",**SRC("print(input())")}]}
    if supplied:
        row["validator"]=SRC(LEGACY)
    path=Path(directory)/"manifest.json"
    path.write_text(json.dumps({"problems":[row]}))
    return path,load_manifest(path,trust_judge=True)


def reply(value):
    return SimpleNamespace(choices=[SimpleNamespace(finish_reason="stop",
           message=SimpleNamespace(content=json.dumps(value)))],
           usage=SimpleNamespace(prompt_tokens=1500,completion_tokens=200))


def fake_execute(src,stdin,**kw):
    if src["code"]==LEGACY:
        return {"status":"OK","stdout":"VALID" if stdin=="3\n" else "INVALID"}
    if src["code"]=="print(input())":
        return {"status":"OK","stdout":stdin}
    if "def _validate_spec" in src["code"]:
        return {"status":"OK","stdout":"VALID" if stdin in {"3\n","1\n","10\n"} else "INVALID"}
    raise AssertionError("unexpected source")


class ConstraintValidatorTests(unittest.TestCase):
    def test_setup_parser_and_compiler(self):
        value={"validator_spec":SPEC,"comparison":"tokens"}
        self.assertEqual(parse_setup(json.dumps(value),judge_fields=set(value)),value)
        code,contract=build_validator(SPEC,STATEMENT,["3\n"])
        self.assertIn('print("VALID" if validate(sys.stdin.read()) else "INVALID")',code)
        self.assertEqual(contract["status"],"provisional")
        self.assertTrue(contract["requires_independent_validation"])
        wrong=json.loads(json.dumps(SPEC))
        wrong["blocks"][0]["fields"][0]["max"]=11
        with self.assertRaisesRegex(ValueError,"inequality"):
            build_validator(wrong,STATEMENT,["3\n"])

    def test_install_contract_and_invalidation(self):
        with TemporaryDirectory() as d:
            _,tasks=fixture(d); task=tasks["71"]; root=Path(d)/"run"
            session=ExternalSession(root,"71-1",task=task,share=True)
            with patch("evaluation.external.execute",side_effect=fake_execute):
                result=session.call("install_judge",{"validator_spec":SPEC})
                self.assertEqual(result["status"],"judge_installed",result)
                self.assertTrue(result["provisional"])
                self.assertTrue(any(x.get("kind")=="negative" for x in result["sample_check"]["checks"]))
                self.assertEqual(validity(task,"1\n",session.generated),"provisional_validator")
                contract=load_contract(root,task)
                self.assertEqual(contract["blocks"],SPEC["blocks"])
                self.assertEqual(contract["status"],"provisional")
                from agent import background
                ctx=SimpleNamespace(root=root,task=task,state={"profiles":{}},
                    cfg={},summary=lambda:{"profiles":[]},remaining=lambda:["71-1"],
                    deadline=time.monotonic()+60)
                payload=json.loads(background.messages(ctx)[1]["content"])
                self.assertEqual(payload["validator_contract"]["blocks"],SPEC["blocks"])
                self.assertTrue(contract_path(session.judge_folder,session.generated["validator"]["code"]).exists())
                result=session.call("install_judge",{"validator":LEGACY})
                self.assertEqual(result["status"],"judge_installed")
                self.assertIsNone(load_contract(root,task))
                self.assertNotIn("validator_contract",json.loads(background.messages(ctx)[1]["content"]))

    def test_never_replace_supplied_validator(self):
        with TemporaryDirectory() as d:
            _,tasks=fixture(d,supplied=True); task=tasks["71"]
            session=ExternalSession(Path(d)/"run","71-1",task=task)
            with patch("evaluation.external.execute") as mocked:
                result=session.call("install_judge",{"validator_spec":SPEC})
                mocked.assert_not_called()
            self.assertEqual(result["status"],"invalid_tool_call")
            self.assertIsNone(load_contract(Path(d)/"run",task))

    def test_setup_one_request_and_legacy_fallback(self):
        for fail in (False,True):
            with self.subTest(fail=fail), TemporaryDirectory() as d:
                path,tasks=fixture(d); task=tasks["71"]; root=Path(d)/"run"
                cfg=bench.config_for(tasks,["71"],path,True,closed_contest=True,
                                     rag=False,random_tests=0,setup_rounds=2)
                prompts=[]
                def request(messages,**kw):
                    payload=json.loads(messages[1]["content"]); prompts.append(payload)
                    if len(prompts)==1:
                        wrong=json.loads(json.dumps(SPEC))
                        if fail: wrong["unsupported"]=["unimplemented guarantee"]
                        return reply({"validator_spec":wrong})
                    return reply({"validator":LEGACY})
                with patch("evaluation.external.execute",side_effect=fake_execute):
                    status=bench.setup(root,task,cfg,bench.read_state(root,"71"),
                                       Quota(Path(d)/"quota.json"),request,time.monotonic()+60,lambda _:None)
                self.assertEqual(status,"ok")
                self.assertEqual(len(prompts),2 if fail else 1)
                self.assertTrue(prompts[0]["requested"]["validator_spec"])
                if fail:
                    self.assertTrue(prompts[1]["requested"]["validator"])
                    self.assertNotIn("validator_spec",prompts[1]["requested"])
                    self.assertIsNone(load_contract(root,task))
                else:
                    self.assertIsNotNone(load_contract(root,task))

    @unittest.skipUnless(os.environ.get("AVITOHACK_TEST_CONSTRAINT_DOCKER")=="1","opt-in real Docker check")
    def test_real_docker_validator(self):
        code,_=build_validator(SPEC,STATEMENT,["3\n"])
        for text,expected in [("1\n",True),("10\n",True),("11\n",False),("3\nextra\n",False)]:
            self.assertIs(validator_result(SRC(code),text),expected)


if __name__=="__main__":
    unittest.main()
