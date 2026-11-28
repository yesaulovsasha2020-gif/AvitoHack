import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from agent.reduce import minimize,reduce_run
from evaluation.dataset import load_task
from evaluation.storage import RunStore
from evaluation.benchmark import check_group,export


class ReductionTests(unittest.TestCase):
    def test_strict_budget_and_validity(self):
        calls=[]
        def accept(s):
            calls.append(s)
            return s.split()[0]=="2"
        result,checks,attempts=minimize("2 99999\n",accept,
                                      lambda s:len(s.split())==2,max_checks=3)
        self.assertLessEqual(checks,3)
        self.assertEqual(len(calls),checks)
        self.assertLess(len(result),"2 99999\n".__len__())
        self.assertEqual(result.split()[0],"2")

    def test_large_decimal_no_int_conversion(self):
        text="1\n"+"9"*4900+"\n"
        best,checks,_=minimize(text,lambda s:len(s.split()[1])>=4500,
                                lambda s:len(s.split())==2,max_checks=12)
        self.assertLess(len(best),len(text))
        self.assertGreaterEqual(len(best.split()[1]),4500)

    def test_real_reduction_and_original_unchanged(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            task=load_task(4)
            store=RunStore(path/"original")
            r=check_group(task,"1 1\n100\n100\n",store,solution_id="4-5")["4-5"]
            self.assertEqual(r["status"],"verified")
            before=store.journal.read_bytes()
            report=reduce_run(path/"original",path/"reduced",[task],max_checks=12)
            self.assertEqual(report["reduced"],1,report)
            self.assertEqual(store.journal.read_bytes(),before)
            result=export([task],RunStore(path/"reduced"),path/"submission.zip")
            self.assertEqual(result["count"],1)
            with ZipFile(path/"submission.zip") as z:
                self.assertLess(len(z.read("4-5.in")),len("1 1\n100\n100\n"))

    def test_export_fallback_and_reproducibility(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            task=load_task(2)
            store=RunStore(path)
            s=task.solutions[0]
            fake={"status":"verified","verdict":"WA"}
            bad=store.append(task,s,"1\n1\n",fake,strategy="test")
            store.append(task,s,"100\n100\n",fake,strategy="test")
            store.input_path(task.id,bad["input_hash"]).write_text("corrupted")
            with patch("evaluation.benchmark.check_all",return_value={s["id"]:fake}):
                r=export([task],store,path/"a.zip")
                self.assertEqual(r["count"],1)
                self.assertEqual(r["details"][s["id"]]["rejected"][0]["reason"],"ValueError")
                self.assertEqual(r["details"][s["id"]]["selected"]["input_bytes"],8)
                export([task],store,path/"b.zip")
            self.assertEqual((path/"a.zip").read_bytes(),(path/"b.zip").read_bytes())
