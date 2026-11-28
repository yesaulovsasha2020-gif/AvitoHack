from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent.loop import messages,run_loop
from agent.quota import Quota
from agent.search_state import observation,record_round,procedures
from agent.session import Session
from evaluation.dataset import load_task


class SearchStateTests(unittest.TestCase):
    def test_preparation_not_failed_and_deduplicated(self):
        state={"last_hypothesis":"Hash equality is not string equality"}
        result={"status":"found","strings":["aa","bb"],"hashes":[1,1]}
        note=observation("find_hash_collision",result)
        self.assertIn("Evidence prepared",record_round(state,[note]))
        self.assertNotIn("failed_hypotheses",state)
        self.assertEqual(state["pending_evidence"]["status"],"prepared")
        self.assertEqual(state["stalled_rounds"],0)
        record_round(state,[note])
        self.assertEqual(state["stalled_rounds"],1)
        self.assertEqual(state["preparation_rounds"],1)
        for i in range(12):
            record_round(state,[observation("find_hash_collision",dict(result,strings=[str(i),"b"]))])
        self.assertGreater(state["stalled_rounds"],0)
        self.assertEqual(len(state["seen_preparations"]),8)

    def test_clean_diagnostic_does_not_prepare_or_refute(self):
        state={}
        record_round(state,[observation("diagnose",{"status":"ok","reports":[{"findings":[]}]})])
        self.assertNotIn("pending_evidence",state)
        self.assertNotIn("failed_hypotheses",state)

    def test_real_test_records_no_hit_and_clears_pending(self):
        state={"last_hypothesis":"Boundary case","pending_evidence":{"status":"prepared"}}
        feedback=record_round(state,[observation("try_tests",{"status":"checked","counts":{"passed":2}})])
        self.assertNotIn("pending_evidence",state)
        self.assertEqual(state["failed_hypotheses"][-1]["status"],"tested_no_hit")
        self.assertIn("do not disprove",feedback)
        self.assertFalse(observation("try_tests",{"status":"checked","counts":{"duplicate":2}})["tested"])

    def test_relevant_procedures_only(self):
        self.assertEqual(procedures({"language":"python"},{"budget"}),{})
        p=procedures({"language":"python"},{"diagnose","stress_test"})
        self.assertEqual(set(p),{"python_runtime","shared_generator"})
        self.assertLess(len(json.dumps(p)),600)
        self.assertNotIn("python_runtime",procedures({"language":"cpp"},{"diagnose"}))

    def test_compact_tools_keep_execution_registry_and_artifact_access(self):
        with TemporaryDirectory() as d:
            s=Session(d,"2-1")
            s.compact_tools=True
            offered=json.loads(messages(s,allow_diagnostics=True)[1]["content"])["tools"]
            self.assertIn("try_tests",offered)
            self.assertIn("generate_and_test",offered)
            self.assertIn("get_artifact",offered)
            self.assertNotIn("try_test",offered)
            self.assertIn("diagnose",offered)
            disabled=json.loads(messages(s,allow_diagnostics=False)[1]["content"])["tools"]
            self.assertNotIn("diagnose",disabled)
            self.assertIn("diagnose",s.tools)

    def test_compact_catalog_preserves_relevant_math_without_code_mode(self):
        task=load_task("2")
        task=replace(task,solutions=[dict(s,code="hash1=0;mod1=101\nprint(hash1)")
                                    if s["id"]=="2-1" else s for s in task.solutions])
        with TemporaryDirectory() as d:
            s=Session(d,"2-1",task=task,code_mode=False)
            s.compact_tools=True
            offered=json.loads(messages(s)[1]["content"])["tools"]
            self.assertIn("find_hash_collision",offered)
            self.assertIn("find_double_hash_collision",offered)
            self.assertNotIn("code_mode",offered)

    def test_pending_evidence_in_next_prompt_and_resume(self):
        task=load_task("2")
        task=replace(task,solutions=[dict(s,code="hash1=0;mod1=101\nprint(hash1)") if s["id"]=="2-1" else s for s in task.solutions])
        with TemporaryDirectory() as d:
            root=Path(d)
            s=Session(root/"run","2-1",task=task,mode="qwen")
            s.benchmark_context={}
            requests=[]
            def chat(req,**kw):
                payload=json.loads(req[1]["content"]);requests.append(payload)
                if len(requests)==1:
                    action={"hypothesis":"Hash comparison","calls":[{"tool":"find_hash_collision",
                            "args":{"base":31,"mod":101,"length":8}}]}
                else:
                    self.assertEqual(payload["pending_evidence"]["status"],"prepared")
                    self.assertEqual(payload["failed_hypotheses"],[])
                    self.assertIn("try_test",payload["tools"])
                    action={"finish":True}
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(action)))],
                                       usage=SimpleNamespace(prompt_tokens=20,completion_tokens=10))
            run_loop(s,quota=Quota(root/"quota.json"),chat=chat,max_rounds=2,
                     allow_rag=False,allow_coverage=False)
            self.assertEqual(len(requests),2)
            resumed=Session(root/"run","2-1",task=task,mode="qwen")
            resumed.state["stalled_rounds"]=3
            payload=json.loads(messages(resumed)[1]["content"])
            self.assertIn("pending_evidence",payload)
            self.assertIn("try_test",payload["tools"])

    def test_code_mode_cannot_bypass_offered_tools(self):
        with TemporaryDirectory() as d:
            s=Session(Path(d)/"run","2-1",mode="qwen",code_mode=True)
            s.benchmark_context={}
            s.state.update(stalled_rounds=2,auto_neighbors=True)
            def chat(req,**kw):
                self.assertNotIn("try_test",json.loads(req[1]["content"])["tools"])
                action={"calls":[{"tool":"code_mode","args":{"steps":[
                    {"id":"t","tool":"try_test","args":{"stdin":"1\n1\n"}}]}}]}
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(action)))],
                                       usage=SimpleNamespace(prompt_tokens=20,completion_tokens=10))
            with patch("evaluation.benchmark.check_all") as judge:
                run_loop(s,quota=Quota(Path(d)/"quota.json"),chat=chat,max_rounds=1,
                         allow_rag=False,allow_coverage=False)
                judge.assert_not_called()
            self.assertEqual(s.trace()[-1]["result"]["status"],"invalid_tool_call")

    def test_code_mode_summary_keeps_both_math_fragments(self):
        from agent.feedback import compact_result
        result={"status":"ok","last_tool":"find_hash_collision",
                "steps":[{"id":"h","tool":"find_hash_collision","status":"found"}],
                "strings":["a"*192,"b"*192],"hashes":[1,1],"verified_collision":True}
        self.assertEqual(compact_result("code_mode",result)["strings"],result["strings"])
        self.assertIn("evidence_id",observation("code_mode",result))
