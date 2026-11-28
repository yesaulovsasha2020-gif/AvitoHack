"""Model-facing tests for new math tools; never call a real API."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from agent.loop import messages,run_loop
from agent.quota import Quota
from agent.search_state import observation,record_round
from agent.session import Session
from evaluation.dataset import load_task
from test_audit_feedback import action,reply

CASES=[
    ("math_operation",{"op":"solve_congruence","a":6,"b":8,"modulus":14},
     {"first":6,"step":7,"count":2}),
    ("hashmap_attack",{"bucket_count":17,"count":10,"max_key":200},
     {"first_key":0,"step":17,"last_key":153,"count":10}),
    ("hash_preimage",{"base":31,"modulus":101,"alphabet":"ab","target":97,"max_length":1},
     {"matches":["a"],"match_count":1,"truncated":False}),
]


def task():
    t=load_task("2")
    return replace(t,statement="Find integer keys and polynomial hash modulo a prime. gcd and unordered_map.",
                   solutions=[dict(s,code="# hash1 mod1 uint64_t unordered_map xor gcd\nprint(0)") for s in t.solutions])


class ExtensionSessionTests(unittest.TestCase):
    def test_parallel_roles_preserve_all_math_tools_then_ordinary_judge(self):
        from agent.parallel import ParallelTask
        from test_parallel_search import task as fixture,config
        for compact in (False,True):
            for role in (None,'quick'):
                with self.subTest(compact=compact,role=role),TemporaryDirectory() as d:
                    root=Path(d);t=fixture()
                    t=replace(t,statement=t.statement+' gcd unordered_map polynomial hash',
                              solutions=[dict(s,code=s['code']+' # gcd unordered_map') for s in t.solutions])
                    q=Quota(root/'quota.json');cfg=config(t,parallel_llms=1,compact_tools=compact)
                    ctx=ParallelTask(root/'run',t,cfg,q,lambda _:None);ctx.deadline=time.monotonic()+50
                    s=ctx.session('979-1','qwen',role);s.benchmark_context={};requests=[]
                    def chat(req,**kw):
                        p=json.loads(req[1]['content']);requests.append(p)
                        for name,_,_ in CASES:self.assertIn(name,p['tools'])
                        if len(requests)==1:
                            return reply({'hypothesis':'Compute exact fragments','calls':[
                                {'tool':name,'args':args} for name,args,_ in CASES]})
                        self.assertEqual(ctx.store.records,[])
                        self.assertFalse(s.solved)
                        self.assertEqual(p['pending_evidence']['tool'],'hash_preimage')
                        self.assertTrue(all(r['result']['advisory'] for r in p['recent_attempts']))
                        return action('try_tests',{'inputs':[{'stdin':'2\n'}]})
                    def run(code,language,stdin,**kw):
                        x=int(stdin)
                        return {'status':'OK','stdout':str(0 if x==2 else x)+'\n','stderr':'','cpu_s':.001}
                    with patch.object(ctx,'safe_step',return_value=False),patch('sandbox.checker.run',side_effect=run):
                        result=run_loop(s,quota=q,chat=ctx.wrap(chat,s),max_rounds=2,deadline=ctx.deadline,
                                        allow_rag=False,allow_coverage=False,allow_diagnostics=False)
                    self.assertEqual(result['status'],'verified')
                    self.assertEqual(len(requests),2);self.assertEqual(q.summary()['uncertain'],0)
                    self.assertTrue(all(r['strategy'].endswith(':try_tests') for r in ctx.store.records))

    def test_relevance_and_old_tools_preserved(self):
        with TemporaryDirectory() as d:
            s=Session(d,"2-1",task=task())
            p=json.loads(messages(s)[1]["content"])
            for name in ("find_hash_collision","find_double_hash_collision","math_operation","hashmap_attack","hash_preimage"):
                self.assertIn(name,p["tools"])
            self.assertLessEqual(len(p["math_hints"]),4)
        t=replace(task(),statement="Read an integer.",solutions=[dict(s,code="print(1)") for s in task().solutions])
        with TemporaryDirectory() as d:
            s=Session(d,"2-1",task=t)
            for name,args,_ in CASES:
                self.assertNotIn(name,s.tools)
                self.assertEqual(s.call(name,args)["status"],"invalid_tool_call")
            self.assertFalse(s.solved)
            self.assertEqual(s.store.records,[])

    def test_every_tool_survives_next_mock_request_without_judge_claim(self):
        for name,args,expected in CASES:
            with self.subTest(tool=name), TemporaryDirectory() as d:
                root=Path(d)
                s=Session(root/"run","2-1",task=task(),mode="qwen")
                s.benchmark_context={}
                s.state["auto_neighbors"]=True
                calls=[]
                before=s.budget()
                def chat(req,**kw):
                    payload=json.loads(req[1]["content"])
                    calls.append(payload)
                    self.assertIn(name,payload["tools"])
                    self.assertNotIn("diagnose",payload["tools"])
                    if len(calls)==1:
                        return action(name,args)
                    return reply({"finish":True})
                q=Quota(root/"mock-quota.json")
                with patch("sandbox.checker.run",side_effect=AssertionError("math must not run a target")) as run:
                    run_loop(s,quota=q,chat=chat,max_rounds=2,
                             allow_rag=False,allow_coverage=False,allow_diagnostics=False)
                    run.assert_not_called()
                self.assertEqual(len(calls),2)
                result=calls[1]["recent_attempts"][-1]["result"]
                for key,value in expected.items():
                    self.assertEqual(result[key],value,key)
                self.assertTrue(result["advisory"])
                self.assertEqual(calls[1]["pending_evidence"]["tool"],name)
                self.assertEqual(s.budget()["tests_left"],before["tests_left"])
                self.assertEqual(s.budget()["calls_left"],before["calls_left"]-1)
                self.assertFalse(s.solved)
                self.assertEqual(s.store.records,[])
                self.assertEqual(q.summary()["requests"],2)
                self.assertEqual(s.state.get("failed_hypotheses",[]),[])
                history=s.call("history",{"limit":1})
                for k,v in expected.items():
                    self.assertEqual(history["history"][0]["result"][k],v)

    def test_large_exact_result_paged_and_pending_survives_resume(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            s=Session(root,"2-1",task=task(),mode="qwen")
            s.benchmark_context={}
            a=2**4095
            result=s.call("math_operation",{"op":"solve_congruence","a":2,"b":2,"modulus":a})
            self.assertEqual(result["status"],"ok")
            ref=result["artifact"]["artifact_id"]
            record_round(s.state,[observation("math_operation",result)])
            pending=s.state["pending_evidence"].copy()
            s.save()
            for _ in range(4):
                s.call("history",{"limit":1})
            s=Session(root,"2-1",task=task(),mode="qwen")
            s.benchmark_context={}
            p=json.loads(messages(s)[1]["content"])
            self.assertEqual(p["pending_evidence"],pending)
            r=next(x["result"] for x in p["recent_attempts"] if x["tool"]=="math_operation")
            self.assertEqual(r["artifact"]["artifact_id"],ref)
            offset=0
            pieces=[]
            while offset is not None:
                page=s.call("get_artifact",{"artifact_id":ref,"offset":offset})
                self.assertEqual(page["status"],"ok")
                pieces.append(page["content"])
                offset=page["next_offset"]
            full=json.loads("".join(pieces))
            self.assertEqual(full["first"],1)
            self.assertEqual(full["step"],a//2)
            self.assertEqual(full["count"],2)
            self.assertEqual(full["solutions_preview"],[1,1+a//2])
            self.assertEqual(s.store.records,[])
            self.assertFalse(s.solved)

    def test_incomplete_preimage_is_not_prepared_evidence(self):
        with TemporaryDirectory() as d:
            s=Session(d,"2-1",task=task())
            r=s.call("hash_preimage",{"base":31,"modulus":101,"alphabet":"ab","target":100,
                    "max_length":5,"max_candidates":1})
            self.assertTrue(r["truncated"])
            self.assertEqual(r["status"],"not_found")
            o=observation("hash_preimage",r)
            self.assertNotIn("evidence_id",o)
            self.assertFalse(o["tested"])
