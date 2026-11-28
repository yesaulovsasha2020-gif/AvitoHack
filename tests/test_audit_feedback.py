"""Regression tests inspect the NEXT mock API request, not just tool outputs."""
from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch

from agent.bench import config_for, read_state, setup
from agent.feedback import size, HISTORY_MAX, compact_args, compact_result
from agent.loop import messages, run_loop
from agent.quota import Quota
from agent.session import Session
from evaluation.dataset import load_task, digest
from evaluation.external import load_manifest
from agent.external import ExternalSession
from anti_hash import polynomial_hash


def reply(value, reason="stop"):
    return SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content=json.dumps(value)),finish_reason=reason)],
        usage=SimpleNamespace(prompt_tokens=20,completion_tokens=10))


def action(tool,args):
    return reply({"hypothesis":"inspect targeted evidence",
                  "calls":[{"tool":tool,"args":args}]})


def hash_task():
    task=load_task("2")
    return replace(task, solutions=[dict(s,code="hash1=0;mod1=101\nprint(hash1)")
                                   if s["id"]=="2-1" else s for s in task.solutions])


class FeedbackAuditTests(unittest.TestCase):
    def test_double_hash_pair_in_next_request_and_history(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            s=Session(root/"run","2-1",task=hash_task(),mode="qwen")
            s.benchmark_context={}
            s.state["auto_neighbors"]=True
            args={"base1":31,"mod1":1000000007,"base2":37,"mod2":1000000009,
                  "length":192,"seed":7}
            seen=[]
            def chat(req,**kw):
                payload=json.loads(req[1]["content"]);seen.append(payload)
                if len(seen)==1:
                    return action("find_double_hash_collision",args)
                return reply({"finish":True})
            run_loop(s,quota=Quota(root/"quota.json"),chat=chat,max_rounds=2,
                     allow_rag=False,allow_coverage=False)
            self.assertEqual(len(seen),2)
            result=seen[1]["recent_attempts"][-1]["result"]
            self.assertEqual(result["status"],"found")
            a,b=result["strings"]
            self.assertEqual((len(a),len(b)),(192,192))
            self.assertNotEqual(a,b)
            for base,mod in ((31,1000000007),(37,1000000009)):
                self.assertEqual(polynomial_hash(a,base,mod),polynomial_hash(b,base,mod))
            self.assertEqual(result["parameters"],[{"base":31,"mod":1000000007},
                                                  {"base":37,"mod":1000000009}])
            self.assertEqual(seen[1]["recent_attempts"][-1]["args"],args)
            self.assertTrue(result["verified_collision"])
            self.assertFalse(s.solved)
            self.assertEqual(s.store.records,[])
            history=s.call("history",{"limit":6})
            self.assertEqual(history["history"][0]["result"]["strings"],[a,b])
            next_prompt=json.loads(messages(s)[1]["content"])
            self.assertEqual(next_prompt["recent_attempts"][-1]["result"]["history"][0]["result"]["strings"],[a,b])

    def diagnostic_session(self,root):
        path=root/"manifest.json"
        path.write_text(json.dumps({"problems":[{"id":"819",
            "statement":"Read a nonnegative integer. Print it.",
            "comparison":"tokens","samples":[{"stdin":"0\n","stdout":"0\n"}],
            "oracle":{"language":"python","code":"# PRIVATE_REFERENCE_MARKER\nprint(int(input()))"},
            "solutions":[{"id":"819-1","language":"python","code":"x=int(input())\nprint(1//x)"}]}]}))
        task=load_manifest(path,trust_judge=True)["819"]
        s=ExternalSession(root/"run","819-1",task=task,mode="qwen")
        s.benchmark_context={}
        s.state["auto_diagnostics"]=True
        return s

    def assert_diagnostic_prompt(self,s,root):
        seen=[]
        def chat(req,**kw):
            seen.append(json.loads(req[1]["content"]))
            if len(seen)==1:
                return action("diagnose",{"inputs":[{"stdin":"0\n"}]})
            return reply({"finish":True})
        run_loop(s,quota=Quota(root/"quota.json"),chat=chat,max_rounds=2,
                 allow_rag=False,allow_coverage=False,allow_diagnostics=True)
        self.assertEqual(len(seen),2)
        r=seen[1]["recent_attempts"][-1]["result"]
        self.assertTrue(r["advisory"])
        self.assertEqual(r["reports"][0]["input_id"],digest("0\n"))
        self.assertEqual(r["reports"][0]["status"],"observed",r)
        f=r["reports"][0]["findings"][0]
        self.assertEqual(f["line"],2)
        self.assertIn("ZeroDivisionError",f["message"])
        self.assertNotIn("PRIVATE_REFERENCE_MARKER",json.dumps(seen))
        self.assertFalse(s.solved)
        self.assertEqual(s.store.records,[])

    def test_diagnostic_finding_in_next_request(self):
        with TemporaryDirectory() as d:
            root=Path(d);s=self.diagnostic_session(root)
            raw={"status":"observed","advisory":True,"profile":"python_dev",
                 "execution_status":"RE","findings":[{"kind":"python_traceback","line":2,
                 "source":"print(1//x)","message":"ZeroDivisionError: integer division or modulo by zero",
                 "confidence":"observed_in_diagnostic_build"}],"stderr":"x"*2400}
            with patch("sandbox.diagnostics.diagnose",return_value=raw):
                self.assert_diagnostic_prompt(s,root)

    @unittest.skipUnless(os.environ.get("AVITOHACK_TEST_AUDIT_DOCKER")=="1",
                         "explicit real Docker regression")
    def test_real_docker_diagnostic_finding_in_next_request(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            self.assert_diagnostic_prompt(self.diagnostic_session(root),root)

    def test_invalid_args_and_double_compaction_stay_bounded(self):
        bad={"base":["x"*9000],"mod":101,"alphabet":{"nested":"x"*4000},
             "length":192,"seed":7}
        self.assertEqual(compact_args("find_hash_collision",bad),
                         {"mod":101,"length":192,"seed":7})
        raw={"status":"found","strings":["a"*4096,"b"*4096],
             "artifact":{"artifact_id":"a"*64,"total_chars":8200}}
        once=compact_result("find_hash_collision",raw)
        twice=compact_result("find_hash_collision",once)
        self.assertTrue(twice["pair_omitted"])
        self.assertEqual(twice["artifact"],raw["artifact"])
        self.assertLessEqual(size(twice),2600)

    def test_large_artifact_pages_resume_and_scope(self):
        with TemporaryDirectory() as d:
            root=Path(d);task=hash_task()
            s=Session(root/"run","2-1",task=task)
            args={"base":31,"mod":2**64,"alphabet":"ab","length":4096}
            r=s.call("find_hash_collision",args)
            self.assertEqual(r["status"],"found",r)
            payload=json.loads(messages(s)[1]["content"])
            compact=payload["recent"][-1]["result"]
            self.assertNotIn("strings",compact)
            self.assertTrue(compact["pair_omitted"])
            artifact=compact["artifact"]["artifact_id"]
            s=Session(root/"run","2-1",task=task)
            chunks=[];offset=0
            while offset is not None:
                page=s.call("get_artifact",{"artifact_id":artifact,"offset":offset})
                self.assertEqual(page["status"],"ok")
                self.assertLessEqual(len(page["content"]),1200)
                chunks.append(page["content"])
                prompt=json.loads(messages(s)[1]["content"])
                self.assertEqual(prompt["recent"][-1]["result"]["content"],page["content"])
                offset=page["next_offset"]
            full=json.loads("".join(chunks))
            self.assertEqual([len(x) for x in full["strings"]],[4096,4096])
            self.assertNotEqual(*full["strings"])
            h=s.call("history",{"limit":6})
            self.assertLessEqual(size(h)-size(h["budget"]),HISTORY_MAX)
            self.assertEqual(h["history"][0]["result"]["artifact"]["artifact_id"],artifact)
            other=Session(root/"run","2-2",task=task)
            self.assertEqual(other.call("get_artifact",{"artifact_id":artifact})["status"],"unavailable")
            self.assertEqual(other.call("get_artifact",{"artifact_id":"../../etc/passwd"})["status"],"invalid_tool_call")
            self.assertEqual(s.call("get_artifact",{"artifact_id":artifact,"offset":True})["status"],"invalid_tool_call")


class SetupAuditTests(unittest.TestCase):
    def test_malformed_completions_preserve_usage_feedback_and_resume(self):
        cases=[
            (SimpleNamespace(choices=[]),"empty completion"),
            (SimpleNamespace(),"empty completion"),
            (SimpleNamespace(choices=None),"empty completion"),
            (SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace())]),"empty completion"),
            (SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=None))]),"empty completion"),
            (reply({"generator":"print('[]')"},"length"),"token limit"),
        ]
        for malformed,reason in cases:
            with self.subTest(reason=reason,shape=repr(malformed)), TemporaryDirectory() as d:
                root=Path(d)/"run";task=load_task("2")
                cfg=config_for({"2":task},["2"],None,False,random_tests=2,setup_rounds=2,
                               diagnostics=False,rag=False)
                q=Quota(Path(d)/"quota.json")
                state=read_state(root,"2")
                malformed.usage=SimpleNamespace(prompt_tokens=20,completion_tokens=10)
                clock=[0];requests=[]
                def first(req,**kw):
                    requests.append(req);clock[0]=10
                    return malformed
                with patch("agent.bench.time.monotonic",side_effect=lambda:clock[0]), \
                     patch("agent.bench.install_generator") as install:
                    result=setup(root,task,cfg,state,q,first,5,notify=lambda _:None)
                    install.assert_not_called()
                self.assertEqual(result,"deadline")
                self.assertEqual(len(requests),1)
                state=read_state(root,"2")
                self.assertEqual(state["setup_rounds"],1)
                self.assertEqual(state["setup_requests"],1)
                self.assertIn(reason,state["setup_feedback"]["error"])
                self.assertEqual(q.summary()["output"],10)
                self.assertEqual(q.summary()["uncertain"],0)
                logs=[json.loads(line) for line in (root/"tasks/2/setup-responses.jsonl").read_text().splitlines()]
                self.assertEqual(len(logs),1)
                self.assertEqual(logs[0]["usage"],{"input":20,"output":10})
                def resume(req,**kw):
                    self.assertIn(reason,json.loads(req[1]["content"])["previous_feedback"]["error"])
                    return reply({"generator":"def generate(seed,count): return ['12\\n14\\n']"})
                with patch("agent.bench.generate",return_value=(["12\n14\n"],{"status":"ok"})) as gen:
                    self.assertEqual(setup(root,task,cfg,state,q,resume,time.monotonic()+10,
                                           notify=lambda _:None),"ok")
                    self.assertEqual(gen.call_count,2)
                self.assertTrue((root/"tasks/2/generator.py").is_file())
                state=read_state(root,"2")
                self.assertEqual(state["setup_rounds"],2)
                self.assertEqual(state["setup_requests"],2)
                self.assertEqual(q.summary()["requests"],2)
                self.assertEqual(q.summary()["output"],20)


if __name__=="__main__":
    unittest.main()
