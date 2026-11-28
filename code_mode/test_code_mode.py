import json
import os
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from pathlib import Path

from code_mode import execute, ALLOWED_TOOLS, DESCRIPTION, MAX_BYTES
from anti_hash import tool_call, polynomial_hash
from agent.session import Session
from agent.loop import run_loop, messages
from agent.quota import Quota


def plan():
    return {"steps":[
        {"id":"h","tool":"find_hash_collision","args":{"base":31,"mod":101,"length":5}},
        {"id":"t","tool":"try_test","when":{"ref":["h","status"],"equals":"found"},
         "args":{"stdin":{"$concat":[{"$ref":["h","strings",0]},"\n",
                                      {"$ref":["h","strings",1]},"\n"]}}}
    ]}


class PlanTests(unittest.TestCase):
    def test_composition(self):
        def call(name,args):
            if name=="find_hash_collision":
                return tool_call(name,args)
            self.assertEqual(name,"try_test")
            a,b=args["stdin"].splitlines()
            self.assertNotEqual(a,b)
            self.assertEqual(polynomial_hash(a,31,101),polynomial_hash(b,31,101))
            return {"status":"verified","verdict":"WA","input_preview":args["stdin"]}
        r=execute(plan(),call)
        self.assertEqual(r["status"],"verified")
        self.assertEqual(r["verdict"],"WA")
        self.assertEqual([x["status"] for x in r["steps"]],["found","verified"])

    def test_not_found_skips_judge(self):
        called=[]
        def call(name,args):
            called.append(name)
            return {"status":"not_found"}
        r=execute(plan(),call)
        self.assertEqual(r["status"],"not_found")
        self.assertEqual(called,["find_hash_collision"])
        self.assertEqual(r["steps"][-1]["status"],"skipped")

    def test_math_only_not_verified(self):
        p={"steps":[plan()["steps"][0]]}
        self.assertEqual(execute(p,tool_call)["status"],"ok")
        self.assertEqual(execute(p,lambda *a:{"status":"verified"})["status"],"tool_error")

    def test_strict_candidate_policy_and_last_executed_tool(self):
        p={"steps":[{"id":"a","tool":"try_test","args":{"stdin":"a"}},
                    {"id":"b","tool":"try_test","args":{"stdin":"b"}}]}
        calls=[]
        def call(name,args):
            calls.append(args["stdin"])
            return {"status":"candidate"}
        execute(p,call,stop_on_candidate=False)
        self.assertEqual(calls,["a","b"])
        calls.clear()
        execute(p,call,stop_on_candidate=True)
        self.assertEqual(calls,["a"])
        r=execute(plan(),lambda *a:{"status":"not_found"})
        self.assertEqual(r["last_tool"],"find_hash_collision")

    def test_invalid_full_plan_no_side_effects(self):
        for tool in ("code_mode","get_coverage","search_examples","install_judge","__import__","run_solution"):
            p=plan()
            p["steps"][1]["tool"]=tool
            with self.subTest(tool=tool):
                self.assertEqual(execute(p,lambda *a:self.fail("must not execute"))["status"],"invalid_tool_call")
        for p in ({"steps":[]},{"steps":[plan()["steps"][0]]*5},
                  {"steps":[{"id":"a","tool":"try_test","args":{"stdin":{"$ref":["later"]}}}]},
                  {"steps":[{"id":"a","tool":"try_test","args":{"stdin":"x"*MAX_BYTES}}]},
                  {"steps":[{"id":"a","tool":"try_test","args":{"stdin":{"$eval":"1+1"}}}]}):
            self.assertEqual(execute(p,lambda *a:self.fail("must not execute"))["status"],"invalid_tool_call")

    def test_bad_path_and_nonstring_concat(self):
        for expr in ({"$ref":["h","missing"]},{"$concat":[{"$ref":["h","attempts"]}]}):
            p=plan()
            p["steps"][1]["args"]={"stdin":expr}
            r=execute(p,tool_call)
            self.assertEqual(r["status"],"invalid_tool_call")
            self.assertEqual(len(r["steps"]),1)

    def test_expansion_bounded(self):
        p=plan()
        p["steps"][1]["args"]={"stdin":{"$concat":[{"$ref":["h","strings",0]}]*64}}
        def cb(name,args):
            self.assertEqual(name,"find_hash_collision")
            return {"status":"found","strings":["a"*1000,"b"],"attempts":1}
        self.assertEqual(execute(p,cb)["status"],"invalid_tool_call")

    def test_budget_and_deadline(self):
        calls=[]
        def cb(name,args):
            calls.append(name)
            return tool_call(name,args)
        r=execute(plan(),cb,available=lambda:not calls)
        self.assertEqual(r["status"],"budget_exceeded")
        self.assertEqual(len(calls),1)
        ticks=iter([0,13])
        r=execute(plan(),lambda *a:self.fail("deadline"),clock=lambda:next(ticks))
        self.assertEqual(r["status"],"budget_exceeded")

    def test_terminal_stop_and_isolation(self):
        p=plan()
        p["steps"].append({"id":"later","tool":"try_test","args":{"stdin":"test"}})
        called=[]
        def cb(name,args):
            called.append(name)
            if name=="find_hash_collision":
                return tool_call(name,args)
            return {"status":"verified","verdict":"WA"}
        self.assertEqual(execute(p,cb)["status"],"verified")
        self.assertEqual(len(called),2)
        self.assertEqual(execute({"steps":[p["steps"][1]]},cb)["status"],"invalid_tool_call")
        self.assertEqual(execute(plan(),cb,enabled={"try_test"})["status"],"invalid_tool_call")

    def test_description_example(self):
        start=DESCRIPTION.index("Example ")+len("Example ")
        obj,end=json.JSONDecoder().raw_decode(DESCRIPTION[start:])
        self.assertEqual(execute(obj,lambda n,a: tool_call(n,a) if n!="try_test"
                                 else {"status":"passed"})["status"],"passed")


class SessionIntegration(unittest.TestCase):
    def test_disabled_default_and_resume_config(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.dict("os.environ",{"AVITOHACK_CODE_MODE":"0"}):
                s=Session(d,"2-1",share=False)
                self.assertNotIn("code_mode",s.tools)
                self.assertEqual(s.call("code_mode",plan())["status"],"invalid_tool_call")
            with patch.dict("os.environ",{"AVITOHACK_CODE_MODE":"1"}):
                with self.assertRaises(ValueError):
                    Session(d,"2-1",share=False)

    def test_calls_and_mock_qwen_one_round(self):
        with tempfile.TemporaryDirectory() as d, patch.dict("os.environ",{"AVITOHACK_CODE_MODE":"1"}):
            path=Path(d)
            s=Session(path/"run","2-1",mode="qwen",share=False,max_calls=5,max_tests=2)
            quota=Quota(path/"quota.json",output_limit=100)
            calls=[]
            def chat(req,**kw):
                calls.append(req)
                ctx=json.loads(req[1]["content"])
                self.assertIn("code_mode",ctx["tools"])
                self.assertNotIn("get_coverage",ctx["tools"])
                self.assertNotIn("search_examples",ctx["tools"])
                self.assertNotIn("reference_code",ctx["problem"])
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                    content=json.dumps({"hypothesis":"synthetic protocol test","calls":[
                        {"tool":"code_mode","args":plan()}]})))],
                    usage=SimpleNamespace(prompt_tokens=100,completion_tokens=20))
            # Deliberately fake judge: test controller, not an actual counterexample.
            def check(judge,stdin,pending,**kw):
                a,b=stdin.splitlines()
                self.assertNotEqual(a,b)
                self.assertEqual(polynomial_hash(a,31,101),polynomial_hash(b,31,101))
                return {"2-1":{"status":"verified","verdict":"WA","actual":"YES","expected":"NO"}}
            with patch("evaluation.benchmark.check_all",side_effect=check):
                r=run_loop(s,quota=quota,chat=chat,max_rounds=2,max_tokens=50,
                           allow_rag=False,allow_coverage=False)
            self.assertEqual(r["status"],"verified")
            self.assertEqual(len(calls),1)
            self.assertEqual(s.state["calls"],3)
            self.assertEqual(s.state["tests"],1)
            self.assertEqual([x["tool"] for x in s.trace(3)],
                             ["find_hash_collision","try_test","code_mode"])
            self.assertEqual(quota.summary()["output"],20)
            again=Session(path/"run","2-1",mode="qwen",share=False,max_calls=5,max_tests=2)
            self.assertEqual(again.state["calls"],3)
            self.assertTrue(again.solved)

    def test_benchmark_plan_persists_opt_in(self):
        from agent.bench import config_for, session_for
        from evaluation.dataset import load_task
        import time
        tasks={"2":load_task("2")}
        with patch.dict("os.environ",{"AVITOHACK_CODE_MODE":"0"}):
            baseline=config_for(tasks,["2"],None,False)
        with patch.dict("os.environ",{"AVITOHACK_CODE_MODE":"1"}):
            enabled=config_for(tasks,["2"],None,False)
        self.assertNotIn("code_mode",baseline)
        self.assertIs(enabled["code_mode"],True)
        with tempfile.TemporaryDirectory() as d:
            with patch.dict("os.environ",{"AVITOHACK_CODE_MODE":"0"}):
                s=session_for(Path(d),tasks["2"],"2-1",enabled,"qwen",time.monotonic()+10)
                self.assertIn("code_mode",s.tools)
            with self.assertRaises(ValueError):
                session_for(Path(d),tasks["2"],"2-1",baseline,"qwen",time.monotonic()+10)

    def test_inner_calls_respect_budget(self):
        with tempfile.TemporaryDirectory() as d, patch.dict("os.environ",{"AVITOHACK_CODE_MODE":"1"}):
            s=Session(d,"2-1",share=False,max_calls=2)
            with patch("evaluation.benchmark.check_all") as judge:
                r=s.call("code_mode",plan())
                judge.assert_not_called()
            self.assertEqual(r["status"],"budget_exceeded")
            self.assertEqual(s.state["calls"],2)
            self.assertEqual(s.state["tests"],0)



@unittest.skipUnless(os.environ.get("AVITOHACK_TEST_CODE_MODE_DOCKER")=="1",
                     "opt-in real Docker regression")
class DockerIntegration(unittest.TestCase):
    def test_synthetic_hash_wa(self):
        from evaluation.external import load_manifest
        from agent.external import ExternalSession
        def src(code):
            return {"language":"python","code":code}
        validator=src("import sys,string\ns=sys.stdin.read().split()\nprint('VALID' if len(s)==2 and all(len(x)==5 and all(c in string.ascii_lowercase for c in x) for x in s) else 'INVALID')")
        oracle=src("a=input(); b=input(); print('YES' if a==b else 'NO')")
        buggy=src("def h(s):\n r=0\n for c in s: r=(31*r+ord(c))%101\n return r\na=input(); b=input(); print('YES' if h(a)==h(b) else 'NO')")
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"manifest.json"
            p.write_text(json.dumps({"problems":[{"id":"71","statement":
                "Read two lowercase strings of length five; print YES iff equal.",
                "comparison":"tokens","samples":[{"stdin":"abcde\nabcde\n","stdout":"YES\n"}],
                "validator":validator,"oracle":oracle,
                "solutions":[{"id":"71-1",**buggy}]}]}))
            task=load_manifest(p,trust_judge=True)["71"]
            s=ExternalSession(Path(d)/"run","71-1",task=task,share=False,code_mode=True)
            result=s.call("code_mode",plan())
            self.assertEqual(result["status"],"verified",result)
            self.assertEqual(result["verdict"],"WA")
            self.assertTrue(s.solved)
            self.assertEqual(s.state["tests"],1)

if __name__=="__main__":
    unittest.main()
