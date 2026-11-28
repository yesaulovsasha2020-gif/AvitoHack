"""Minimal paired, end-to-end Docker regression. Scripted LLM; no paid API."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
import zipfile

from agent.bench import config_for,execute
from agent.quota import Quota
from evaluation.dataset import Task


def reply(action):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(action)),finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=20,completion_tokens=10))


@unittest.skipUnless(os.environ.get("AVITOHACK_TEST_PARALLEL_DOCKER")=="1","opt-in Docker")
class AdaptiveSmoke(unittest.TestCase):
    def test_controller_replaces_duplicate_family_and_exports_real_countertest(self):
        task=Task("984","Read integer x in 1..1000. Output x.\n**Ввод**\n```\n1\n```\n",
            [{"id":"984-1","language":"python","code":"x=int(input()); print(0 if x==137 else x)"}],
            {"validator":lambda s:len(s.split())==1 and s.strip().isdigit() and 1<=int(s)<=1000,
             "oracle":lambda s:s.strip()+"\n","comparison":"tokens","time_limit_s":1,"memory_limit_mb":256},
            "adaptive-smoke-v1")
        for enabled in (False,True):
            with self.subTest(adaptive=enabled),TemporaryDirectory() as d:
                root=Path(d)/"run";q=Quota(Path(d)/"quota.json");calls=[]
                cfg=config_for({task.id:task},[task.id],None,False,
                    rag=False,coverage=False,diagnostics=False,random_tests=0,bootstrap_tests=0,rag_tests=0,
                    parallel_search=True,adaptive_search=enabled,shared_triage=True,task_seconds=120,
                    finalize_seconds=10,background_tests=64,first_rounds=1,max_rounds=5,
                    task_total=80000,task_input=80000,task_output=40000,max_tokens=1800)
                def chat(msgs,**kw):
                    payload=json.loads(msgs[1]["content"])
                    quick="Quick-search role" in msgs[0]["content"]
                    progress=payload.get("task_progress",{})
                    reason=progress.get("adaptive_directive",{}).get("reason")
                    calls.append((quick,reason))
                    if quick and reason=="all_generators_exhausted":
                        profiles=progress["parallel"]["profiles"]
                        self.assertTrue(any(x["stopped"]=="duplicate_only" for x in profiles))
                        return reply({"hypothesis":"new structured family","test_family":"near boundary 137",
                            "calls":[{"tool":"generate_and_test","args":{
                                "code":"def generate(seed,count): return [str(136+seed+i)+'\\n' for i in range(count)]",
                                "seed":0,"count":1}}]})
                    if not quick and sum(not row[0] for row in calls)==1:
                        return reply({"hypothesis":"initial family","test_family":"fixed ten",
                            "calls":[{"tool":"generate_and_test","args":{
                                "code":"def generate(seed,count): return ['10\\n']","seed":0,"count":1}}]})
                    return reply({"finish":True})
                report=execute(root,{task.id:task},cfg,q,chat=chat,notify=lambda _:None)
                self.assertEqual(report["score"]["verified"],int(enabled))
                audit=json.loads((root/"audit.json").read_text())
                parallel=json.loads((root/"tasks/984/parallel.json").read_text())
                self.assertTrue(any(row["stopped"]=="duplicate_only" for row in parallel["profiles"].values()))
                with zipfile.ZipFile(root/"tasks/984/verified.zip") as archive:
                    if enabled:
                        self.assertEqual(archive.namelist(),["984-1.in"])
                        self.assertEqual(archive.read("984-1.in"),b"137\n")
                    else:
                        self.assertEqual(archive.namelist(),[])
                if enabled:
                    self.assertIn((True,"all_generators_exhausted"),calls)
                    self.assertEqual(audit["background_generator_authors"],{"quick":1})
                    self.assertEqual(audit["current_discovery_roles"],{"background":1})
                    self.assertEqual(parallel["counts"].get("unknown",0),0)
                    self.assertLessEqual(parallel["refresh_requests"],2)
                self.assertLessEqual(len(calls),5)
