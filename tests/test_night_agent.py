from dataclasses import replace
from evaluation.dataset import load_task

import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent.session import Session
from agent.loop import messages,parse_action,run_loop
from agent.quota import Quota,QuotaExceeded


def portable_runtime_task():
    task=load_task("2")
    solutions=[dict(s,language="python",code="raise ZeroDivisionError('fixture')") if s["id"]=="2-1" else s
               for s in task.solutions]
    return replace(task,solutions=solutions)


class SessionTests(unittest.TestCase):
    def test_batch_generator_feedback_and_resume(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            s=Session(path,"2-1",max_tests=2,max_calls=5,share=False)
            with patch("agent.session.sandbox.run_script",return_value={
                "status":"OK","stdout":json.dumps(["1\n1\n","3\n5\n"])}):
                with patch("evaluation.benchmark.check_all",return_value={
                    "2-1":{"status":"verified","verdict":"RE","actual":"","expected":"1",
                           "execution":{"status":"RE","cpu_s":0.001}}}):
                    result=s.call("generate_and_test",{"code":"print('[]')"})
            self.assertEqual(result["status"],"verified")
            self.assertEqual(result["checked"],1)
            key=result["hits"][0]["input_id"]
            self.assertEqual(s.store.read_input("2",key),"1\n1\n")
            again=Session(path,"2-1",max_tests=2,max_calls=5,share=False)
            self.assertTrue(again.solved)
            self.assertEqual(again.budget()["tests_left"],1)
            self.assertEqual(again.budget()["calls_left"],4)
            self.assertNotIn("reference_code",again.context()["problem"])
            self.assertEqual(again.trace()[0]["tool"],"generate_and_test")
            with self.assertRaises(ValueError):
                Session(path,"2-1",max_tests=3,max_calls=5,share=False)

    def test_budgets_and_bad_requests(self):
        with tempfile.TemporaryDirectory() as name:
            s=Session(name,"2-1",max_tests=1,max_calls=2,share=False)
            self.assertEqual(s.call("try_test",{"stdin":123})["status"],"invalid_tool_call")
            self.assertEqual(s.call("try_test",{"stdin":"0\n1\n"})["status"],"invalid")
            self.assertEqual(s.call("try_test",{"stdin":"1\n1\n"})["status"],"budget_exceeded")

    def test_mock_model_uses_same_registry(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            s=Session(path/"run","2-1",mode="qwen",share=False)
            quota=Quota(path/"quota.json",output_limit=100)
            actions=iter(["not JSON",json.dumps({"hypothesis":"test","calls":[
                         {"tool":"try_test","args":{"stdin":"1\n1\n"}}]})])
            def chat(req,**kw):
                self.assertLessEqual(kw["max_tokens"],100)
                self.assertNotIn("reference_code",req[1]["content"])
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                    content=next(actions)))],usage=SimpleNamespace(prompt_tokens=200,completion_tokens=20))
            with patch("evaluation.benchmark.check_all",return_value={
                "2-1":{"status":"verified","verdict":"RE"}}):
                result=run_loop(s,quota=quota,chat=chat,max_rounds=3,max_tokens=50)
            self.assertEqual(result["status"],"verified")
            self.assertEqual(quota.summary()["output"],40)
            self.assertEqual(s.state["rounds"],2)
            self.assertEqual(s.state["protocol_errors"],1)
            self.assertTrue((s.state_path.parent/"rounds.jsonl").exists())

    def test_protocol_and_feature_flags(self):
        self.assertEqual(parse_action('{"finish":true}')["finish"],True)
        shorthand=parse_action('{"calls":[{"try_test":{"stdin":"1"}}]}')
        self.assertEqual(shorthand["calls"],[{"tool":"try_test","args":{"stdin":"1"}}])
        with self.assertRaises(ValueError):
            parse_action('{"calls":[{"try_test":"bad"}]}')
        with self.assertRaises(ValueError):
            parse_action('{"calls":[]}')
        with tempfile.TemporaryDirectory() as name:
            s=Session(name,"4-1")
            msg=messages(s,allow_rag=False,allow_coverage=False)
            ctx=json.loads(msg[1]["content"])
            self.assertNotIn("search_examples",ctx["tools"])
            self.assertNotIn("get_coverage",ctx["tools"])

    def test_coverage_real_docker(self):
        with tempfile.TemporaryDirectory() as name:
            s=Session(name,"2-1",share=False)
            r=s.call("get_coverage",{"inputs":[{"stdin":"12\n14\n"}]})
            self.assertEqual(r["status"],"ok")
            self.assertGreater(r["feedback"]["lines_hit"],0)


class QuotaTests(unittest.TestCase):
    def test_reserve_settle_persistent_cap(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)/"quota.json"
            q=Quota(path,output_limit=30)
            key,cap=q.reserve([{"role":"user","content":"hello"}],20)
            self.assertEqual(cap,20)
            q.settle(key,{"prompt_tokens":10,"completion_tokens":12})
            q=Quota(path,output_limit=30)
            key,cap=q.reserve([],100)
            self.assertEqual(cap,18)
            q.settle(key)
            self.assertEqual(q.summary()["output_left"],0)
            self.assertEqual(q.summary()["uncertain"],1)
            with self.assertRaises(QuotaExceeded):
                q.reserve([],1)

    def test_input_hour_rolls_over(self):
        with tempfile.TemporaryDirectory() as name:
            now=[1000]
            q=Quota(Path(name)/"quota.json",clock=lambda:now[0])
            key,_=q.reserve([],10)
            q.settle(key,{"prompt_tokens":450000-1,"completion_tokens":1})
            with self.assertRaises(QuotaExceeded):
                q.reserve([],10)
            now[0]+=3601
            q.reserve([],10)
            self.assertEqual(q.summary()["requests"],2)


class RealLoopTests(unittest.TestCase):
    def test_injected_model_real_sandbox(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            s=Session(path/"run","2-1",mode="qwen",share=False,task=portable_runtime_task())
            quota=Quota(path/"quota.json",output_limit=100)
            def chat(req,**kw):
                content=json.dumps({"calls":[{"tool":"generate_and_test","args":{
                    "code":"import json; print(json.dumps(['1\\n1\\n']))"}}]})
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                    content=content))],usage=SimpleNamespace(prompt_tokens=250,completion_tokens=30))
            result=run_loop(s,quota=quota,chat=chat,max_rounds=1,max_tokens=50)
            self.assertEqual(result["status"],"verified")
            self.assertEqual(quota.summary()["output"],30)
            self.assertEqual(s.store.verified(s.task,s.solution)[0]["verdict"],"RE")

class SearchProgressTests(unittest.TestCase):
    def test_final_json_after_code_fence(self):
        fence=chr(96)*3
        text="reason\n"+fence+"cpp\nint x=0;\n"+fence+"\n"+fence+"json\n"+'{"calls":[{"try_test":{"stdin":"1"}}]}'+"\n"+fence
        action=parse_action(text)
        self.assertEqual(action["calls"][0]["tool"],"try_test")

    def test_duplicates_and_numeric_neighbors(self):
        with tempfile.TemporaryDirectory() as name:
            s=Session(name,"4-1",share=False)
            first=s.call("try_test",{"stdin":"2 50\n25 25\n30 40\n"})
            self.assertEqual(first["status"],"passed")
            before=s.budget()["tests_left"]
            self.assertEqual(s.call("try_test",{"stdin":"2 50\n25 25\n30 40\n"})["status"],"duplicate")
            self.assertEqual(s.budget()["tests_left"],before)
            result=s.call("neighbor_search",{"limit":12})
            self.assertEqual(result["status"],"verified")
            self.assertTrue(s.solved)
