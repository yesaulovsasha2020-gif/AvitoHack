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

if __name__ == "__main__":
    unittest.main()
