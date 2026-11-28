"""Public archive normalization and independent expanded index regressions."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import numpy as np

from retrieval import extra_sources as extra, rag


def row(idx,**data):
    return {"row_idx":idx,"row":data,"truncated_cells":[]}


def archive(path,source,records):
    path.write_text("".join(json.dumps(r)+"\n" for r in records))
    path.with_suffix(path.suffix+".manifest.json").write_text(json.dumps({
        "source":source,"archive_sha256":extra.sha_file(path)}))


def schema(db):
    db.executescript("""
    CREATE TABLE tasks(id TEXT PRIMARY KEY,title TEXT,statement TEXT,input_spec TEXT,output_spec TEXT,tags TEXT,url TEXT);
    CREATE TABLE hacks(id INTEGER PRIMARY KEY,task_id TEXT,verdict TEXT,input TEXT,expected TEXT,actual TEXT,checker TEXT);
    CREATE INDEX by_task ON hacks(task_id);
    """)


class ExtraSourcesTests(unittest.TestCase):
    def cc(self,idx=0,cf=1):
        return row(idx,name="Archive problem",description="Find the integer gcd of two numbers.",
                   cf_contest_id=cf,cf_index="A",cf_tags=["math"],input_file="",
                   generated_tests={"input":["1 2\n","1 2\n","[truncated]","3 4\n"],"output":["SECRET_EXPECTED"]},
                   public_tests={"input":["1 2\n"],"output":["SECRET_PUBLIC"]},
                   private_tests={"input":["PRIVATE_INPUT"]},solutions={"solution":["SECRET_SOURCE"]})

    def test_only_complete_public_generated_input(self):
        r=self.cc()
        n=extra.normalize("codecontests",r)
        self.assertEqual(n["cf"],"1A")
        self.assertCountEqual([x["stdin"] for x in n["tests"]],["1 2\n","3 4\n","1 2\n"])
        self.assertEqual(n,extra.normalize("codecontests",r))
        encoded=json.dumps(n)
        self.assertNotIn("SECRET_",encoded)
        self.assertNotIn("PRIVATE_INPUT",encoded)
        r["truncated_cells"]=["generated_tests"]
        self.assertEqual(len(extra.normalize("codecontests",r)["tests"]),1)
        r["row"]["input_file"]="input.txt"
        self.assertIsNone(extra.normalize("codecontests",r))
        h=extra.normalize("hardtests",row(1,pid="other",question_title="title",
                           question_content="body",url="https://example.com/p",
                           public_test_cases=[{"input":"1\n","output":"SECRET","testtype":"stdin"},
                                              {"input":"function args","testtype":"functional"}]))
        self.assertEqual(h["tests"],[{"kind":"public_tests","stdin":"1\n"}])
        self.assertNotIn("SECRET",json.dumps(h))

    def test_fetch_pins_observed_revision_and_preserves_no_code(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"extra.jsonl"
            def get(url):
                return {"rows":[self.cc()],"num_rows_total":1},"a"*64
            with patch.object(extra,"metadata",return_value="fixture-revision"),patch.object(extra,"request_json",side_effect=get):
                m=extra.fetch_source("codecontests",p,1)
            self.assertEqual(m["counts"]["tasks"],1)
            self.assertEqual(m["archive_sha256"],extra.sha_file(p))
            self.assertNotIn("SECRET",p.read_text())
            self.assertTrue(p.with_suffix(".jsonl.manifest.json").exists())
            p2=Path(d)/"changed.jsonl"
            with patch.object(extra,"metadata",side_effect=["first","second"]),patch.object(extra,"request_json",side_effect=get):
                with self.assertRaisesRegex(RuntimeError,"revision changed"):
                    extra.fetch_source("codecontests",p2,1)
            self.assertFalse(p2.exists())

    def test_build_lexical_dedup_and_provenance(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); base=root/"base"; (base/"index").mkdir(parents=True)
            db_path=base/"index"/"codehacks.sqlite"
            with sqlite3.connect(db_path) as db:
                schema(db)
                db.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?)",("1A","gcd","gcd numbers","","","math","https://codeforces.com/contest/1/problem/A"))
                db.execute("INSERT INTO hacks VALUES (?,?,?,?,?,?,?)",(1,"1A","WRONG_ANSWER","1 2\n","x","y","existing"))
            original=extra.sha_file(db_path)
            p=root/"cc.jsonl"
            archive(p,"codecontests",[extra.normalize("codecontests",self.cc())])
            h=root/"ht.jsonl"
            archive(h,"hardtests",[extra.normalize("hardtests",row(1,pid="unique",question_title="strange quasar",question_content="quasar brightness measurement",url="https://example.org/quasar",public_test_cases=[{"input":"9\n","testtype":"stdin"}]))])
            out=root/"new"
            result=extra.build(base,out,[p,h],lexical_only=True)
            self.assertEqual(result["before"],{"tasks":1,"inputs":1})
            self.assertEqual(result["after"],{"tasks":2,"inputs":3})
            self.assertEqual(extra.sha_file(db_path),original)
            with sqlite3.connect(out/"index"/"codehacks.sqlite") as db:
                self.assertEqual(db.execute("SELECT verdict,input,expected,actual FROM hacks WHERE task_id='1A' AND id<0").fetchall(),
                                 [("codecontests:generated_tests","3 4\n",None,None)])
            with patch.object(rag,"ROOT",out),patch.object(rag,"DB",out/"index"/"codehacks.sqlite"),patch.object(rag,"VEC",out/"index"/"vectors.npz"):
                snap=rag.runtime_snapshot()
                self.assertTrue(snap["rag_available"])
                self.assertIn("extra_sources",snap["files"])
                engine=rag.CountertestSearch()
                try:
                    matched=engine.search("quasar brightness measurement",top_k=1)[0]
                    self.assertEqual(matched["countertests"][0]["verdict"],"hardtests:public_tests")
                finally:
                    engine.db.close()
            with self.assertRaises(ValueError):
                extra.build(base,base,[p],lexical_only=True)
            p.write_text(p.read_text()+"\n")
            with self.assertRaisesRegex(ValueError,"changed extra archive"):
                extra.build(base,root/"bad",[p],lexical_only=True)

    def test_vector_merge_reorders_newly_linked_existing_tasks(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); base=root/"base"; (base/"index").mkdir(parents=True)
            (base/"model").mkdir()
            db_path=base/"index"/"codehacks.sqlite"
            with sqlite3.connect(db_path) as db:
                schema(db)
                for pid in ("1A","2A"):
                    db.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?)",(pid,pid,"body","","","",pid))
                db.execute("INSERT INTO hacks VALUES (?,?,?,?,?,?,?)",(1,"2A","WRONG_ANSWER","5\n",None,None,""))
            v=np.zeros((1,384),dtype=np.float32); v[0,0]=1
            np.savez(base/"index"/"vectors.npz",ids=np.asarray(["2A"]),vectors=v)
            p=root/"cc.jsonl"
            archive(p,"codecontests",[extra.normalize("codecontests",self.cc())])
            class Embed:
                def encode(self,texts,prefix):
                    rows=np.zeros((len(texts),384),dtype=np.float32); rows[:,1]=1
                    return rows
            out=root/"new"
            with patch.object(rag,"checked_embedder",return_value=Embed()) as check:
                result=extra.build(base,out,[p])
            check.assert_called_once_with(192)
            self.assertEqual(result["vector_count"],2)
            with np.load(out/"index"/"vectors.npz",allow_pickle=False) as data:
                self.assertEqual(data["ids"].tolist(),["1A","2A"])
                self.assertEqual(rag.vector_length(data),192)
                self.assertEqual(data["vectors"][:,0].tolist(),[0,1])
                self.assertEqual(data["vectors"][:,1].tolist(),[1,0])


if __name__=="__main__":
    unittest.main()
