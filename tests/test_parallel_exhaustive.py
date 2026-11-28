"""Finite search and overlap with a reserved mock API request."""
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent.bench import (config_for, execute, exhaustive_state, exhaustive_step,
                         exhaustive_tail, session_for, targeted_request)
from agent.exhaustive import families, next_cases
from agent.loop import run_loop
from agent.quota import Quota
from evaluation.dataset import Task
from evaluation.storage import RunStore


FIRST="x=int(input()); print(0 if x==2 else x)"
SECOND="x=int(input()); print(0 if x==3 else x)"


def valid(text):
    return text.split() in (["1"],["2"],["3"])


def task(pid="971",two=False):
    sols=[{"id":pid+"-1","language":"python","code":FIRST}]
    if two:
        sols.append({"id":pid+"-2","language":"python","code":SECOND})
    return Task(pid,"Read integer x in 1..3. Output x.\n**Ввод**\n```\n1\n```\n",
                sols,{"validator":valid,"oracle":lambda s:s.strip()+"\n","comparison":"tokens",
                      "time_limit_s":1,"memory_limit_mb":256},"synthetic-"+pid)


def config(tasks,**kw):
    opts=dict(rag=False,coverage=False,diagnostics=False,random_tests=0,
              bootstrap_tests=0,rag_tests=0,exhaustive_tests=12,exhaustive_batch=4,
              auto_seconds=60,max_time=60)
    opts.update(kw)
    return config_for(tasks,list(tasks),None,False,**opts)


def runner(code,language,stdin,**kw):
    if not valid(stdin):
        raise AssertionError("invalid input reached execution")
    x=int(stdin)
    wrong=(code==FIRST and x==2) or (code==SECOND and x==3)
    return {"status":"OK","stdout":str(0 if wrong else x)+"\n","stderr":""}


class FamilyTests(unittest.TestCase):
    def test_graph_and_vector_complete_finite_families(self):
        items=families(["3 2\n1 2\n2 3\n","2\n1 2\n"])
        names={f.name:f for f in items}
        for name,count in (("graph:4:undirected",64),("graph:4:directed",4096),
                           ("vector:2",25),("vector:4",625)):
            f=names[name]
            self.assertEqual(f.count,count)
            values={f.case(i) for i in range(f.count)}
            self.assertEqual(len(values),count)
        g=names["graph:4:directed"]
        for i in range(g.count):
            rows=g.case(i).splitlines()
            n,m=map(int,rows[0].split())
            self.assertEqual(n,4)
            self.assertEqual(m,len(rows)-1)
            e=[tuple(map(int,x.split())) for x in rows[1:]]
            self.assertEqual(len(set(e)),m)
            self.assertTrue(all(1<=u<=4 and 1<=v<=4 and u!=v for u,v in e))
        self.assertEqual(families(["x"*5000]),[])

    def test_cursor_resumes_without_losing_suffix(self):
        items=families(["1\n"])
        first,end,complete=next_cases(items,0,2)
        self.assertEqual([x[1] for x in first],["0\n","1\n"])
        self.assertFalse(complete)
        second,_,done=next_cases(items,end,16)
        self.assertEqual([x[1] for x in second],["2\n","-1\n","3\n"])
        self.assertTrue(done)
        self.assertEqual(next_cases([],0,1),([],0,True))


class ExhaustiveTests(unittest.TestCase):
    def test_shared_tail_checks_remaining_sibling_and_resumes_cursor(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"run"; t=task(two=True); cfg=config({t.id:t})
            with patch("sandbox.checker.run",side_effect=runner):
                self.assertTrue(exhaustive_step(root,t,cfg,time.monotonic()+10,lambda _:None))
                state=exhaustive_state(root,t.id)
                self.assertEqual(state["attempted"],3)
                self.assertEqual(state["cursor"],3)
                self.assertFalse(state["complete"])
                self.assertTrue(exhaustive_step(root,t,cfg,time.monotonic()+10,lambda _:None))
                self.assertFalse(exhaustive_step(root,t,cfg,time.monotonic()+10,lambda _:None))
            store=RunStore(root)
            self.assertEqual([len(store.verified(t,s)) for s in t.solutions],[1,1])
            self.assertFalse(any(r["solution_id"]==t.id+"-1" and r["input_hash"]==store.save_input(t.id,"3\n")
                                 for r in store.records))
            self.assertEqual(exhaustive_state(root,t.id)["attempted"],5)
            self.assertTrue(all("exhaustive_search" in r["strategy"] for r in store.records))

    def test_budget_and_deadline_and_default_off(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"run"; t=task()
            with patch("sandbox.checker.run",side_effect=runner) as run:
                self.assertFalse(exhaustive_step(root,t,config({t.id:t},exhaustive_tests=0),
                                                time.monotonic()+10,lambda _:None))
                cfg=config({t.id:t},exhaustive_tests=1)
                self.assertFalse(exhaustive_step(root,t,cfg,time.monotonic()-1,lambda _:None))
                self.assertTrue(exhaustive_step(root,t,cfg,time.monotonic()+10,lambda _:None))
                self.assertFalse(exhaustive_step(root,t,cfg,time.monotonic()+10,lambda _:None))
                run.assert_not_called() # only 0, rejected by validator
            self.assertEqual(exhaustive_state(root,t.id)["attempted"],1)

    def test_round_robin_tail(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"run"; tasks={p:task(p) for p in ("971","972")}
            cfg=config(tasks,exhaustive_batch=1,exhaustive_tests=3)
            seen=[]
            def run(code,language,stdin,**kw):
                seen.append(int(stdin))
                return runner(code,language,stdin,**kw)
            with patch("sandbox.checker.run",side_effect=run):
                exhaustive_tail(root,tasks,cfg,time.monotonic()+10,lambda _:None)
            self.assertEqual(seen,[1,1,2,2,2,2])
            self.assertEqual([exhaustive_state(root,p)["attempted"] for p in tasks],[3,3])

    def overlap(self,fail=False):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"run"; t=task(); cfg=config({t.id:t})
            deadline=time.monotonic()+15
            s=session_for(root,t,t.id+"-1",cfg,"qwen",deadline)
            s.benchmark_context={}
            quota=Quota(Path(d)/"mock-quota.json")
            controller=threading.get_ident()
            called=[]; ran=[]; hit=threading.Event()
            def chat(messages,**kw):
                called.append(threading.get_ident())
                self.assertNotEqual(called[-1],controller)
                self.assertTrue(hit.wait(10),"local search did not overlap request")
                if fail:
                    raise ConnectionError("synthetic API failure")
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                      "hypothesis":"stale action","calls":[{"tool":"try_test","args":{"stdin":"3\n"}}]})),
                      finish_reason="stop")],
                    usage=SimpleNamespace(prompt_tokens=20,completion_tokens=10))
            def execute(code,language,stdin,**kw):
                self.assertEqual(threading.get_ident(),controller)
                ran.append(stdin)
                if stdin=="2\n":
                    hit.set()
                return runner(code,language,stdin,**kw)
            with patch("sandbox.checker.run",side_effect=execute):
                result=run_loop(s,quota=quota,chat=targeted_request(root,t,cfg,deadline,lambda _:None,s,chat),
                                max_rounds=3,max_tokens=64,deadline=deadline,
                                allow_rag=False,allow_coverage=False,allow_diagnostics=False)
            self.assertTrue(s.solved)
            self.assertEqual(len(called),1)
            self.assertNotIn("3\n",ran)
            self.assertEqual(quota.summary()["requests"],1)
            if fail:
                self.assertEqual(result["status"],"api_error")
                self.assertEqual(quota.summary()["uncertain"],1)
            else:
                self.assertEqual(result["status"],"verified")
                self.assertEqual(quota.summary()["uncertain"],0)
                self.assertEqual(quota.summary()["output"],10)

    def test_overlapping_hit_settles_and_discards_stale_action(self):
        self.overlap()

    def test_transport_failure_preserves_uncertain_and_stops_paid_search(self):
        self.overlap(True)

    def test_benchmark_scheduler_overlap_and_report(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"run"; t=task(); tasks={t.id:t}
            cfg=config(tasks,first_rounds=1,max_rounds=1)
            quota=Quota(Path(d)/"mock-quota.json")
            hit=threading.Event()
            model_calls=[]
            def run(code,language,stdin,**kw):
                if stdin=="2\n":
                    hit.set()
                return runner(code,language,stdin,**kw)
            def chat(messages,**kw):
                model_calls.append(1)
                self.assertTrue(hit.wait(10))
                return SimpleNamespace(choices=[SimpleNamespace(
                    message=SimpleNamespace(content='{"finish":true}'),finish_reason="stop")],
                    usage=SimpleNamespace(prompt_tokens=20,completion_tokens=10))
            with patch("sandbox.checker.run",side_effect=run):
                report=execute(root,tasks,cfg,quota,wall_seconds=20,chat=chat,notify=lambda _:None)
            self.assertEqual(report["score"]["verified"],1)
            self.assertEqual(len(model_calls),1)
            self.assertEqual(report["tasks"][t.id]["exhaustive"]["attempted"],3)
            self.assertEqual(report["tools"]["auto:exhaustive_search"],3)
            self.assertEqual(report["run_usage"]["requests"],1)

    @unittest.skipUnless(os.environ.get("AVITOHACK_TEST_EXHAUSTIVE_DOCKER")=="1","opt-in Docker regression")
    def test_real_docker_ordinary_judge(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"run"; t=task(); cfg=config({t.id:t})
            self.assertTrue(exhaustive_step(root,t,cfg,time.monotonic()+60,lambda _:None))
            self.assertEqual(len(RunStore(root).verified(t,t.solutions[0])),1)


if __name__=="__main__":
    unittest.main()
