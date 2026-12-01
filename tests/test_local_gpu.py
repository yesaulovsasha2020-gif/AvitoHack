"""Local mode: strict validation, accounting and independent CPU work."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
from concurrent.futures import ThreadPoolExecutor
import collections
import sqlite3
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent.local_gpu import TokenAccounting, LocalModel, TaskLane, run, specialized_request, preparation_seconds, resolve_backend
from agent.external import ExternalSession
from evaluation.external import load_manifest, check_external


SPEC={"blocks":[{"fields":[{"name":"x","kind":"int","min":1,"max":5}]}],
      "rules":[],"unsupported":[]}
VALIDATOR="import sys; print('VALID' if sys.stdin.read().strip() in ['1','2','3','4','5'] else 'INVALID')"
SRC=lambda code:{"language":"python","code":code}


def fixture(directory, count=1, supplied=False):
    rows=[]
    for i in range(1,count+1):
        row={"id":str(i),"statement":"## Input\nOne integer x in [1,5].\n## Output\nPrint x.",
             "comparison":"tokens","samples":[{"stdin":"1\n","stdout":"1\n"}],
             "oracle":SRC("print(input())"),
             "solutions":[{"id":f"{i}-1",**SRC("x=int(input()); print(0 if x==5 else x)")}]}
        if supplied: row["validator"]=SRC(VALIDATOR)
        rows.append(row)
    path=Path(directory)/"manifest.json"
    path.write_text(json.dumps({"problems":rows}))
    return load_manifest(path,trust_judge=True)


def reply(value):
    return SimpleNamespace(choices=[SimpleNamespace(finish_reason="stop",
                message=SimpleNamespace(content=json.dumps(value)))],
                usage=SimpleNamespace(prompt_tokens=20,completion_tokens=30))


class LocalGpuTests(unittest.TestCase):
    def test_adaptive_preparation_preserves_search_time(self):
        slow=preparation_seconds(3600,3420,5,12)
        fast=preparation_seconds(3600,3420,5,40)
        ten=preparation_seconds(3600,3420,10,12)
        self.assertGreater(slow,fast)
        self.assertGreater(slow,648)
        self.assertGreater(ten,slow)
        self.assertLessEqual(ten,1710)
        self.assertLessEqual(preparation_seconds(3600,120,10,3),60)

    def test_preflight_validates_transport_not_problem_solving(self):
        model=LocalModel()
        with patch.object(model,"request",return_value=reply({"ok":True})) as request:
            info=model.preflight(time.monotonic()+10)
            self.assertIn("decode_tokens_per_s",info)
            self.assertFalse(request.call_args.kwargs["thinking"])
        with patch.object(model,"request",return_value=reply([1,2])):
            with self.assertRaises(ValueError):
                model.preflight(time.monotonic()+10)

    def test_backend_resolution_prefers_ready_dedicated_server(self):
        import httpx
        original=httpx.Client
        def handler(req):
            if req.url.path=="/health":
                return httpx.Response(200,json={"status":"ok"})
            if req.url.path=="/v1/models":
                return httpx.Response(200,json={"data":[{"id":"local-qwen","meta":{"n_ctx":8192}}]})
            raise AssertionError(str(req.url))
        with patch("httpx.Client",side_effect=lambda **kw:original(transport=httpx.MockTransport(handler),**kw)):
            self.assertEqual(resolve_backend("auto",None,16384),("llama","local-qwen",8192))
            with self.assertRaisesRegex(ValueError,"active"):
                resolve_backend("ollama",None,8192)

    def test_llama_short_window_leaves_room_for_final_json(self):
        import httpx
        import os
        original=httpx.AsyncClient
        submitted=[]
        def handler(req):
            body=json.loads(req.content)
            if req.url.path=="/apply-template":
                return httpx.Response(200,json={"prompt":"formatted prompt"})
            if req.url.path=="/tokenize":
                return httpx.Response(200,json={"tokens":list(range(100))})
            if req.url.path=="/v1/chat/completions":
                submitted.append(body)
                row={"choices":[{"delta":{"content":'{"ok":true}'},
                                 "finish_reason":"stop"}],
                     "usage":{"prompt_tokens":100,"completion_tokens":6}}
                return httpx.Response(200,text="data: "+json.dumps(row)+"\n\ndata: [DONE]\n\n")
            raise AssertionError(str(req.url))
        with patch.dict(os.environ,{"AVITOHACK_LLAMA_THINK_RESERVE":"1024"}), \
             patch("httpx.AsyncClient",side_effect=lambda **kw:original(transport=httpx.MockTransport(handler),**kw)):
            model=LocalModel(backend="llama",rate=40)
            r=model.request([{"role":"user","content":"JSON"}],max_tokens=128,
                            deadline=time.monotonic()+20,thinking=True)
            self.assertEqual(json.loads(r.choices[0].message.content),{"ok":True})
            self.assertFalse(submitted[-1]["chat_template_kwargs"]["enable_thinking"])
            self.assertTrue(model.last_metrics["short_window_no_thinking"])
            schema={"type":"object","properties":{"ok":{"type":"boolean"}},"required":["ok"]}
            model.request([{"role":"user","content":"JSON"}],max_tokens=2048,
                          deadline=time.monotonic()+120,thinking=True,response_schema=schema)
            self.assertTrue(submitted[-1]["chat_template_kwargs"]["enable_thinking"])
            self.assertEqual(submitted[-1]["response_format"]["json_schema"]["schema"],schema)
            self.assertNotIn("short_window_no_thinking",model.last_metrics)

    def test_local_setup_separates_fallback_and_comparison(self):
        from agent import bench
        from agent.constraint_validator import SPEC_SCHEMA
        from agent.setup_protocol import judge_response_schema
        with TemporaryDirectory() as d:
            fixture(d)
            path=Path(d)/"manifest.json"
            raw=json.loads(path.read_text())
            raw["problems"][0]["comparison"]="unknown"
            path.write_text(json.dumps(raw))
            task=load_manifest(path,trust_judge=True)["1"]
            root=Path(d)/"run"
            cfg=dict(bench.DEFAULTS,local_gpu=True,closed_contest=True,
                     constraint_validator=True,setup_rounds=5,random_tests=0,
                     setup_output=4096,finalize_seconds=0,rag=False)
            requested=[]
            def request(messages,**kwargs):
                req=json.loads(messages[1]["content"])["requested"]
                requested.append(req)
                if req.get("validator_spec"):
                    self.assertEqual(kwargs["response_schema"],SPEC_SCHEMA)
                    return reply({"blocks":[],"rules":[],"unsupported":["unmapped input"]})
                if req.get("validator"):
                    self.assertFalse(req["comparison"])
                    self.assertEqual(kwargs["response_schema"],judge_response_schema(validator=True))
                    return reply({"validator":"```python\n"+VALIDATOR+"\n```"})
                self.assertEqual(kwargs["response_schema"],judge_response_schema(comparison=True))
                return reply({"comparison":"tokens"})
            def execute(src,stdin,**kwargs):
                return {"status":"OK","stdout":"VALID" if src["code"]==VALIDATOR else "1\n"}
            state=bench.read_state(root,"1")
            with patch("evaluation.external.execute",side_effect=execute):
                result=bench.setup(root,task,cfg,state,TokenAccounting(root/"usage.jsonl"),
                                   request,time.monotonic()+60,lambda _:None)
            self.assertEqual(result,"ok")
            self.assertEqual(len(requested),4)
            self.assertEqual(state["judge_preparation"],{"validator_ready":True,"comparison_ready":True})

    def test_local_setup_reports_missing_comparison(self):
        from agent import bench
        with TemporaryDirectory() as d:
            fixture(d,supplied=True)
            path=Path(d)/"manifest.json"
            raw=json.loads(path.read_text())
            raw["problems"][0]["comparison"]="unknown"
            path.write_text(json.dumps(raw))
            task=load_manifest(path,trust_judge=True)["1"]
            root=Path(d)/"run"
            cfg=dict(bench.DEFAULTS,local_gpu=True,closed_contest=True,
                     constraint_validator=True,setup_rounds=1,random_tests=0,
                     setup_output=4096,finalize_seconds=0,rag=False)
            state=bench.read_state(root,"1")
            with patch("evaluation.external.execute",return_value={"status":"OK","stdout":"VALID"}):
                result=bench.setup(root,task,cfg,state,TokenAccounting(root/"usage.jsonl"),
                    lambda *a,**kw:reply({"comparison":"unknown"}),time.monotonic()+60,lambda _:None)
            self.assertEqual(result,"setup_incomplete")
            self.assertEqual(state["judge_preparation"],{"validator_ready":True,"comparison_ready":False})

    def test_reviewed_fixture_metadata_requires_exact_identity(self):
        from evaluation.dataset import DATA
        from evaluation.reviewed_manifest import attach_reviewed_fixtures
        from agent.launch import manifest_from_folder
        data=manifest_from_folder(DATA,2,256,include_reference=True)
        data["problems"][0]["statement"]+=" altered"
        data["problems"][1]["oracle"]["code"]+="\n# changed"
        data["problems"][3]["time_limit_s"]=1
        self.assertEqual(attach_reviewed_fixtures(data),["3","5","6","7","8","9","10"])
        self.assertNotIn("validator",data["problems"][0])
        self.assertNotIn("validator",data["problems"][1])
        self.assertNotIn("validator",data["problems"][3])
        self.assertEqual(data["problems"][2]["comparison"],"unknown")
        self.assertIn("checker",data["problems"][2])
        self.assertIn("checker",data["problems"][6])
        self.assertEqual(data["problems"][4]["comparison"],"tokens")
        # Generated source is checked as ordinary Python, without running it
        # on the host. Execution uses the same isolated judge protocol.
        for row in data["problems"]:
            for key in ("validator","checker"):
                if key in row:
                    compile(row[key]["code"],"<reviewed fixture>","exec")

    def test_accounting_has_no_token_caps(self):
        with TemporaryDirectory() as d:
            q=TokenAccounting(Path(d)/"usage.jsonl")
            key,cap=q.reserve([{"content":"x"}],10**8,scopes={"tiny":{"output":1}})
            self.assertEqual(cap,10**8)
            q.settle(key,SimpleNamespace(prompt_tokens=5000000,completion_tokens=1000000))
            self.assertEqual(q.summary()["output"],1000000)
            self.assertFalse(q.summary()["enforced"])
            self.assertEqual(q.scoped_summary("tiny")["input"],5000000)

    def test_single_model_lock(self):
        model=LocalModel()
        self.assertTrue(model.lock.acquire(blocking=False))
        try:
            with self.assertRaisesRegex(RuntimeError,"concurrent"):
                model.request([],max_tokens=10,deadline=time.monotonic()+10)
        finally:
            model.lock.release()

    def test_unknown_and_rejected_inputs_do_not_execute(self):
        with TemporaryDirectory() as d:
            task=fixture(d)["1"]
            solution=task.solutions[0]
            with patch("evaluation.external.execute") as mocked:
                r=check_external(task,solution,"0\n",{},closed=True,require_valid=True)
                self.assertEqual(r["evidence"]["validity"],"unknown")
                mocked.assert_not_called()
            with patch("evaluation.external.execute",return_value={"status":"OK","stdout":"INVALID"}) as mocked:
                r=check_external(task,solution,"0\n",{"validator":SRC(VALIDATOR)},
                                 closed=True,require_valid=True)
                self.assertEqual(r["status"],"invalid")
                self.assertEqual(r["evidence"]["validity"],"provisional_invalid")
                self.assertEqual(mocked.call_count,1)
                self.assertEqual(mocked.call_args.args[0]["code"],VALIDATOR)

    def test_deferred_generator_does_not_execute_on_main(self):
        with TemporaryDirectory() as d:
            task=fixture(d,supplied=True)["1"]
            session=ExternalSession(Path(d)/"run","1-1",task=task)
            proposals=[]
            session.defer_generation=True
            session.background_submit=lambda p:proposals.append(p) or True
            with patch("agent.generator.generate",side_effect=AssertionError("synchronous generation")):
                r=session.call("generate_and_test",{"code":"def generate(seed,count): return ['5\\n']",
                            "seed":3,"count":4,"mode":"structured"})
            self.assertEqual(r["status"],"queued",r)
            self.assertEqual(r["checked"],0)
            self.assertEqual(proposals[0]["schedule"],[{"mode":"structured"}])

    def test_exhaustive_cursor_starts_at_zero_and_covers_small_domain(self):
        from agent import bench
        from evaluation.storage import RunStore
        with TemporaryDirectory() as d:
            root=Path(d)/"run"
            task=fixture(d,supplied=True)["1"]
            lane=TaskLane(root,task,dict(bench.DEFAULTS,local_gpu=True),
                          TokenAccounting(root/"usage.jsonl"),RunStore(root),
                          time.monotonic()+10,Event(),lambda _:None)
            lane.contract=SPEC
            values=[]
            def collect(runner,cases,label):
                values.extend(cases)
                return {"checked":len(cases),"counts":{"valid":len(cases)}}
            with patch.object(lane,"choose_mode",return_value="exhaustive"),patch.object(lane,"_batch",side_effect=collect):
                self.assertEqual(lane.modes["exhaustive"]["seed"],0)
                self.assertTrue(lane.contract_step(None))
                self.assertTrue(lane.contract_step(None))
                self.assertEqual(values,[f"{i}\n" for i in range(1,6)])
                self.assertTrue(lane.modes["exhaustive"]["exhausted"])

    def test_specialized_response_is_queued(self):
        from agent import bench
        with TemporaryDirectory() as d:
            root=Path(d)/"run"
            task=fixture(d)["1"]
            calls=[]
            code="def generate(seed,count): return ['5\\n']*count"
            backend=SimpleNamespace(request=lambda *a,**kw:reply({"generator":code,"profiles":[{"mode":"structured"}]}))
            cpu=SimpleNamespace(submit=lambda *a:calls.append(a) or True)
            self.assertTrue(specialized_request(root,task,"1-1",SPEC,{},backend,
                            TokenAccounting(root/"usage.jsonl"),dict(bench.DEFAULTS,local_gpu=True),
                            time.monotonic()+10,512,cpu))
            self.assertEqual(calls[0][2]["source"],code)
            self.assertEqual(calls[0][2]["schedule"],[{"mode":"structured"}])

    def test_rag_connection_has_one_thread_owner(self):
        from agent import rag_replay
        connections=[]
        class Searcher:
            def __init__(self):
                self.db=sqlite3.connect(":memory:")
                connections.append(self.db)
        def historical(searcher,statement,*args):
            return [searcher.db.execute("SELECT 1").fetchone()[0],statement],[]
        with ThreadPoolExecutor(max_workers=1) as owner:
            with patch.object(rag_replay,"_RETRIEVAL",owner),patch.object(rag_replay,"_SEARCHER",None),patch.object(rag_replay,"_CACHE",collections.OrderedDict()),patch.object(rag_replay,"CountertestSearch",Searcher),patch.object(rag_replay,"historical",historical):
                with ThreadPoolExecutor(max_workers=3) as callers:
                    results=list(callers.map(rag_replay.retrieved_for,["a","b","c","a"]))
                self.assertEqual(results,[([1,x],[]) for x in ["a","b","c","a"]])
                self.assertEqual(len(connections),1)
                owner.submit(connections[0].close).result()

    def test_judge_repair_does_not_invalidate_exported_candidate_silently(self):
        with TemporaryDirectory() as d:
            task=fixture(d)["1"]
            session=ExternalSession(Path(d)/"run","1-1",task=task)
            session.local_gpu=True
            with patch("agent.external.candidate_rows",return_value=[{
                    "status":"candidate","verdict":"WA",
                    "evidence":{"reproduced":True,"validity":"provisional_validator"}}]), \
                 patch("agent.external.verify_scripts") as smoke:
                result=session.call("install_judge",{"validator":VALIDATOR})
            self.assertEqual(result["status"],"judge_rejected")
            self.assertIn("revalidation",result["reason"])
            smoke.assert_not_called()

    def test_local_prompt_retains_contract_and_repair(self):
        from agent.loop import messages
        with TemporaryDirectory() as d:
            task=fixture(d)["1"]
            session=ExternalSession(Path(d)/"run","1-1",task=task)
            session.local_gpu=True
            session.compact_tools=True
            session.benchmark_context={"validator_contract":SPEC,"sibling_search":["noise"]*300,
                                       "cpu_progress":{"remaining":1,"modes":{"random":{"checked":20,"valid":18}}}}
            result=messages(session,allow_rag=False,allow_coverage=False)
            body=json.loads(result[1]["content"])
            self.assertEqual(body["problem"],session.problem)
            self.assertIn("install_judge",body["tools"])
            self.assertEqual(body["task_progress"]["validator_contract"],SPEC)
            self.assertEqual(body["task_progress"]["cpu_progress"]["mode_counts"]["random"]["valid"],18)
            self.assertNotIn("sibling_search",body["task_progress"])

    def test_real_docker_and_overlap_with_injected_model(self):
        with TemporaryDirectory() as d:
            tasks=fixture(d,count=2)
            contract_work=Event()
            model_inflight=Lock()
            setup_calls=[]
            original=TaskLane.contract_step
            def observe(lane,runner):
                result=original(lane,runner)
                if lane.ctx.task.id=="1" and result: contract_work.set()
                return result
            class Model:
                model="mock"
                def request(self,messages,**kwargs):
                    if not model_inflight.acquire(blocking=False):
                        raise AssertionError("parallel model request")
                    try:
                        payload=json.loads(messages[1]["content"])
                        if payload.get("requested",{}).get("validator_spec"):
                            setup_calls.append(1)
                            if len(setup_calls)==2:
                                if not contract_work.wait(3):
                                    raise AssertionError("CPU did not work during next setup")
                            from agent.constraint_validator import SPEC_SCHEMA
                            assert kwargs.get("response_schema")==SPEC_SCHEMA
                            return reply(SPEC)
                        return reply({"hypothesis":"test legal boundary",
                                      "calls":[{"tool":"try_tests","args":{"inputs":[{"stdin":"5\n"}]}}]})
                    finally: model_inflight.release()
            with patch.object(TaskLane,"contract_step",observe):
                result=run(Path(d)/"run",tasks,seconds=25,finalize_seconds=2,workers=2,
                           backend=Model(),rag=False,notify=lambda _:None)
            self.assertEqual(len(setup_calls),2)
            self.assertTrue(contract_work.is_set())
            self.assertTrue(result["cpu_cleanup_complete"])
            self.assertEqual(result["score"]["verified"]+result["score"]["provisional_only"],2)
            self.assertTrue((Path(d)/"run"/"candidates.zip").is_file())
            self.assertFalse(result["usage"]["enforced"])


if __name__=="__main__":
    unittest.main()
