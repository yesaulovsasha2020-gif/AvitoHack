"""Advisory test plans: never infer a trigger from arbitrary serialized input."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agent.generator import generate
from agent.loop import messages, run_loop
from agent.protocol import parse_action, contract
from agent.quota import Quota
from agent.search_state import observation, plan_feedback
from agent.session import Session
from evaluation.dataset import Task
from test_audit_feedback import reply

BOUNDARY_CODE = """def generate(seed,count):
    n = 7
    assert n > 8, 'expected n > 8'
    return [str(n)+'\\n'+' '.join(['1']*n)+'\\n']
"""
BOUNDARY_PLAN = dict(fault_line="fixed buffer of 8 elements",failure_type="runtime",
                     trigger="n > 8",test_family="array with 9..16 elements")
COMPLEXITY_PLAN = dict(fault_line="nested loops",failure_type="complexity",
                       trigger="n*m near legal maxima",test_family="tiny 2x2 workloads")


def array_case(n):
    return str(n)+"\n"+" ".join(["1"]*n)+"\n"


def valid_array(text):
    parts=text.split()
    try:
        n=int(parts[0])
        return 1<=n<=64 and len(parts)==n+1 and all(x=="1" for x in parts[1:])
    except (ValueError,IndexError):
        return False


def session(root):
    # Synthetic problem, no dependence on training problem IDs or judge code.
    task=Task("975","Read n (1..64) and n ones; output n.",
        [{"id":"975-1","language":"python","code":"# synthetic fixed buffer / nested loops"}],
        {"validator":valid_array,"oracle":lambda text:text.split()[0]+"\n",
         "comparison":"tokens","time_limit_s":1,"memory_limit_mb":256},
        "synthetic-plan-v1")
    s=Session(root/"run","975-1",task=task,mode="qwen",share=False)
    s.benchmark_context={}
    s.state["auto_neighbors"]=True
    return s


def generated_error(code,**options):
    # Fixture for the Docker harness response; never execute model source here.
    assert code==BOUNDARY_CODE
    assert options["mode"]=="generate"
    return {"status":"generator_error","error_type":"AssertionError",
            "reason":"expected n > 8","line":3}


class AdvisoryPlanTests(unittest.TestCase):
    def test_optional_fields_and_legacy_protocol(self):
        calls=[{"tool":"budget","args":{}}]
        old=parse_action(json.dumps({"hypothesis":"old","calls":calls}))
        self.assertEqual(old["calls"],calls)
        self.assertNotIn("failure_type",old)
        new=parse_action(json.dumps({"hypothesis":"new",**BOUNDARY_PLAN,"calls":calls}))
        self.assertEqual({k:new[k] for k in BOUNDARY_PLAN},BOUNDARY_PLAN)
        self.assertEqual(new["calls"],calls)
        malformed=parse_action(json.dumps({"calls":calls,"failure_type":"WA",
                                          "trigger":{"evil":"ignored"},"fault_line":3,
                                          "test_family":"x"*1000}))
        self.assertNotIn("failure_type",malformed)
        self.assertNotIn("trigger",malformed)
        self.assertEqual(malformed["fault_line"],"3")
        self.assertEqual(len(malformed["test_family"]),180)
        self.assertEqual(contract(["budget"])["required"],["hypothesis","calls"])
        self.assertEqual(set(contract(["budget"])["optional_root_fields"]),set(BOUNDARY_PLAN))

    def test_observed_nested_plan_is_normalized_without_changing_calls(self):
        calls=[{"tool":"try_tests","args":{"inputs":[{"stdin":array_case(9)}]}}]
        for alias in ("optional_test_plan","opt_test_plan","test_plan"):
            action=parse_action(json.dumps({"hypothesis":"boundary",alias:BOUNDARY_PLAN,"calls":calls}))
            self.assertEqual(action["calls"],calls)
            self.assertEqual({k:action[k] for k in BOUNDARY_PLAN},BOUNDARY_PLAN)
            self.assertIn("flattened_test_plan",action["_protocol_repairs"])
        for nested,root in (({"calls":calls},{}),([BOUNDARY_PLAN],{}),
                            (BOUNDARY_PLAN,{"trigger":"different condition"})):
            with self.assertRaises(ValueError):
                parse_action(json.dumps({"optional_test_plan":nested,"calls":calls,**root}))

    def test_unreached_boundary_assertion_reaches_next_request(self):
        with TemporaryDirectory() as d:
            root=Path(d); s=session(root); requests=[]
            def chat(req,**kw):
                content=json.loads(req[1]["content"]);requests.append(content)
                if len(requests)==1:
                    self.assertIn("assert the chosen boundary",req[0]["content"])
                    return reply({"hypothesis":"Fixed buffer overflow",**BOUNDARY_PLAN,
                                  "calls":[{"tool":"generate_and_test","args":{
                                      "code":BOUNDARY_CODE,"seed":0,"count":1}}]})
                self.assertEqual(content["last_test_plan"],BOUNDARY_PLAN)
                r=content["recent_attempts"][-1]["result"]
                self.assertEqual(r["status"],"generator_error")
                self.assertEqual(r["error_type"],"AssertionError")
                self.assertEqual(r["line"],3)
                self.assertEqual(r["reason"],"expected n > 8")
                self.assertIn("tests were not run",content["protocol_feedback"])
                self.assertEqual(content["failed_hypotheses"],[])
                return reply({"finish":True})
            with patch("agent.generator._request",side_effect=generated_error) as request, \
                 patch("sandbox.checker.run") as runner:
                run_loop(s,quota=Quota(root/"quota.json"),chat=chat,max_rounds=2,
                         allow_rag=False,allow_coverage=False)
                runner.assert_not_called()
                request.assert_called_once()
            self.assertEqual(len(requests),2)
            self.assertEqual(s.state["tests"],0)
            self.assertFalse(s.solved)
            self.assertEqual(s.store.records,[])
            rows=[json.loads(line) for line in
                  (s.state_path.parent/"rounds.jsonl").read_text().splitlines()]
            self.assertTrue(any(r.get("test_plan")==BOUNDARY_PLAN and r.get("advisory") for r in rows))

    def test_tiny_complexity_then_repeated_family_then_larger_family(self):
        with TemporaryDirectory() as d:
            root=Path(d);s=session(root);requests=[]
            def chat(req,**kw):
                content=json.loads(req[1]["content"]);requests.append(content)
                i=len(requests)
                if i>1:
                    feedback=content["protocol_feedback"]
                    self.assertIn("No failure confirmed on these inputs",feedback)
                    self.assertIn("do not disprove",feedback)
                    if i==2:
                        self.assertIn("legal boundary/large",feedback)
                    if i==3:
                        self.assertIn("Repeated hypothesis without a new test_family",feedback)
                    if i==4:
                        self.assertNotIn("Repeated hypothesis",feedback)
                        return reply({"finish":True})
                p=dict(COMPLEXITY_PLAN)
                if i==3:
                    p["test_family"]="boundary 48..64 elements"
                # Different tiny valid inputs are still the same declared family.
                sizes={1:(2,3),2:(4,5),3:(48,64)}[i]
                return reply({"hypothesis":"Nested loops may be too slow",**p,
                              "calls":[{"tool":"try_tests","args":{
                                  "inputs":[{"stdin":array_case(n)} for n in sizes],
                                  "stop_on_hit":False}}]})
            def runner(code,language,stdin,**kw):
                self.assertTrue(valid_array(stdin))
                return {"status":"OK","stdout":stdin.split()[0]+"\n","stderr":""}
            with patch("sandbox.checker.run",side_effect=runner):
                run_loop(s,quota=Quota(root/"quota.json"),chat=chat,max_rounds=4,
                         allow_rag=False,allow_coverage=False)
            self.assertEqual(len(requests),4)
            self.assertFalse(s.solved)
            self.assertEqual(s.state["tests"],6)
            self.assertTrue(all(r["status"]=="passed" for r in s.store.records))
            self.assertEqual(len(s.state["recent_test_plans"]),3)

    def test_repeat_memory_is_bounded_and_only_for_attempts(self):
        state={"last_hypothesis":"  Same hypothesis  ","last_test_plan":dict(BOUNDARY_PLAN)}
        self.assertEqual(plan_feedback(state,[observation("budget",{"status":"ok"})]),"")
        self.assertNotIn("recent_test_plans",state)
        attempt=observation("try_tests",{"status":"checked","counts":{"valid":1,"passed":1}})
        self.assertEqual(plan_feedback(state,[attempt]),"")
        state["last_hypothesis"]="same HYPOTHESIS"
        self.assertIn("Repeated hypothesis",plan_feedback(state,[attempt]))
        for i in range(10):
            state["last_test_plan"]["test_family"]="family "+str(i)
            self.assertNotIn("Repeated hypothesis",plan_feedback(state,[attempt]))
        self.assertEqual(len(state["recent_test_plans"]),4)

    @unittest.skipUnless(os.environ.get("AVITOHACK_TEST_PLAN_DOCKER")=="1","opt-in real Docker regression")
    def test_real_docker_rejects_unreached_asserted_boundary(self):
        cases,info=generate(BOUNDARY_CODE,0,1)
        self.assertIsNone(cases)
        self.assertEqual(info.get("error_type"),"AssertionError",info)
        self.assertEqual(info["reason"],"expected n > 8")


if __name__=="__main__":
    unittest.main()
