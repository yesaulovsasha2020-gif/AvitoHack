import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from retrieval import find_tests, search_examples

class RetrievalTest(unittest.TestCase):
    def test_unknown_task_never_returns_foreign_input(self):
        self.assertEqual(list(find_tests({"id": "1132E", "statement": "knapsack"})), [])
        self.assertEqual(list(find_tests({"id": 4})), [])

    def test_exact_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "index"
            p.mkdir()
            with sqlite3.connect(p / "codehacks.sqlite") as db:
                db.execute("CREATE TABLE hacks(task_id TEXT, input TEXT)")
                db.executemany("INSERT INTO hacks VALUES (?,?)",
                               [("1132E", "10"), ("1132E", "10"), ("1132E", "100"), ("1A", "other")])
            with patch.dict(os.environ, {"AVITOHACK_RETRIEVAL_HOME": tmp}):
                self.assertEqual(list(find_tests({"codeforces_id": "1132E"})), ["10", "100"])
                self.assertEqual(list(find_tests({"codeforces_id": "1132F"})), [])

    def test_missing_database_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"AVITOHACK_RETRIEVAL_HOME": tmp}):
                self.assertEqual(list(find_tests({"codeforces_id": "1132E"})), [])

    def test_compact_examples(self):
        from retrieval import agent_tool
        class Fake:
            def search(self, *args):
                return [{"id": "1132E", "title": "Knapsack", "url": "https://codeforces.com/contest/1132/problem/E",
                         "tags": "dp", "similarity": .8, "statement": "s" * 1000, "input_spec": "i" * 1000,
                         "countertests": [{"id": 42, "verdict": "WRONG_ANSWER", "input": "10",
                                           "expected": None, "actual": "9", "checker": "mismatch"}]}]
        with patch.object(agent_tool, "_searcher", Fake()):
            result = search_examples({"statement": "рюкзак"}, max_result_chars=1200)
            self.assertLessEqual(len(json.dumps(result, ensure_ascii=False)), 1200)
            self.assertEqual(result[0]["countertests"][0]["input"], "10")
            self.assertIsNone(result[0]["countertests"][0]["expected"])
            self.assertEqual(len(result[0]["source_statement_excerpt"]), 350)

class LexicalFallbackTest(unittest.TestCase):
    def test_vector_settings_keep_legacy_queries_compatible(self):
        import numpy as np
        from retrieval.rag import vector_length, EMBED_VERSION
        self.assertEqual(vector_length({}),192)
        self.assertEqual(vector_length({"max_length":np.asarray(512),"embedding_version":np.asarray(EMBED_VERSION)}),512)
        with self.assertRaises(ValueError):
            vector_length({"max_length":np.asarray(900)})
        with self.assertRaises(ValueError):
            vector_length({"embedding_version":np.asarray("other model")})

    def test_real_sqlite_without_embedding_files(self):
        from retrieval import rag
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            db_path=root/"codehacks.sqlite"
            with sqlite3.connect(db_path) as db:
                db.executescript("CREATE TABLE tasks(id TEXT,title TEXT,tags TEXT,url TEXT,statement TEXT,input_spec TEXT); CREATE TABLE hacks(id INTEGER,task_id TEXT,verdict TEXT,input TEXT,expected TEXT,actual TEXT,checker TEXT);")
                db.executemany("INSERT INTO tasks VALUES (?,?,?,?,?,?)",[
                    ("1A","Euclidean GCD","number theory","https://example.com/a","greatest common divisor","two integers"),
                    ("2B","Strings","strings","https://example.com/b","substring matching","a string")])
                db.executemany("INSERT INTO hacks VALUES (?,?,?,?,?,?,?)",[
                    (1,"1A","WRONG_ANSWER","12\\n14","2","3","mismatch"),
                    (2,"2B","WRONG_ANSWER","abc","yes","no","mismatch")])
            with patch.object(rag,"ROOT",root),patch.object(rag,"DB",db_path),patch.object(rag,"VEC",root/"missing.npz"):
                engine=rag.CountertestSearch()
                try:
                    result=engine.search("Найдите наибольший общий делитель",top_k=1)
                    self.assertEqual(result[0]["id"],"1A")
                    self.assertEqual(result[0]["search_mode"],"lexical")
                    self.assertEqual(len(result[0]["countertests"]),1)
                finally:
                    engine.db.close()

if __name__ == "__main__":
    unittest.main()
