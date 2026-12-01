import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from zipfile import ZipFile

from agent.bench import config_for,execute,scope_for,scope_root,parse_setup
from agent.launch import task_map,manifest_from_folder,export_run
from agent.quota import Quota,QuotaExceeded
from evaluation.dataset import DATA
from evaluation.external import load_manifest
from test_external_agent import fixture,VALIDATOR,ORACLE,SRC


def reply(value,output=10):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content=json.dumps(value)))],usage=SimpleNamespace(prompt_tokens=20,completion_tokens=output))


class BenchmarkTests(unittest.TestCase):
    def config(self,tasks,ids,manifest=None,trust=False,**options):
        defaults=dict(random_tests=0,bootstrap_tests=0,rag_tests=0,rag=False,coverage=False,
                      first_rounds=1,max_rounds=2,max_tokens=50,auto_seconds=60,max_time=60,shared_triage=False)
        return config_for(tasks,ids,manifest,trust,**(defaults|options))

    def test_nested_generator_response(self):
        value=parse_setup(json.dumps({"validator":None,"generator":{"code":"print('[]')"}}))
        self.assertEqual(value["generator"],"print('[]')")

    def test_combined_quota_across_benchmark_directories(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)/"quota.json"
            q=Quota(path,output_limit=10000)
            # Previous unrelated development requests do not count against this benchmark.
            key,_=q.reserve([],100)
            q.settle(key,{"prompt_tokens":100,"completion_tokens":20})
            with patch("agent.quota.BENCHMARK_TOTAL_LIMIT",1300):
                key,_=q.reserve([],100,scopes={"benchmark:old":{}})
                q.settle(key,{"prompt_tokens":600,"completion_tokens":100})
                q=Quota(path,output_limit=10000)
                key,cap=q.reserve([],1000,scopes={"benchmark:new":{}})
                self.assertEqual(cap,86)
                q.settle(key)
                self.assertEqual(q.benchmark_summary()["total"],1300)
                self.assertEqual(q.benchmark_summary()["left"],0)
                with self.assertRaisesRegex(QuotaExceeded,"combined benchmark"):
                    q.reserve([],1,scopes={"benchmark:third":{}})
    def test_combined_task_scope(self):
        with tempfile.TemporaryDirectory() as name:
            q=Quota(Path(name)/"quota.json")
            limits={"benchmark:run:task:1":{"total":700}}
            key,cap=q.reserve([],1000,scopes=limits)
            self.assertEqual(cap,186)
            q.settle(key)
            with self.assertRaisesRegex(QuotaExceeded,"scope total"):
                q.reserve([],1,scopes=limits)
            self.assertEqual(q.benchmark_summary()["total"],700)

    def test_generator_only_accepts_raw_python(self):
        code="import json\nprint(json.dumps(['1']))"
        self.assertEqual(parse_setup(code,generator_only=True),{"generator":code})
        self.assertEqual(parse_setup(chr(96)*3+"python\n"+code+"\n"+chr(96)*3,generator_only=True),{"generator":code})
        with self.assertRaises(ValueError):
            parse_setup(code)
        with self.assertRaises(SyntaxError):
            parse_setup("not valid python !",generator_only=True)

    def test_calibrated_task_estimate_preserves_global_reserve(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as name:
            q=Quota(Path(name)/"quota.json")
            msgs=[{"role":"user","content":"a"*10000}]
            scope="benchmark:test:task:1"
            key,cap=q.reserve(msgs,500,scopes={scope:{"total":7500}})
            self.assertEqual(cap,500)
            # Uncertain reservations retain the full byte bound.
            self.assertGreater(q.scoped_summary(scope)["input"],10000)
            q.settle(key,{"prompt_tokens":2500,"completion_tokens":200})
            self.assertEqual(q.scoped_summary(scope)["input"],2500)
            with patch("agent.quota.BENCHMARK_TOTAL_LIMIT",12000):
                with self.assertRaisesRegex(QuotaExceeded,"combined benchmark"):
                    q.reserve(msgs,500,scopes={"benchmark:new:task:2":{"total":7500}})

    def test_scopes_are_persistent_and_atomic(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)/"quota.json"
            q=Quota(path,output_limit=1000)
            scopes={"task":{"output":60},"solution":{"output":30}}
            key,cap=q.reserve([{"role":"user","content":"test"}],100,scopes=scopes)
            self.assertEqual(cap,30)
            q.settle(key,{"prompt_tokens":12,"completion_tokens":20})
            q=Quota(path,output_limit=1000)
            key,cap=q.reserve([],100,scopes=scopes)
            self.assertEqual(cap,10)
            q.settle(key)
            self.assertEqual(q.scoped_summary("solution")["output"],30)
            with self.assertRaisesRegex(QuotaExceeded,"scope output: solution"):
                q.reserve([],1,scopes=scopes)
            key,cap=q.reserve([],100,scopes={"task":{"output":60},"other":{"output":100}})
            self.assertEqual(cap,30)
            q.settle(key)
            self.assertEqual(q.scoped_summary("task")["output"],60)
            self.assertEqual(q.scoped_summary("task")["uncertain"],2)

    def test_round_robin_and_resume_and_task_isolation(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)/"run"
            tasks=task_map()
            cfg=self.config(tasks,["2","4"])
            q=Quota(Path(name)/"quota.json",output_limit=5000)
            calls=[]
            def chat(messages,**kwargs):
                self.assertEqual(kwargs["response_format"],{"type":"json_object"})
                from evaluation.storage import RunStore
                self.assertEqual({r["problem_id"] for r in RunStore(root).records},{"2","4"})
                p=json.loads(messages[1]["content"])
                self.assertNotIn("reference_code",p["problem"])
                self.assertIn("token_budgets",p["task_progress"])
                sid=p["problem"]["id"]
                calls.append(sid)
                if sid.startswith("2-"):
                    return reply({"hypothesis":"test repeated input","calls":[{"tool":"try_test","args":{"stdin":"12\n14\n"}}]})
                return reply({"finish":True,"hypothesis":"no hypothesis"})
            r=execute(root,tasks,cfg,q,chat=chat,notify=lambda _:None)
            self.assertEqual(r["stop_reason"],"complete")
            self.assertEqual(calls[:5],["2-1","2-2","2-3","2-4","2-5"])
            self.assertEqual(calls[5:10],["4-1","4-2","4-3","4-4","4-5"])
            self.assertTrue(all(x.startswith("2-") for x in calls[10:]))
            self.assertEqual(r["run_usage"]["requests"],len(calls))
            self.assertTrue((root/"report.md").exists())
            from unittest.mock import patch
            from contextlib import redirect_stdout
            import io
            from agent.bench import cli
            with patch("agent.bench.Quota",wraps=Quota) as constructor, redirect_stdout(io.StringIO()):
                cli(["report","--run",str(root)])
            self.assertEqual(Path(constructor.call_args.args[0]),q.path.resolve())
            self.assertIn("model:try_tests",r["tools"])
            self.assertIn("auto:try_tests",r["tools"])
            request=(root/"sessions/qwen/2-1/requests.jsonl").read_text()
            self.assertIn("Analyze the actual submitted code",request)
            self.assertNotIn("reference_code",request)
            count=len(calls)
            r2=execute(root,tasks,cfg,q,chat=chat,notify=lambda _:None)
            self.assertEqual(len(calls),count)
            self.assertEqual(r2["run_usage"],r["run_usage"])
            with self.assertRaises(ValueError):
                execute(root,tasks,dict(cfg,max_rounds=3),q,chat=chat)
            with self.assertRaisesRegex(ValueError,"quota ledger changed"):
                execute(root,tasks,cfg,Quota(Path(name)/"other-quota.json"),chat=chat)

    def test_shared_generator_and_skip_solved_targets(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)/"run"
            tasks=task_map()
            cfg=self.config(tasks,["2"],random_tests=4,batch=4,max_rounds=1)
            q=Quota(Path(name)/"quota.json",output_limit=10000)
            called=[]
            def chat(messages,**kwargs):
                p=json.loads(messages[1]["content"])
                if "requested" in p:
                    self.assertEqual(kwargs["response_format"],{"type":"json_object"})
                    state=json.loads((root/"tasks/2/state.json").read_text())
                    self.assertIn("bootstrap",state["auto_completed"])
                    self.assertIn("rag",state["auto_completed"])
                    called.append("setup")
                    self.assertFalse(p["requested"]["validator"])
                    self.assertTrue(p["requested"]["generator"])
                    self.assertNotIn("problem",p)
                    return reply({"generator":"import json\nprint(json.dumps(['1\\n1\\n','7\\n7\\n','213\\n413\\n','1\\n2\\n'][:count]))"})
                called.append(p["problem"]["id"])
                return reply({"finish":True,"hypothesis":"stop"})
            r=execute(root,tasks,cfg,q,chat=chat,notify=lambda _:None)
            self.assertEqual(called.count("setup"),1)
            self.assertEqual(r["tasks"]["2"]["solutions"]["2-1"]["status"],"verified")
            self.assertNotIn("2-1",called)
            self.assertIn("auto:stress_test",r["tools"])
            self.assertEqual(r["tools"]["model:install_generator"],1)
            self.assertEqual(r["tools"]["model:install_generator_attempt"],1)
            self.assertTrue((root/"tasks/2/generator.py").is_file())
            self.assertEqual(r["tasks"]["2"]["solutions"]["2-1"]["first_verified_strategy"],"auto:random:stress_test")
            exported=export_run(root,{"2":tasks["2"]},"local")
            self.assertGreaterEqual(exported["count"],1)

    def test_external_supplied_reference_provisional_validator(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            f=fixture(path/"manifest.json")
            data=json.loads(f.read_text())
            data["problems"][0]["oracle"]=SRC(ORACLE)
            f.write_text(json.dumps(data))
            tasks=load_manifest(f,trust_judge=True)
            cfg=self.config(tasks,["71"],str(f),True,random_tests=2,batch=2,max_rounds=1, constraint_validator=False)
            q=Quota(path/"quota.json",output_limit=10000)
            called=[]
            def chat(messages,**kwargs):
                p=json.loads(messages[1]["content"])
                called.append(p)
                self.assertTrue(p["requested"]["validator"])
                self.assertNotIn(ORACLE,json.dumps(messages))
                return reply({"validator":VALIDATOR,
                              "generator":"import json;print(json.dumps(['1 9\\n','3 2\\n'][:count]))"})
            r=execute(path/"run",tasks,cfg,q,chat=chat,notify=lambda _:None)
            self.assertEqual(len(called),1)
            self.assertEqual(r["score"],{"verified":0,"candidate":1,"unsolved":0,"total":1})
            self.assertEqual(r["tools"]["model:install_judge"],1)
            self.assertEqual(export_run(path/"run",tasks,"external")["verified"],0)
            candidate=export_run(path/"run",tasks,"external",True)
            self.assertEqual(candidate["candidates"],1)
            self.assertEqual(candidate["entries"]["71-1.in"]["evidence"]["expected_source"],"trusted_oracle")

    def test_import_reference_only_explicitly(self):
        d=manifest_from_folder(DATA,2,256,include_reference=True,default_comparison="tokens")
        self.assertEqual(len(d["problems"]),10)
        self.assertTrue(all("oracle" in t and len(t["solutions"])==5 for t in d["problems"]))
        self.assertEqual(d["problems"][2]["time_limit_s"],.5)
        self.assertEqual(d["problems"][0]["comparison"],"tokens")

    def test_api_error_resume(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)/"run"
            tasks=task_map()
            cfg=self.config(tasks,["2"],max_rounds=1)
            q=Quota(Path(name)/"quota.json",output_limit=10000)
            def fail(messages,**kwargs):
                raise RuntimeError("offline")
            r=execute(root,tasks,cfg,q,chat=fail,notify=lambda _:None)
            self.assertEqual(r["stop_reason"],"api_error")
            self.assertEqual(r["run_usage"]["uncertain"],1)
            called=[]
            def resume(messages,**kwargs):
                called.append(json.loads(messages[1]["content"])["problem"]["id"])
                return reply({"finish":True,"hypothesis":"no test"})
            r=execute(root,tasks,cfg,q,chat=resume,notify=lambda _:None)
            self.assertEqual(r["stop_reason"],"complete")
            self.assertIn("2-1",called)
            self.assertEqual(r["run_usage"]["uncertain"],1)
            errors=(root/"sessions/qwen/2-1/rounds.jsonl").read_text()
            self.assertIn("api_error",errors)

    def test_resume_mid_global_pass_before_deeper_search(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)/"run"
            tasks=task_map()
            cfg=self.config(tasks,["2","4"],diagnostics=False)
            quota=Quota(Path(name)/"quota.json",output_limit=20000)
            calls=[]
            def first(messages,**kwargs):
                sid=json.loads(messages[1]["content"])["problem"]["id"]
                calls.append(sid)
                if sid.startswith("4-"):
                    raise RuntimeError("temporary outage")
                return reply({"calls":[{"tool":"budget","args":{}}]})
            self.assertEqual(execute(root,tasks,cfg,quota,chat=first,notify=lambda _:None)["stop_reason"],"api_error")
            self.assertEqual(calls,["2-1","2-2","2-3","2-4","2-5","4-1"])
            resumed=[]
            def later(messages,**kwargs):
                sid=json.loads(messages[1]["content"])["problem"]["id"]
                resumed.append(sid)
                return reply({"finish":True})
            result=execute(root,tasks,cfg,quota,chat=later,notify=lambda _:None)
            self.assertEqual(resumed[:5],["4-1","4-2","4-3","4-4","4-5"])
            self.assertEqual(resumed[5:],["2-1","2-2","2-3","2-4","2-5"])
            self.assertEqual(result["run_usage"]["uncertain"],1)

    def test_reject_solution_selector_and_missing_reference(self):
        tasks=task_map()
        with self.assertRaises(ValueError):
            self.config(tasks,["2-1"])
        with tempfile.TemporaryDirectory() as name:
            f=fixture(Path(name)/"manifest.json")
            with self.assertRaisesRegex(ValueError,"requires an organizer-supplied reference"):
                self.config(load_manifest(f),["71"],str(f))

    def test_setup_api_failure_preserves_the_only_setup_round(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)/"run"
            tasks=task_map()
            cfg=self.config(tasks,["2"],random_tests=2,setup_rounds=1,diagnostics=False)
            quota=Quota(Path(name)/"quota.json",output_limit=20000)
            def fail(*args,**kwargs):
                raise RuntimeError("temporary setup failure")
            self.assertEqual(execute(root,tasks,cfg,quota,chat=fail,notify=lambda _:None)["stop_reason"],"api_error")
            state=json.loads((root/"tasks/2/state.json").read_text())
            self.assertEqual(state["setup_rounds"],0)
            setup_calls=[]
            def resume(messages,**kwargs):
                content=json.loads(messages[1]["content"])
                if "requested" in content:
                    setup_calls.append(1)
                    return reply({"generator":"import json;print(json.dumps(['12\\n14\\n','7\\n9\\n'][:count]))"})
                return reply({"finish":True})
            execute(root,tasks,cfg,quota,chat=resume,notify=lambda _:None)
            self.assertEqual(setup_calls,[1])
            self.assertTrue((root/"tasks/2/generator.py").exists())
            self.assertEqual(quota.summary()["uncertain"],1)

    def test_unseen_task_diagnostics_then_ordinary_verification_and_export(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            manifest={"problems":[{"id":"901","statement":"Read one integer x, 1 <= x <= 9. Print floor(7/x).",
                "comparison":"tokens","samples":[{"stdin":"1\n","stdout":"7\n"}],
                "oracle":SRC("# PRIVATE_REFERENCE\nprint(7//int(input()))"),
                "validator":SRC("import sys\ns=sys.stdin.read().split()\nprint('VALID' if len(s)==1 and s[0].isdigit() and 1<=int(s[0])<=9 else 'INVALID')"),
                "solutions":[{"id":"901-1",**SRC("x=int(input());print(7//x if x==1 else 0)")}]}]}
            f=path/"manifest.json";f.write_text(json.dumps(manifest))
            tasks=load_manifest(f,trust_judge=True)
            cfg=self.config(tasks,["901"],str(f),True,diagnostics=True,max_rounds=1)
            seen=[]
            def chat(messages,**kwargs):
                seen.append(messages)
                payload=json.loads(messages[1]["content"])
                self.assertIn("diagnose",payload["tools"])
                self.assertIn("python_ast",json.dumps(payload))
                self.assertNotIn("PRIVATE_REFERENCE",json.dumps(messages))
                return reply({"hypothesis":"The branch ignores x > 1","calls":[
                    {"tool":"diagnose","args":{"inputs":[{"stdin":"2\n"}]}},
                    {"tool":"try_test","args":{"stdin":"2\n"}}]})
            root=path/"run"
            result=execute(root,tasks,cfg,Quota(path/"quota.json"),chat=chat,notify=lambda _:None)
            self.assertEqual(result["score"],{"verified":1,"candidate":0,"unsolved":0,"total":1})
            self.assertEqual(len(seen),1)
            exported=export_run(root,tasks,"external")
            self.assertEqual(exported["verified"],1)
            with ZipFile(root/"submission.zip") as z:
                self.assertEqual(z.namelist(),["901-1.in"])
