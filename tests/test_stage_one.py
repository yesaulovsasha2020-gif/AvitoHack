"""Stage-1 regression coverage: no real model API or quota consumption."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent.bench import config_for,execute,fair_order,search_rounds,save_state,read_state,session_for
from agent.generator import generate
from agent.loop import run_loop
from agent.parallel import ParallelTask
from agent.quota import Quota
from agent.search_state import observation,remember_strategy,strategy_context
from agent.triage import parse_response,run as triage_run
from evaluation.dataset import Task
from evaluation.storage import RunStore


def task(n=5):
    return Task("981","Read x in 1..9. Output x.\n**Ввод**\n```\n1\n```\n",
        [{"id":f"981-{i}","language":"python","code":f"x=int(input());print(x) # source {i}"}
         for i in range(1,n+1)],
        {"validator":lambda s:len(s.split())==1 and s.strip() in tuple(map(str,range(1,10))),
         "oracle":lambda s:s.strip()+"\n","comparison":"tokens","time_limit_s":1,"memory_limit_mb":256},
        "stage-one-fixture")


def config(t,**kw):
    opts=dict(rag=False,coverage=False,diagnostics=False,random_tests=0,bootstrap_tests=0,
              rag_tests=0,first_rounds=1,max_rounds=1,task_seconds=60,finalize_seconds=2)
    opts.update(kw)
    return config_for({t.id:t},[t.id],None,False,**opts)


def reply(value):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(value)),finish_reason="stop")],
                           usage=SimpleNamespace(prompt_tokens=20,completion_tokens=10))


def runner(code,language,stdin,**kw):
    x=int(stdin)
    idx=int(code.rsplit(" ",1)[-1])
    return {"status":"OK","stdout":str(0 if idx in (1,2) and x==2 else x)+"\n","stderr":"","cpu_s":0.001}


def analyses(ids):
    return [{"solution_id":sid,"hypothesis":"Candidate "+sid,
             "failure_type":"logic","fault_line":"1","trigger":"boundary","test_family":"small"}
            for sid in ids]


class FirstLookTests(unittest.TestCase):
    def test_one_request_for_five_and_shared_check(self):
        with TemporaryDirectory() as d:
            root=Path(d)/"run"; t=task(); cfg=config(t)
            q=Quota(Path(d)/"quota.json"); calls=[]
            def chat(msgs,**kw):
                payload=json.loads(msgs[1]["content"]); calls.append(payload)
                self.assertEqual(payload["phase"],"shared_triage")
                self.assertEqual(len(payload["solutions"]),5)
                self.assertEqual(set(payload["solutions"][0]),{"id","language","code"})
                self.assertEqual(payload["problem"]["statement"],t.statement)
                self.assertNotIn("statement",payload["solutions"][0])
                return reply({"analyses":analyses([s["id"] for s in t.solutions]),"inputs":["2\n"]})
            with patch("sandbox.checker.run",side_effect=runner):
                result=execute(root,{t.id:t},cfg,q,chat=chat,notify=lambda _:None)
            self.assertEqual(len(calls),1)
            self.assertEqual(result["score"]["verified"],2)
            self.assertEqual(q.summary()["requests"],1)
            self.assertEqual([search_rounds(root,s["id"]) for s in t.solutions],[1]*5)
            self.assertTrue((root/"tasks/981/triage-requests.jsonl").exists())
            self.assertIn("model:triage:try_tests",(root/"checks.jsonl").read_text())
            self.assertIn("shared first look",(root/"timeline.md").read_text())
            self.assertEqual(result["run_usage"]["requests"],1)

    def test_partial_first_look_falls_back_only_for_missing_targets(self):
        with TemporaryDirectory() as d:
            root=Path(d)/"run"; t=task(); q=Quota(Path(d)/"q.json"); calls=[]
            def chat(msgs,**kw):
                payload=json.loads(msgs[1]["content"])
                if payload.get("phase")=="shared_triage":
                    calls.append("triage")
                    return reply({"analyses":analyses(["981-1","981-2"]),"inputs":[]})
                calls.append(payload["problem"]["id"])
                return reply({"finish":True,"hypothesis":"no additional test"})
            with patch("sandbox.checker.run",side_effect=runner):
                execute(root,{t.id:t},config(t),q,chat=chat,notify=lambda _:None)
            self.assertEqual(calls[0],"triage")
            self.assertCountEqual(calls[1:],["981-3","981-4","981-5"])

    def test_next_pass_gets_first_look_and_no_repayment_on_resume(self):
        with TemporaryDirectory() as d:
            root=Path(d)/"run"; t=task(); cfg=config(t,max_rounds=2)
            q=Quota(Path(d)/"q.json"); calls=[]
            def chat(msgs,**kw):
                payload=json.loads(msgs[1]["content"])
                if payload.get("phase")=="shared_triage":
                    calls.append("triage")
                    return reply({"analyses":analyses([s["id"] for s in t.solutions]),"inputs":[]})
                sid=payload["problem"]["id"]; calls.append(sid)
                self.assertEqual(payload["task_progress"]["first_look"]["hypothesis"],"Candidate "+sid)
                return reply({"finish":True})
            with patch("sandbox.checker.run",side_effect=runner):
                execute(root,{t.id:t},cfg,q,chat=chat,notify=lambda _:None)
                count=len(calls)
                execute(root,{t.id:t},cfg,q,chat=chat,notify=lambda _:None)
            self.assertEqual(count,6)
            self.assertEqual(len(calls),count)
            self.assertEqual(calls.count("triage"),1)

    def test_received_response_is_reused_without_request(self):
        with TemporaryDirectory() as d:
            root=Path(d)/"run"; root.mkdir();t=task();cfg=config(t)
            q=Quota(Path(d)/"q.json"); store=RunStore(root)
            state=read_state(root,t.id)
            state["triage"]={"status":"received","analyses":{"981-1":{"hypothesis":"prior"}},"input_ids":[store.save_input(t.id,"2\n")]}
            save_state(root,t.id,state)
            def unexpected(*a,**kw): self.fail("received response must not be paid again")
            with patch("sandbox.checker.run",side_effect=runner):
                self.assertEqual(triage_run(root,t,cfg,state,q,unexpected,time.monotonic()+50,lambda _:None),"ok")
            self.assertEqual(q.summary()["requests"],0)
            self.assertEqual(read_state(root,t.id)["triage"]["status"],"complete")
            self.assertEqual(sum(bool(RunStore(root).verified(t,s)) for s in t.solutions),2)

    def test_malformed_rows_and_bad_input_fallback(self):
        value={"analyses":[{"solution_id":"981-1","hypothesis":"ok"},
                 {"solution_id":"invalid","hypothesis":"bad"},{"solution_id":"981-2","hypothesis":None}],
               "inputs":[123]}
        a,i,e=parse_response(json.dumps(value),["981-1","981-2"])
        self.assertEqual(list(a),["981-1"]); self.assertEqual(i,[]);self.assertTrue(e)

    def test_ties_independent_of_list_order_and_quick_prefers_sibling(self):
        with TemporaryDirectory() as d:
            root=Path(d)/"run";t=task(3);ids=[s["id"] for s in t.solutions]
            self.assertEqual(fair_order(root,ids,t),fair_order(root,list(reversed(ids)),t))
            cfg=config(t,parallel_search=True);q=Quota(Path(d)/"q.json")
            ctx=ParallelTask(root,t,cfg,q,lambda _:None);ctx.deadline=time.monotonic()+50
            ctx.round_ceiling=1; primary=ctx.session(ids[0],"qwen"); calls=[]
            def chat(msgs,**kw):
                calls.append(json.loads(msgs[1]["content"])["problem"]["id"])
                return reply({"finish":True})
            with patch.object(ctx,"safe_step",return_value=False):
                ctx.quick(chat,primary)
            self.assertEqual(len(calls),1)
            self.assertNotEqual(calls[0],primary.id)


class GeneratorStageOneTests(unittest.TestCase):
    def test_common_aliases_and_complete_multiline_cases(self):
        for code,expected in [
            ("def gen(seed,cnt): return [str(seed+i)+'\\n' for i in range(cnt)]",["7\n","8\n","9\n"]),
            ("def gen(seed): return str(seed)+'\\n'+'body\\n'",["7\nbody\n","8\nbody\n","9\nbody\n"]),
            ("inputs=[str(seed)+'\\n','9\\n']; print('\\n'.join(inputs))",["7\n","9\n"]),
            ("def gen(): return '7\\nbody\\n'\nprint(gen())",["7\nbody\n"])]:
            cases,info=generate(code,7,3)
            self.assertEqual(cases,expected,info)
        cases,info=generate("print('1\\n2')",7,3)
        self.assertEqual(cases,["1\n2\n"]) # entire stdout is one candidate, never split lines
        self.assertEqual(info["mode"],"raw_stdout_single")

    def test_source_fence_and_quoted_source(self):
        source="def generate(seed,count): return [str(seed)]"
        for wrapped in (chr(96)*3+"python\n"+source+"\n"+chr(96)*3,json.dumps(source)):
            cases,info=generate(wrapped,7,1)
            self.assertEqual(cases,["7"],info)
            self.assertEqual(info["normalized_source"],source)

    def test_profile_contract_remains_explicit(self):
        code="def generate(seed,count,size=None,mode='random'): return [str(size)]"
        cases,info=generate(code,7,1,size=13,mode="stress")
        self.assertEqual(cases,["13"]);self.assertEqual(info["supported_profiles"],["size","mode"])
        cases,info=generate("def gen(seed): return str(seed)",7,1,size=3)
        self.assertIsNone(cases);self.assertIn("explicit size",info["reason"])

    def test_installed_generator_can_be_selected_by_id(self):
        from evaluation.dataset import digest
        with TemporaryDirectory() as d:
            root=Path(d);t=task(1);s=session_for(root,t,t.solutions[0]["id"],config(t),"manual",time.monotonic()+30)
            source="def generate(seed,count): return ['1\\n']"
            s.benchmark_generator=source;s.benchmark_generator_profiles=[]
            s.tools["stress_test"]="test"
            with patch("sandbox.checker.run",side_effect=runner),patch("agent.generator.generate",return_value=(["1\n"],{"supported_profiles":[]})) as gen:
                r=s.call("stress_test",{"generator_id":digest(source),"count":1})
                self.assertEqual(r["status"],"checked")
                self.assertEqual(r["generator_id"],digest(source))
                r=s.call("stress_test",{"generator_id":digest(source),"size":9})
                self.assertEqual(r["status"],"invalid_tool_call")
                self.assertEqual(gen.call_count,1)


class StrategyTests(unittest.TestCase):
    def test_repeated_hypotheses_and_new_family(self):
        s={"last_hypothesis":"Subtract two points without checking remaining score",
           "last_test_plan":{"fault_line":"25","failure_type":"logic","trigger":"negative remaining score","test_family":"tiny"},
           "rounds":1}
        o=observation("try_tests",{"status":"checked","counts":{"valid":4,"passed":4}})
        self.assertEqual(remember_strategy(s,[o]),"")
        s["last_hypothesis"]="Subtract two points without checking remaining score again";s["rounds"]=2
        self.assertIn("Switch",remember_strategy(s,[o]))
        self.assertEqual(strategy_context(s)[-1]["attempts"],2)
        self.assertEqual(strategy_context(s)[-1]["counts"]["valid"],8)
        s["last_test_plan"]["test_family"]="large random"
        self.assertEqual(remember_strategy(s,[o]),"")
        self.assertNotIn("strategy_change_required",s)

    def test_exact_broken_generator_not_executed_twice(self):
        with TemporaryDirectory() as d:
            root=Path(d);t=task(1);q=Quota(root/"q.json")
            s=session_for(root,t,t.solutions[0]["id"],config(t),"qwen",time.monotonic()+30)
            s.benchmark_context={};s.tools.pop("neighbor_search",None)
            requests=[]
            def chat(msgs,**kw):
                requests.append(json.loads(msgs[1]["content"]))
                return reply({"hypothesis":"bad serializer","calls":[{"tool":"generate_and_test","args":{"code":"def generate("}}]})
            with patch("agent.generator.generate",return_value=(None,{"status":"generator_error","error_type":"SyntaxError","reason":"broken"})) as gen:
                run_loop(s,quota=q,chat=chat,max_rounds=3,allow_rag=False,allow_coverage=False)
            self.assertEqual(gen.call_count,1)
            self.assertEqual(q.summary()["requests"],3)
            self.assertIn("strategy_change_required",requests[-1])
            self.assertIn("strategy_memory",requests[-1])
            self.assertEqual(s.state["strategy_history"][-1]["status"],"no_valid_evidence")

if __name__=="__main__":
    unittest.main()
