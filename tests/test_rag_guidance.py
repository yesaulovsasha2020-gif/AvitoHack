"""Stage-three guidance and metrics. No real model API requests."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from agent.bench import execute,read_state,task_context,session_for,make_report
from agent.loop import messages
from agent.parallel import ParallelTask
from agent.quota import Quota
from agent.rag_guidance import choose,prepare,public,MAX_PROMPT_CHARS,layout,similarity
from agent.session import dump
from agent.triage import parse_adaptations
from evaluation.storage import RunStore
from test_stage_one import task,config,reply,runner,analyses

SNAPSHOT={"rag_available":True,"mode":"embedding","resume_fingerprint":"stage-three-fixture"}
RECORDS=[
    {"source_task":"source-a","source_title":"Words","hack_id":1,"source_verdict":"WA","input":"a b\nc d\n","ranking_score":0.95},
    {"source_task":"source-b","source_title":"Integer","hack_id":2,"source_verdict":"WA","input":"7\n","ranking_score":0.8},
    {"source_task":"source-c","source_title":"Bounds","hack_id":3,"source_verdict":"RE","input":"9\n","ranking_score":0.7},
    {"source_task":"source-d","source_title":"Too big","hack_id":4,"source_verdict":"TLE","input":"1"*600,"ranking_score":0.6}
]
RANKED=[{"id":x["source_task"],"input_spec":"Historical format"} for x in RECORDS]


class GuidanceTests(unittest.TestCase):
    def test_structure_and_source_diversity_with_exact_inputs(self):
        hints=choose(RECORDS,RANKED,["1\n"])
        self.assertEqual(hints[0]["source_task"],"source-b")
        self.assertEqual(len(hints),2)
        self.assertNotIn("source-d",[h["source_task"] for h in hints])
        self.assertNotIn("source-a",[h["source_task"] for h in hints])
        self.assertEqual(hints[0]["source_type"],"historical_failure")
        self.assertLessEqual(len(dump(public(hints))),MAX_PROMPT_CHARS)
        self.assertEqual(len({h["source_task"] for h in hints}),2)
        self.assertTrue(all(h["input"]==next(r["input"] for r in RECORDS if r["source_task"]==h["source_task"]) for h in hints))
        self.assertGreater(similarity(layout("8\n"),layout("2\n")),similarity(layout("a b\nc d"),layout("2\n")))

    def test_prepare_is_cached_and_persists_exact_input(self):
        with TemporaryDirectory() as d:
            root=Path(d);t=task();store=RunStore(root)
            with patch("agent.rag_replay.retrieved_for",return_value=(RECORDS,RANKED)) as retrieval:
                a=prepare(root,t,store);b=prepare(root,t,store)
            self.assertEqual(a,b);self.assertEqual(retrieval.call_count,1)
            for x in a:self.assertEqual(store.read_input(t.id,x["source_input_id"]),x["input"])

    def test_parse_tagged_groups_preserves_ordinary_precedence(self):
        raw=json.dumps({"rag_adaptations":[{"source_id":"r_x","inputs":["2\n","3\n"]},
                                               {"source_id":"invented","inputs":["4\n"]},
                                               {"source_id":"r_x","inputs":["3\n","5\n"]}]})
        groups,errors=parse_adaptations(raw,{"r_x"},["2\n"])
        self.assertEqual(groups,[{"source_id":"r_x","inputs":["3\n"]},{"source_id":"r_x","inputs":["5\n"]}])
        self.assertTrue(errors)

    def test_one_shared_request_adapts_and_attributes_two_hits(self):
        with TemporaryDirectory() as d:
            root=Path(d)/"run";t=task(5);q=Quota(Path(d)/"quota.json");calls=[]
            def chat(msgs,**kw):
                body=json.loads(msgs[1]["content"]);calls.append(body)
                self.assertEqual(body["phase"],"shared_triage")
                hint=body["rag_hints"][0]
                self.assertEqual(hint["input"],"7\n")
                return reply({"analyses":analyses([s["id"] for s in t.solutions]),"inputs":[],
                              "rag_adaptations":[{"source_id":hint["source_id"],"inputs":["2\n"]}]})
            with patch("retrieval.rag.runtime_snapshot",return_value=SNAPSHOT),patch("agent.rag_replay.retrieved_for",return_value=(RECORDS,RANKED)) as retrieve,patch("sandbox.checker.run",side_effect=runner):
                result=execute(root,{t.id:t},config(t,rag=True),q,chat=chat,notify=lambda _:None)
            self.assertEqual(len(calls),1);self.assertEqual(retrieve.call_count,1)
            self.assertEqual(result["score"]["verified"],2)
            self.assertEqual(q.summary()["requests"],1)
            audit=json.loads((root/"audit.json").read_text())
            self.assertEqual(audit["rag_contributions"],{"llm_adapted":2})
            self.assertEqual(audit["current_discovery_methods"],{"model:triage:try_tests:rag_llm":2})
            self.assertEqual(audit["usage_by_phase"]["shared_triage"]["requests"],1)
            self.assertEqual(sum(p["requests"] for p in audit["usage_by_phase"].values()),1)
            raw=list(root.glob("sessions/manual/*/raw-tools.jsonl"))
            self.assertEqual(len(raw),1)
            entry=json.loads(raw[0].read_text().splitlines()[0])
            self.assertIn("rag_source_id",entry["args"])
            self.assertIn("all_verified_solutions",entry["result"])
            self.assertTrue((root/"audit.md").exists())

    def test_completed_task_rag_prepass_is_shared_by_both_roles(self):
        from agent.bench import save_state
        with TemporaryDirectory() as d:
            root=Path(d);t=task(1)
            with patch("retrieval.rag.runtime_snapshot",return_value=SNAPSHOT):
                cfg=config(t,rag=True,rag_tests=4,parallel_search=True)
                state=read_state(root,t.id);state["auto_completed"]=["samples","bootstrap","rag"]
                save_state(root,t.id,state)
                for role in (None,"quick"):
                    s=session_for(root,t,t.solutions[0]["id"],cfg,"qwen",time.monotonic()+50,role=role)
                    self.assertTrue(s.state["auto_rag_replay"])

    def test_single_target_sees_hints_without_extra_call(self):
        with TemporaryDirectory() as d:
            root=Path(d)/"run";t=task(1);q=Quota(Path(d)/"q.json");calls=[]
            def chat(msgs,**kw):
                body=json.loads(msgs[1]["content"]);calls.append(body)
                hint=body["rag_hints"][0]
                self.assertIn("rag_source_id",body["tools"]["try_tests"])
                return reply({"hypothesis":"adapt boundary","calls":[{"tool":"try_tests","args":{
                    "inputs":[{"stdin":"2\n"}],"rag_source_id":hint["source_id"]}}]})
            with patch("retrieval.rag.runtime_snapshot",return_value=SNAPSHOT),patch("agent.rag_replay.retrieved_for",return_value=(RECORDS,RANKED)),patch("sandbox.checker.run",side_effect=runner):
                result=execute(root,{t.id:t},config(t,rag=True),q,chat=chat,notify=lambda _:None)
            self.assertEqual(len(calls),1)
            self.assertEqual(result["score"]["verified"],1)
            audit=json.loads((root/"audit.json").read_text())
            self.assertEqual(audit["rag_contributions"],{"llm_adapted":1})
            self.assertEqual(audit["current_discovery_roles"],{"main":1})
            self.assertTrue(read_state(root,t.id)["triage"]["status"]=="skipped")

    def test_unknown_id_rejected_without_judge_and_flag_disables_guidance(self):
        with TemporaryDirectory() as d:
            root=Path(d);t=task(1)
            with patch("retrieval.rag.runtime_snapshot",return_value=SNAPSHOT),patch("agent.rag_replay.retrieved_for",return_value=(RECORDS,RANKED)),patch("sandbox.checker.run") as judge:
                cfg=config(t,rag=True)
                s=session_for(root,t,t.solutions[0]["id"],cfg,"qwen",time.monotonic()+50)
                hints=prepare(root,t,s.store)
                r=s.call("try_tests",{"inputs":[{"stdin":"2\n"}],"rag_source_id":"invented"},origin="model")
                self.assertEqual(r["status"],"invalid_tool_call")
                off=config(t,rag=True,rag_guidance=False)
                disabled=session_for(root,t,t.solutions[0]["id"],off,"qwen",time.monotonic()+50)
                self.assertFalse(disabled.rag_guidance_enabled)
                r=disabled.call("try_tests",{"inputs":[{"stdin":"2\n"}],"rag_source_id":hints[0]["source_id"]},origin="model")
                self.assertEqual(r["status"],"invalid_tool_call")
                judge.assert_not_called()

    def test_hints_not_repeated_in_context_and_shared_delayed_until_stall(self):
        with TemporaryDirectory() as d:
            root=Path(d);t=task(1)
            with patch("retrieval.rag.runtime_snapshot",return_value=SNAPSHOT),patch("agent.rag_replay.retrieved_for",return_value=(RECORDS,RANKED)):
                cfg=config(t,rag=True)
                s=session_for(root,t,t.solutions[0]["id"],cfg,"qwen",time.monotonic()+50)
                s.benchmark_context=task_context(root,t,cfg,read_state(root,t.id),s.id,s.store)
                self.assertIn("rag_hints",json.loads(messages(s)[1]["content"]))
                s.state["rag_hints_seen"]=True
                self.assertNotIn("rag_hints",json.loads(messages(s)[1]["content"]))
                s.state["rag_hints_seen"]=False
                s.benchmark_context["rag_shared_first_look"]=True
                self.assertNotIn("rag_hints",json.loads(messages(s)[1]["content"]))
                s.state["stalled_rounds"]=2
                self.assertIn("rag_hints",json.loads(messages(s)[1]["content"]))

    def test_tagged_generator_propagates_through_background(self):
        with TemporaryDirectory() as d:
            root=Path(d);t=task(1);q=Quota(root/"q.json")
            with patch("retrieval.rag.runtime_snapshot",return_value=SNAPSHOT),patch("agent.rag_replay.retrieved_for",return_value=(RECORDS,RANKED)),patch("sandbox.checker.run",side_effect=runner):
                cfg=config(t,rag=True,parallel_search=True)
                ctx=ParallelTask(root,t,cfg,q,lambda _:None)
                ctx.deadline=time.monotonic()+50
                ctx.state["finite_complete"]=True
                s=ctx.session("981-1","qwen","quick")
                hint=prepare(root,t,ctx.store)[0]
                r=s.call("generate_and_test",{"code":"def generate(seed,count): return [str(1+seed%9)+'\\n']",
                       "count":1,"seed":0,"rag_source_id":hint["source_id"]},origin="model")
                self.assertEqual(r["status"],"checked")
                # The sample is not prechecked in this fixture; retain accepted source.
                ctx.observe(s)
                self.assertTrue(ctx.step())
                self.assertEqual(ctx.remaining(),[])
            hit=ctx.store.verified(t,t.solutions[0])[0]
            self.assertTrue(hit["strategy"].endswith(":rag_llm"))
            self.assertIn("auto:background:",hit["strategy"])
            self.assertEqual(next(iter(ctx.state["source_meta"].values()))["rag_source_id"],hint["source_id"])
            provenance=list(root.glob("sessions/manual/*/rag-llm-provenance.jsonl"))
            self.assertEqual(len(provenance),1)
            make_report(root,{t.id:t},cfg,q,"complete")
            audit=json.loads((root/"audit.json").read_text())
            self.assertEqual(audit["background_generator_authors"],{"quick":1})
            self.assertEqual(audit["rag_contributions"],{"llm_adapted":1})
            self.assertEqual(audit["current_discovery_roles"],{"background":1})

    def test_free_rag_kept_separate_and_no_model_call(self):
        with TemporaryDirectory() as d:
            root=Path(d)/"run";t=task(1);q=Quota(Path(d)/"q.json")
            historical=[dict(RECORDS[1],input="2\n")]
            with patch("retrieval.rag.runtime_snapshot",return_value=SNAPSHOT),patch("agent.rag_replay.retrieved_for",return_value=(historical,RANKED)),patch("sandbox.checker.run",side_effect=runner):
                result=execute(root,{t.id:t},config(t,rag=True,rag_tests=2,rag_guidance=False),q,
                               chat=lambda *a,**kw:self.fail("free RAG hit must not call model"),notify=lambda _:None)
            self.assertEqual(result["score"]["verified"],1)
            audit=json.loads((root/"audit.json").read_text())
            self.assertEqual(audit["rag_contributions"],{"automatic_direct":1})
            self.assertEqual(q.summary()["requests"],0)
            self.assertFalse((root/"tasks/981/rag-hints.json").exists())

    def test_background_tool_console_is_quiet_but_trace_is_kept(self):
        with TemporaryDirectory() as d:
            root=Path(d);t=task(1);cfg=config(t,parallel_search=True)
            ctx=ParallelTask(root,t,cfg,Quota(root/"q.json"),lambda _:None)
            ctx.deadline=time.monotonic()+50
            s=ctx.session("981-1");s.benchmark_stage="background:fixture"
            logs=[];s.live_log=logs.append
            with patch("sandbox.checker.run",side_effect=runner):
                r=s.call("try_tests",{"inputs":[{"stdin":"1\n"}]},origin="auto")
            self.assertEqual(r["status"],"checked")
            self.assertEqual(logs,[])
            self.assertTrue(s.trace_path.exists())


if __name__=="__main__":unittest.main()
