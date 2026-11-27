import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from zipfile import ZipFile

from evaluation.dataset import load_task
from evaluation.storage import RunStore
from evaluation.benchmark import check_group,summary,export

class StoreTests(unittest.TestCase):
    def test_roundtrip_reuse_and_export(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            store=RunStore(path)
            task=load_task(2)
            stdin="7\n7\n"
            fake={"status":"verified","verdict":"RE","actual":"","expected":"7",
                  "execution":{"status":"RE","cpu_s":0.001}}
            with patch("evaluation.benchmark.check_all",return_value={"2-1":fake}) as check:
                row=check_group(task,stdin,store,solution_id="2-1")["2-1"]
                self.assertEqual(store.read_input("2",row["input_hash"]),stdin)
                self.assertEqual(summary([task],store)["solved"],1)
                new=RunStore(path)
                self.assertTrue(check_group(task,stdin,new,solution_id="2-1")["2-1"]["cached"])
                self.assertEqual(check.call_count,1)
                result=export([task],new,path/"submission.zip")
                self.assertEqual(result["count"],1)
                self.assertEqual(check.call_count,2)
                with ZipFile(path/"submission.zip") as z:
                    self.assertEqual(z.namelist(),["2-1.in"])
                    self.assertEqual(z.read("2-1.in"),stdin.encode())
            self.assertEqual(len(RunStore(path).records),2)

    def test_non_scoring_and_failed_recheck(self):
        with tempfile.TemporaryDirectory() as name:
            store=RunStore(name)
            task=load_task(4)
            s=task.solutions[0]
            store.append(task,s,"1 1\n1\n1\n",{"status":"verified","verdict":"MLE"},strategy="test")
            self.assertEqual(summary([task],store)["solved"],0)
            store.append(task,s,"1 1\n1\n1\n",{"status":"verified","verdict":"WA"},strategy="test")
            with patch("evaluation.benchmark.check_all",return_value={s["id"]:{"status":"passed"}}):
                result=export([task],store,Path(name)/"out.zip")
            self.assertEqual(result["count"],0)
            self.assertEqual(summary([task],store)["solved"],0)

    def test_agent_view(self):
        task=load_task(3)
        p=task.agent_problem("3-1")
        self.assertEqual(p["time_limit_s"],0.5)
        self.assertNotIn("reference_code",p)
        self.assertNotIn("oracle",p)
