import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sqlite3

from retrieval import search_context
from retrieval import codeflaws

class CodeflawsTests(unittest.TestCase):
    def test_normalized_identifiers(self):
        self.assertEqual(codeflaws.features("int a=1; if(a<3) a++;"),
                         codeflaws.features("int x=1; if(x<8) x++;"))

    def test_repair(self):
        kinds, changes = codeflaws.repair("if (x < n) return 1;", "if (x <= n) return 1;")
        self.assertIn("comparison", kinds)
        self.assertEqual(changes[0]["after"], "if (x <= n) return 1;")

    def test_search_prefers_matching_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            dbpath=Path(tmp)/"flaws.sqlite"
            with sqlite3.connect(dbpath) as db:
                db.execute("CREATE TABLE bugs(id TEXT,task_id TEXT,bad TEXT,good TEXT,kinds TEXT,changes TEXT,tests TEXT)")
                for i, bad in enumerate(["while (b != 0) { a = a % b; }","printf(\"hello\");"]):
                    kinds,changes=codeflaws.repair(bad,bad+"\nreturn 0;")
                    db.execute("INSERT INTO bugs VALUES(?,?,?,?,?,?,?)",
                        (str(i),str(i)+"A",bad,bad,json.dumps(kinds),json.dumps(changes),
                         json.dumps([{"input":"1 1","expected":"1"}])))
            with patch.object(codeflaws,"DB",dbpath):
                result=codeflaws.BugSearch().search("while (y != 0) { x = x % y; }",top_k=1)
                self.assertEqual(result[0]["id"],"0")
                self.assertEqual(result[0]["countertests"][0]["input"],"1 1")

    def test_combined_budget_and_reuse(self):
        cached=[{"id":"1132E","payload":"a"*4000}]
        with patch("retrieval.search_examples",side_effect=AssertionError("unexpected retrieval")), patch("retrieval.search_bugs",return_value=[{"id":"b"}]) as bugs:
            result=search_context({},max_result_chars=1000,task_examples=cached)
            self.assertLessEqual(len(json.dumps(result,ensure_ascii=False)),1000)
            self.assertEqual(len(cached),1)
            self.assertEqual(bugs.call_args.kwargs["task_ids"],["1132E"])

if __name__=="__main__":
    unittest.main()
