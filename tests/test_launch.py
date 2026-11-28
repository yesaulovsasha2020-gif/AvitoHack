from dataclasses import replace
from evaluation.dataset import load_task

import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from zipfile import ZipFile

from agent.launch import (manifest_from_folder, task_map, config_for,
                          execute, export_run, write_json)
from agent.quota import Quota
from evaluation.dataset import DATA
from evaluation.external import load_manifest


def reply(value):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content=json.dumps(value)))],usage=SimpleNamespace(prompt_tokens=20,completion_tokens=10))


def portable_runtime_task():
    task=load_task("2")
    solutions=[dict(s,language="python",code="raise ZeroDivisionError('fixture')") if s["id"]=="2-1" else s
               for s in task.solutions]
    return replace(task,solutions=solutions)


class LaunchTests(unittest.TestCase):
    def test_import_training_layout_without_references(self):
        manifest=manifest_from_folder(DATA,2,256)
        self.assertEqual(len(manifest["problems"]),10)
        self.assertEqual(sum(len(x["solutions"]) for x in manifest["problems"]),50)
        self.assertEqual(sum(len(x["samples"]) for x in manifest["problems"]),17)
        self.assertEqual(manifest["problems"][2]["time_limit_s"],.5)
        for row in manifest["problems"]:
            self.assertNotIn("oracle",row)
            self.assertEqual(row["comparison"],"unknown")
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)/"manifest.json"
            write_json(path,manifest)
            self.assertEqual(len(load_manifest(path)),10)

    def test_pause_resume_and_zip_real_sandbox(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            tasks=task_map()
            tasks["2"]=portable_runtime_task()
            config=config_for(tasks,["2-1","4-1"],None,False,
                              share=False,rag=False,coverage=False,max_rounds=4)
            quota=Quota(root/"quota.json",output_limit=100)
            run=root/"run"
            calls=[]
            def first(messages,**kwargs):
                calls.append(1)
                if len(calls)==2:
                    raise RuntimeError("simulated temporary error")
                return reply({"calls":[{"tool":"try_test","args":{"stdin":"1\n1\n"}}]})
            status=execute(run,tasks,config,quota,chat=first,report=lambda _:None)
            self.assertEqual(status["stop_reason"],"api_error")
            self.assertEqual(status["score"]["solved"],1)
            self.assertEqual(quota.summary()["uncertain"],1)
            def second(messages,**kwargs):
                calls.append(2)
                return reply({"calls":[{"tool":"try_test","args":{"stdin":"1 1\n1\n1\n"}}]})
            # Previous successful solution must not call the model again.
            status=execute(run,tasks,config,quota,chat=second,report=lambda _:None)
            self.assertEqual(status["results"]["2-1"]["status"],"verified")
            self.assertEqual(status["stop_reason"],"quota_exceeded")
            # Failed request conservatively reserved the rest of the small quota.
            self.assertEqual(calls,[1,1])
            result=export_run(run,tasks,"local")
            self.assertEqual(result["count"],1)
            with ZipFile(run/"submission.zip") as z:
                self.assertEqual(z.namelist(),["2-1.in"])
            with self.assertRaises(ValueError):
                execute(run,tasks,dict(config,max_rounds=5),quota,chat=second)

    def test_successful_resume_after_model_error(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            tasks=task_map()
            tasks["2"]=portable_runtime_task()
            cfg=config_for(tasks,["2-1","4-1"],None,False,share=False,rag=False,
                           coverage=False,max_rounds=4,max_tokens=50)
            quota=Quota(root/"quota.json",output_limit=500)
            run=root/"run"
            calls=[]
            def first(messages,**kwargs):
                calls.append("first")
                if len(calls)==2:
                    raise RuntimeError("temporary")
                return reply({"calls":[{"tool":"try_test","args":{"stdin":"1\n1\n"}}]})
            self.assertEqual(execute(run,tasks,cfg,quota,chat=first,report=lambda _:None)["stop_reason"],"api_error")
            def second(messages,**kwargs):
                calls.append("second")
                return reply({"calls":[{"tool":"try_tests","args":{"inputs":[
                    {"stdin":"2 1\n1 1\n1 9\n"},{"stdin":"2 2\n1 2\n1 9\n"}]}}]})
            status=execute(run,tasks,cfg,quota,chat=second,report=lambda _:None)
            self.assertEqual(status["stop_reason"],"complete")
            self.assertEqual(status["score"]["solved"],2)
            self.assertEqual(calls,["first","first","second"])
            self.assertEqual(export_run(run,tasks,"local")["count"],2)
            self.assertEqual(quota.summary()["requests"],3)

    def test_refuse_mixed_corpus(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            run=root/"run"
            run.mkdir()
            (run/"checks.jsonl").write_text("")
            tasks=task_map()
            cfg=config_for(tasks,["2-1"],None,False,rag=False)
            with self.assertRaises(ValueError):
                execute(run,tasks,cfg,Quota(root/"quota.json"),chat=lambda *a,**k: self.fail("API"))

    def test_bootstrap_solves_before_api_and_resumes(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            tasks=task_map()
            cfg=config_for(tasks,["2-1"],None,False,bootstrap_tests=24,
                           rag=False,coverage=False)
            quota=Quota(root/"quota.json",output_limit=100)
            run=root/"run"
            def no_api(*args,**kwargs):
                self.fail("bootstrap-solved target must not call Qwen")
            result=execute(run,tasks,cfg,quota,chat=no_api,report=lambda _:None)
            self.assertEqual(result["stop_reason"],"complete")
            self.assertEqual(result["results"]["2-1"]["status"],"verified")
            self.assertEqual(quota.summary()["requests"],0)
            state=json.loads((run/"bootstrap.json").read_text())
            self.assertTrue(state["2"]["complete"])
            journal=(run/"checks.jsonl").read_bytes()
            result=execute(run,tasks,cfg,quota,chat=no_api,report=lambda _:None)
            self.assertEqual(result["stop_reason"],"complete")
            self.assertEqual((run/"checks.jsonl").read_bytes(),journal)

    def test_bootstrap_requires_trusted_local_sharing(self):
        tasks=task_map()
        with self.assertRaises(ValueError):
            config_for(tasks,["2-1"],None,False,share=False,bootstrap_tests=24)
        with self.assertRaises(ValueError):
            config_for(tasks,["2-1"],"manifest.json",False,bootstrap_tests=24)
