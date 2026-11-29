"""Exercise the opt-in background engine without any paid API."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import threading
import unittest
from unittest.mock import patch

from agent import adaptive, background
from agent.bench import config_for, execute, scope_for, scope_root
from agent.parallel import ParallelTask
from agent.quota import Quota, QuotaExceeded
from evaluation.dataset import digest
from evaluation.storage import RunStore
from test_parallel_search import task, config, reply, runner


def context(root, **opts):
    t=task()
    settings=dict(background_llm_percent=25,parallel_llms=1,
                  background_tests=256,task_total=100000,
                  task_input=80000,task_output=40000)
    settings.update(opts)
    cfg=config(t,**settings)
    ctx=ParallelTask(root,t,cfg,Quota(root/"quota.json"),lambda _:None)
    ctx.deadline=time.monotonic()+80
    ctx.state["finite_complete"]=True
    return ctx


class DeepBackgroundTests(unittest.TestCase):
    def test_long_valid_search_keeps_source_and_batches_grow(self):
        with TemporaryDirectory() as d:
            ctx=context(Path(d));ctx.register("fixture")
            seeds=[]
            def generate(source,seed,count,**kw):
                seeds.append((seed,count))
                return [str(seed+i)+"\n" for i in range(count)],{}
            def check(tool,args,**kw):
                n=len(args["inputs"])
                return {"status":"checked","checked":n,"counts":{"valid":n}}
            with patch("agent.parallel.generate",side_effect=generate),patch.object(ctx.session("979-1"),"call",side_effect=check):
                ctx.tail()
            self.assertEqual(ctx.state["attempted"],256)
            p=next(iter(ctx.state["profiles"].values()))
            self.assertIsNone(p["stopped"])
            self.assertEqual(seeds[:3],[(0,4),(4,4),(8,16)])
            self.assertEqual(sum(n for _,n in seeds),256)

    def test_invalid_or_duplicate_retirement_but_not_no_hit(self):
        p={}
        for _ in range(20):
            adaptive.record(p,{"valid":16},16,3)
        self.assertIsNone(adaptive.deep_stop_reason(p))
        for _ in range(4):
            adaptive.record(p,{"duplicate":16},16,.1)
        self.assertEqual(adaptive.deep_stop_reason(p),"duplicate_only")
        p={}
        for _ in range(2):
            adaptive.record(p,{"invalid":4},4,.1)
        self.assertEqual(adaptive.deep_stop_reason(p),"invalid_or_error")

    def test_factory_repeated_requests_with_one_model_and_separate_quota(self):
        with TemporaryDirectory() as d:
            ctx=context(Path(d));seen=[]
            def chat(msgs,**kw):
                seen.append(json.loads(msgs[1]["content"]))
                self.assertLessEqual(kw["max_tokens"],1200)
                return reply({"generator":f"def generate(seed,count): return ['{len(seen)}\\n']"})
            with patch.object(ctx,"safe_step",return_value=False):
                for _ in range(3):
                    ctx.state["factory_last_at"]=0
                    self.assertTrue(ctx.refresh_background(chat))
                self.assertFalse(ctx.refresh_background(chat))
            self.assertEqual(len(seen),3)
            self.assertEqual(len(ctx.state["sources"]),3)
            self.assertIn("focus",seen[1])
            self.assertEqual(ctx.quota.scoped_summary(scope_root(ctx.root)+":background")["requests"],3)
            self.assertEqual(ctx.quota.scoped_summary(scope_for(ctx.root,ctx.task.id)+":background")["output"],30)
            self.assertEqual(ctx.quota.scoped_summary(scope_root(ctx.root))["requests"],3)

    def test_factory_reservation_denied_without_paid_call(self):
        with TemporaryDirectory() as d:
            ctx=context(Path(d),background_llm_percent=1)
            self.assertFalse(ctx.refresh_background(lambda *a,**kw:self.fail("paid request after quota cap")))
            self.assertTrue(ctx.state["factory_budget_blocked"])
            self.assertEqual(ctx.quota.summary()["requests"],0)

    def test_factory_failure_keeps_cpu_work_and_reservation(self):
        with TemporaryDirectory() as d:
            ctx=context(Path(d))
            def fail(*a,**kw):
                raise RuntimeError("offline")
            self.assertTrue(ctx.refresh_background(fail))
            self.assertEqual(ctx.quota.summary()["uncertain"],1)
            self.assertFalse(ctx.api_error)
            self.assertFalse(ctx.refresh_background(lambda *a,**kw:self.fail("repeat after error")))
            ctx.register("valid")
            with patch("agent.parallel.generate",return_value=(["2\n"],{})),patch("sandbox.checker.run",side_effect=runner):
                ctx.tail(fail)
            self.assertEqual(ctx.remaining(),[])

    def test_tail_continues_after_primary_and_registers_new_generator(self):
        with TemporaryDirectory() as d:
            ctx=context(Path(d));ctx.register("initial")
            # Force an exhausted initial source and a fresh factory source.
            for p in ctx.state["profiles"].values():p["stopped"]="duplicate_only"
            def chat(*a,**kw):
                return reply({"generator":"def generate(seed,count): return ['2\\n']"})
            with patch("agent.parallel.generate",return_value=(["2\n"],{})),patch("sandbox.checker.run",side_effect=runner):
                ctx.tail(chat)
            self.assertEqual(ctx.remaining(),[])
            self.assertEqual(ctx.state["factory_requests"],1)
            self.assertIn("979-1",ctx.state["hit_solutions"])
            self.assertTrue(any(m.get("role")=="background_factory" for m in ctx.state["source_meta"].values()))

    def test_primary_returns_while_factory_is_still_in_flight(self):
        with TemporaryDirectory() as d:
            ctx=context(Path(d),parallel_llms=2)
            entered=threading.Event()
            release=threading.Event()
            primary=threading.Event()
            calls=[]
            def chat(msgs,**kw):
                if "Write one reusable generator" in msgs[0]["content"]:
                    calls.append("factory")
                    entered.set()
                    if not release.wait(5):
                        raise RuntimeError("test failed to release background request")
                    return reply({"generator":"def generate(seed,count): return ['2\\n']"})
                calls.append("primary")
                self.assertTrue(entered.wait(2))
                primary.set()
                return reply({"finish":True})
            try:
                with patch.object(ctx,"safe_step",return_value=False):
                    self.assertTrue(ctx.refresh_background(chat))
                    result=ctx.overlap(chat,[{"role":"system","content":"main"}],max_tokens=10)
                    self.assertTrue(primary.is_set())
                    self.assertIsNotNone(result)
                    self.assertIsNotNone(ctx._factory_job)
                    self.assertFalse(ctx._factory_job[0].done())
                    self.assertEqual(len(calls),2)
                release.set()
                self.assertTrue(background.collect(ctx,wait=True))
                self.assertEqual(len(ctx.state["sources"]),1)
                self.assertEqual(ctx.quota.summary()["requests"],1)
                self.assertEqual(ctx.quota.summary()["uncertain"],0)
            finally:
                release.set()
                ctx.close_background()

    def test_task_boundary_accounts_late_factory_without_installing(self):
        with TemporaryDirectory() as d:
            ctx=context(Path(d),parallel_llms=2)
            def chat(*a,**kw):
                return reply({"generator":"def generate(seed,count): return ['2\\n']"})
            self.assertTrue(ctx.refresh_background(chat))
            ctx.close_background()
            self.assertEqual(ctx.state["sources"],[])
            self.assertEqual(ctx.quota.summary()["requests"],1)
            self.assertEqual(ctx.quota.summary()["uncertain"],0)
            self.assertIsNone(ctx._factory_job)
            self.assertIsNone(ctx._factory_pool)

    @unittest.skipUnless(os.environ.get("AVITOHACK_TEST_PARALLEL_DOCKER")=="1","opt-in Docker")
    def test_two_independent_lanes_use_two_real_docker_workers(self):
        from sandbox.runner import _Worker
        from agent.bench import session_for
        from test_parallel_search import A
        with TemporaryDirectory() as d:
            root=Path(d)
            t=task(two=True)
            cfg=config(t,background_llm_percent=25,parallel_llms=2,checker_workers=2,
                       background_tests=64,task_seconds=60,rag=False)
            ctx=ParallelTask(root,t,cfg,Quota(root/"quota.json"),lambda _:None)
            ctx.deadline=time.monotonic()+35
            ctx.state["finite_complete"]=True
            ctx.register("def generate(seed,count): return ['2\\n']")
            ctx.save()
            gate=threading.Barrier(2,timeout=12)
            mutex=threading.Lock()
            seen={}
            original=_Worker.request
            def wrapped(worker,req):
                text=req.get("stdin")
                if req.get("code")==A and text in ("2\n","3\n"):
                    with mutex:
                        first=text not in seen
                        seen.setdefault(text,worker.name)
                    if first:gate.wait()
                return original(worker,req)
            try:
                with patch.object(_Worker,"request",wrapped):
                    ctx.start_lane(None)
                    main=session_for(root,t,"979-2",cfg,"qwen",ctx.deadline,store=ctx.store)
                    result=main.call("try_tests",{"inputs":[{"stdin":"3\n"}]},origin="model")
                    ctx.tail()
                self.assertEqual(len(seen),2)
                self.assertEqual(len(set(seen.values())),2)
                self.assertEqual(ctx.remaining(),[])
                self.assertEqual(result["status"],"verified")
                self.assertEqual(ctx.state["hit_solutions"],["979-1"])
                rows=ctx.store.records
                self.assertEqual(len({(r["solution_id"],r["input_hash"]) for r in rows}),len(rows))
                self.assertEqual(len(rows),len(RunStore(root).records))
            finally:
                ctx.close_background()

    def test_deadline_and_solved_targets_prevent_paid_requests(self):
        with TemporaryDirectory() as d:
            ctx=context(Path(d));ctx.deadline=time.monotonic()+5
            self.assertFalse(ctx.refresh_background(lambda *a,**kw:self.fail("after deadline")))
            self.assertEqual(ctx.quota.summary()["requests"],0)

    def test_full_executor_attributes_factory_hits(self):
        with TemporaryDirectory() as d:
            p=Path(d);t=task()
            cfg=config(t,background_llm_percent=25,task_total=100000,task_input=80000,
                       task_output=40000,first_rounds=1,max_rounds=1,shared_triage=False)
            def chat(msgs,**kw):
                if "Write one reusable generator" in msgs[0]["content"]:
                    return reply({"generator":"def generate(seed,count): return ['2\\n']"})
                return reply({"finish":True})
            with patch("agent.parallel.generate",return_value=(["2\n"],{})),patch("sandbox.checker.run",side_effect=runner):
                result=execute(p/"run",{t.id:t},cfg,Quota(p/"quota.json"),
                               wall_seconds=60,chat=chat,notify=lambda _:None)
            self.assertEqual(result["score"]["verified"],1)
            # Finite search may close the task during the factory request;
            # either way the actual request is accounted exactly once.
            self.assertEqual(result["background_factory_usage"]["requests"],1)
            self.assertIn("Background factory:",(p/"run"/"report.md").read_text())

    @unittest.skipUnless(os.environ.get("AVITOHACK_TEST_PARALLEL_DOCKER")=="1","opt-in Docker")
    def test_real_docker_factory_and_judge(self):
        with TemporaryDirectory() as d:
            ctx=context(Path(d))
            source="def generate(seed,count): return ['2\\n']"
            self.assertTrue(ctx.refresh_background(lambda *a,**kw:reply({"generator":source})))
            ctx.tail()
            self.assertEqual(ctx.remaining(),[])
            self.assertIn("979-1",ctx.state["hit_solutions"])
            self.assertTrue(ctx.store.verified(ctx.task,ctx.task.solutions[0]))
            ctx.finalize(time.monotonic()+20)
            self.assertTrue((ctx.folder/"verified.zip").exists())

if __name__=="__main__":unittest.main()
