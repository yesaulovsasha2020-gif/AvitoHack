"""Local mode: strict validation, accounting and independent CPU work."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent.local_gpu import TokenAccounting, LocalModel, TaskLane, run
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
                            return reply({"validator_spec":SPEC})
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
