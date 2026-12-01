"""Regression tests for stale-run recovery, method attribution, RAG and budgets."""
import json
from pathlib import Path
import sqlite3
from contextlib import closing
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from agent.bench import config_for, execute, method_attribution, reverify_run
from agent.contest import export as export_external, summarize as summarize_external
from agent.quota import Quota, budget_profile
from evaluation.dataset import load_task
from evaluation.external import load_manifest
from evaluation.storage import RunStore
from retrieval import rag

from test_external_agent import fixture as external_fixture


class StaleRunTests(unittest.TestCase):
    def test_v1_plan_is_not_resumed_by_v2_executor(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"old"
            root.mkdir()
            (root/"benchmark-plan.json").write_text(json.dumps({"version":1}))
            tasks={"2":load_task("2")}
            cfg=config_for(tasks,["2"],None,False,rag=False,coverage=False)
            with self.assertRaisesRegex(ValueError,"version-1"):
                execute(root,tasks,cfg,Quota(Path(d)/"quota.json"),
                        chat=lambda *a,**k:self.fail("must not call model"))

    def test_explicit_reverify_uses_new_directory_and_current_fingerprint(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            source=base/"old-run"
            source.mkdir()
            task=load_task("2")
            solution=task.solutions[0]
            store=RunStore(source)
            stdin="1 1\n1\n1\n"
            input_id=store.save_input(task.id,stdin)
            old={"problem_id":task.id,"solution_id":solution["id"],"fingerprint":"f"*64,
                 "input_hash":input_id,"input_bytes":len(stdin),"strategy":"stress_test",
                 "status":"verified","verdict":"WA","timestamp":"2026-01-01T00:00:00Z"}
            (source/"checks.jsonl").write_text(json.dumps(old)+"\n")
            (source/"benchmark-plan.json").write_text(json.dumps({"version":1}))
            original=(source/"checks.jsonl").read_bytes()
            target=base/"reverified"
            def checked(judge,text,solutions,workers=1):
                return {s["id"]:{"status":"verified","verdict":"WA","actual":"0",
                                 "expected":"1","execution":{"status":"OK"}}
                        for s in solutions}
            with patch("evaluation.benchmark.check_all",side_effect=checked):
                result=reverify_run(source,target,{"2":task})
            self.assertEqual((source/"checks.jsonl").read_bytes(),original)
            self.assertEqual(result["mode"],"explicit_reverification_only_no_resume")
            self.assertEqual(result["source_plan_version"],1)
            self.assertEqual(result["recheck_results"],{"verified":1})
            self.assertEqual(result["export"]["count"],1)
            self.assertFalse((target/"benchmark-plan.json").exists())
            new_store=RunStore(target)
            latest=new_store.lookup(task,solution,stdin)
            self.assertEqual(latest["fingerprint"],task.fingerprint(solution))
            self.assertEqual(latest["strategy"],"export_recheck")
            self.assertEqual(new_store.verified(task,solution)[0]["verdict"],"WA")
            with ZipFile(target/"submission.zip") as archive:
                self.assertEqual(archive.namelist(),[solution["id"]+".in"])
                self.assertEqual(archive.read(solution["id"]+".in"),stdin.encode())

    def test_reverify_refuses_same_or_nested_target(self):
        with tempfile.TemporaryDirectory() as d:
            source=Path(d)/"source"
            source.mkdir()
            (source/"checks.jsonl").write_text("")
            with self.assertRaisesRegex(ValueError,"new"):
                reverify_run(source,source,{"2":load_task("2")})
            with self.assertRaisesRegex(ValueError,"inside"):
                reverify_run(source,source/"child",{"2":load_task("2")})


class MethodAttributionTests(unittest.TestCase):
    def test_rejected_export_hit_is_historical_but_not_active(self):
        records=[
            {"solution_id":"2-1","fingerprint":"old","input_hash":"a",
             "status":"verified","verdict":"WA","strategy":"stress_test"},
            {"solution_id":"2-1","fingerprint":"current","input_hash":"a",
             "status":"candidate","verdict":"WA","strategy":"export_recheck"},
        ]
        result=method_attribution(records,"2-1","current")
        self.assertEqual(result["first_historical_hit_strategy"],"stress_test")
        self.assertIsNone(result["first_confirmed_after_recheck_strategy"])
        self.assertIsNone(result["active_method_contribution"])

    def test_successful_export_recheck_attributes_original_discovery_method(self):
        records=[
            {"solution_id":"2-1","fingerprint":"current","input_hash":"a",
             "status":"verified","verdict":"WA","strategy":"stress_test"},
            {"solution_id":"2-1","fingerprint":"current","input_hash":"a",
             "status":"verified","verdict":"WA","strategy":"export_recheck"},
        ]
        result=method_attribution(records,"2-1","current")
        self.assertEqual(result["first_historical_hit_strategy"],"stress_test")
        self.assertEqual(result["first_confirmed_after_recheck_strategy"],"stress_test")
        self.assertEqual(result["active_method_contribution"],"stress_test")

    def test_confirmation_uses_discovery_order_and_revokes_later_rejection(self):
        def row(key,method,status="verified"):
            return {"solution_id":"2-1","fingerprint":"current","input_hash":key,
                    "strategy":method,"status":status,"verdict":"WA" if status=="verified" else None}
        records=[row("a","first"),row("b","second"),row("b","export_recheck"),
                 row("a","export_recheck")]
        self.assertEqual(method_attribution(records,"2-1","current")["active_method_contribution"],"first")
        records.append(row("a","export_recheck","passed"))
        result=method_attribution(records,"2-1","current")
        self.assertEqual(result["first_historical_hit_strategy"],"first")
        self.assertEqual(result["active_method_contribution"],"second")
        records.append(row("b","export_recheck","error"))
        self.assertIsNone(method_attribution(records,"2-1","current")["active_method_contribution"])

    def test_unreadable_local_export_input_revokes_active_contribution(self):
        from evaluation.benchmark import export
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            task=load_task("2")
            solution=task.solutions[0]
            store=RunStore(root)
            record=store.append(task,solution,"1 1\n",{"status":"verified","verdict":"WA"},strategy="stress_test")
            store.input_path(task.id,record["input_hash"]).unlink()
            with patch("evaluation.benchmark.check_all") as judge:
                result=export([task],store,root/"submission.zip")
                judge.assert_not_called()
            self.assertEqual(result["count"],0)
            self.assertEqual(store.verified(task,solution),[])
            attribution=method_attribution(store.records,solution["id"],task.fingerprint(solution))
            self.assertEqual(attribution["first_historical_hit_strategy"],"stress_test")
            self.assertIsNone(attribution["active_method_contribution"])

    def test_external_export_persists_rejected_recheck(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)
            manifest=external_fixture(path/"manifest.json",supplied=True)
            task=load_manifest(manifest,trust_judge=True)["71"]
            solution=task.solutions[0]
            store=RunStore(path/"run")
            stdin="1 9\n"
            original={"status":"verified","verdict":"WA",
                      "evidence":{"validity":"trusted_validator","reproduced":True}}
            store.append(task,solution,stdin,original,strategy="stress_test")
            rejected={"status":"candidate","verdict":"WA",
                      "reason":"recheck no longer confirms trusted evidence",
                      "evidence":{"validity":"provisional_validator","reproduced":True}}
            with patch("agent.contest.check_external",return_value=rejected):
                metadata=export_external({"71":task},store,path/"submission.zip")
            current=RunStore(path/"run")
            self.assertEqual(metadata["verified"],0)
            self.assertEqual(len(metadata["failed_rechecks"]),1)
            self.assertEqual(current.verified(task,solution),[])
            self.assertEqual(current.lookup(task,solution,stdin)["strategy"],"export_recheck")
            self.assertEqual(summarize_external({"71":task},current)["verified"],0)
            attribution=method_attribution(current.records,solution["id"],task.fingerprint(solution))
            self.assertEqual(attribution["first_historical_hit_strategy"],"stress_test")
            self.assertIsNone(attribution["active_method_contribution"])


class RetrievalSnapshotTests(unittest.TestCase):
    def create_index(self,root):
        index=root/"index"
        index.mkdir(parents=True)
        db_path=index/"codehacks.sqlite"
        with closing(sqlite3.connect(db_path)) as db, db:
            db.executescript("""
                CREATE TABLE tasks(id TEXT PRIMARY KEY,title TEXT,tags TEXT,url TEXT,statement TEXT,input_spec TEXT);
                CREATE TABLE hacks(id INTEGER PRIMARY KEY,task_id TEXT,verdict TEXT,input TEXT,expected TEXT,actual TEXT,checker TEXT);
                INSERT INTO tasks VALUES ('1A','Example','math','https://example.com','statement','input');
                INSERT INTO hacks VALUES (1,'1A','WA','1','2','1','checker');
            """)
        return db_path

    def test_snapshot_distinguishes_lexical_and_embedding_and_tracks_index(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            db_path=self.create_index(root)
            with patch.object(rag,"ROOT",root), patch.object(rag,"DB",db_path), \
                 patch.object(rag,"VEC",root/"index"/"vectors.npz"):
                first=rag.runtime_snapshot()
                self.assertTrue(first["rag_available"])
                self.assertTrue(first["lexical_available"])
                self.assertFalse(first["embedding_available"])
                self.assertEqual(first["mode"],"lexical")
                self.assertEqual(first["database"]["tasks"],1)
                self.assertEqual(first["vector_index"]["max_length"],None)
                with closing(sqlite3.connect(db_path)) as db, db:
                    db.execute("INSERT INTO hacks VALUES (2,'1A','WA','2','3','2','checker')")
                second=rag.runtime_snapshot()
                self.assertNotEqual(first["resume_fingerprint"],second["resume_fingerprint"])

    def test_missing_index_is_visible_and_enabled_rag_fails_closed(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            with patch.object(rag,"ROOT",root), patch.object(rag,"DB",root/"index"/"codehacks.sqlite"), \
                 patch.object(rag,"VEC",root/"index"/"vectors.npz"):
                snapshot=rag.runtime_snapshot()
                self.assertFalse(snapshot["rag_available"])
                self.assertEqual(snapshot["mode"],"unavailable")
                task=load_task("2")
                with patch("retrieval.rag.runtime_snapshot",return_value=snapshot):
                    cfg=config_for({"2":task},["2"],None,False,rag=True,coverage=False)
                    with self.assertRaisesRegex(RuntimeError,"RAG is enabled but unavailable"):
                        execute(root/"run",{"2":task},cfg,Quota(root/"quota.json"),
                                chat=lambda *a,**k:self.fail("must not call model"))

    def test_wrong_vector_ids_reject_embedding_in_snapshot_and_search(self):
        import numpy as np
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            db=self.create_index(root)
            vec=root/"index"/"vectors.npz"
            np.savez(vec,ids=np.asarray(["unrelated"]),vectors=np.zeros((1,384),dtype=np.float32))
            (root/"model").mkdir()
            (root/"model"/"model.onnx").write_bytes(b"fixture")
            (root/"model"/"tokenizer.json").write_text("{}")
            with patch.object(rag,"ROOT",root),patch.object(rag,"DB",db),patch.object(rag,"VEC",vec):
                snapshot=rag.runtime_snapshot(verify_embedding=True)
                self.assertEqual(snapshot["mode"],"lexical")
                self.assertFalse(snapshot["vector_index"]["ok"])
                self.assertIn("vector IDs",snapshot["embedding_reason"])
                with patch.object(rag,"Embedder") as model:
                    searcher=rag.CountertestSearch()
                    self.assertEqual(searcher.mode,"lexical")
                    model.assert_not_called()
                    searcher.db.close()

    def test_resume_rejects_changed_index_before_api(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            db=self.create_index(root)
            task=load_task("2")
            with patch.object(rag,"ROOT",root),patch.object(rag,"DB",db),patch.object(rag,"VEC",root/"missing.npz"):
                cfg=config_for({"2":task},["2"],None,False,rag=True,coverage=False)
                with closing(sqlite3.connect(db)) as conn, conn:
                    conn.execute("INSERT INTO hacks VALUES (2,'1A','WA','2','3','2','checker')")
                with self.assertRaisesRegex(ValueError,"RAG environment/index changed"):
                    execute(root/"run",{"2":task},cfg,Quota(root/"quota.json"),
                            chat=lambda *a,**k:self.fail("must not call model"))
                self.assertFalse((root/"run").exists())

    def test_budget_profile_does_not_claim_team_target_is_enforced(self):
        profile=budget_profile()
        self.assertEqual(profile["configured_enforcement"]["per_task_total_default"],35000)
        self.assertEqual(profile["configured_enforcement"]["development_output_total"],200000)
        self.assertEqual(profile["configured_enforcement"]["benchmark_input_plus_output_total"],400000)
        self.assertEqual(profile["team_closed_stage_target"],{"input":500000,"output":500000})
        self.assertFalse(profile["team_target_enforced_by_this_harness"])
        self.assertFalse(profile["quota_history_reset"])


if __name__=="__main__":
    unittest.main()
