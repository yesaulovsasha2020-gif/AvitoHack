import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent import stress_templates as stress
from agent.rag_replay import adapt,select,plausible_layout
from agent.session import Session
from agent.external import ExternalSession
from agent.loop import messages
from evaluation.dataset import load_task
from evaluation.external import load_manifest
from test_external_agent import fixture,VALIDATOR,ORACLE


def record(text,ident=1):
    return {"source_task":"source","source_title":"test","ranking_score":1.0,
            "hack_id":ident,"source_verdict":"WA","input":text}


class ReplayTests(unittest.TestCase):
    def test_adapt_counted_batches_and_line_layout(self):
        samples=["12\n14\n"]
        self.assertIn("3\n5\n",list(adapt("2\n3 5\n7 9\n",samples)))
        self.assertIn("7\n9\n",list(adapt("2\n3 5\n7 9\n",samples)))
        self.assertIn("7\n9\n",list(adapt("7 9\n",samples)))
        self.assertIn("2\n1 2\n3 4\n",list(adapt("1 2 3 4",["3\n2 3\n4 5\n6 7\n"])))

    def test_replay_preserves_source_and_dedup(self):
        validator=load_task(2).judge["validator"]
        records=[record("7\n7\n"),record("7\n7\n",2),record("12 14\n",3)]
        rows,stats=select(records,["12\n14\n"],validator,"adapted",24)
        self.assertEqual(stats["unique_retrieved"],2)
        self.assertEqual(stats["direct_valid"],1)
        self.assertEqual(stats["adapted_valid"],1)
        self.assertEqual({r["kind"] for r in rows},{"direct","adapted"})
        self.assertEqual(rows[1]["input"],"12 14\n")
        self.assertEqual(rows[1]["candidate"],"12\n14\n")

    def test_layout_only_not_validation(self):
        self.assertTrue(plausible_layout("3 4\n",["1 2\n"]))
        self.assertTrue(plausible_layout("2\n1 2\n3 4\n",["1\n4 5\n"]))
        self.assertFalse(plausible_layout("1 2 3\n",["1 2\n"]))

    def test_real_local_replay_and_no_rag_flag(self):
        with tempfile.TemporaryDirectory() as name:
            session=Session(name,"2-1",share=False)
            with patch("agent.rag_replay.retrieved_for",return_value=([record("7\n7\n")],[])):
                result=session.call("rag_replay",{"limit":4,"method":"direct"})
            self.assertEqual(result["checked"],1,result)
            self.assertFalse(result["layout_only_filter"])
            self.assertEqual(result["retrieval_stats"]["direct_valid"],1)
            rows=(session.state_path.parent/"rag-provenance.jsonl").read_text().splitlines()
            self.assertEqual(json.loads(rows[0])["hack_id"],1)
            self.assertNotIn("rag_replay",json.loads(messages(session,allow_rag=False)[1]["content"])["tools"])

    def test_external_replay_is_provisional(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            task=load_manifest(fixture(path/"tasks.json"))["71"]
            session=ExternalSession(path/"run","71-1",task=task,share=False)
            self.assertEqual(session.call("rag_replay",{})["status"],"unavailable")
            session.call("install_judge",{"validator":VALIDATOR,"oracle":ORACLE})
            with patch("agent.rag_replay.retrieved_for",return_value=([record("1 9\n")],[])):
                r=session.call("rag_replay",{"limit":4,"method":"direct"})
            self.assertEqual(r["candidate_count"],1,r)
            self.assertTrue(r["layout_only_filter"])
            self.assertTrue(session.has_candidate)
            self.assertFalse(session.solved)


class StressTests(unittest.TestCase):
    def test_arrays_strings_matrices(self):
        arrays=list(stress.arrays(20,-3,8,7))
        self.assertEqual(arrays,list(stress.arrays(20,-3,8,7)))
        self.assertTrue(all(len(a)==20 and all(-3<=v<=8 for v in a) for a in arrays))
        self.assertTrue(all(len(s)==9 and set(s)<=set("ab") for s in stress.strings(9,"ab")))
        self.assertTrue(all(len(m)==4 and all(len(row)==3 for row in m)
                            for m in stress.matrices(4,3,-2,2)))

    def test_graphs_unique_connected(self):
        for kind in ("path","star","tree","cycle","complete","connected"):
            edges=stress.graphs(9,kind,20,7)
            self.assertEqual(len(edges),len(set(edges)))
            self.assertTrue(all(1<=a<b<=9 for a,b in edges))
            reached={1}
            for _ in range(9):
                for a,b in edges:
                    if a in reached or b in reached:
                        reached.update((a,b))
            self.assertEqual(reached,set(range(1,10)))
        self.assertEqual(stress.graphs(1,"connected",2),[])
        self.assertEqual(len(stress.graphs(5,"connected",100)),10)

    def test_numbers_and_intervals(self):
        numbers=stress.numbers(-100,100)
        self.assertIn(-64,numbers)
        self.assertIn(65,numbers)
        self.assertEqual((numbers[0],numbers[-1]),(-100,100))
        self.assertTrue(all(len(xs)==10 and all(-4<=a<=b<=7 for a,b in xs)
                            for xs in stress.intervals(10,-4,7)))

    def test_templates_in_real_docker(self):
        with tempfile.TemporaryDirectory() as name:
            session=Session(name,"2-1",share=False)
            r=session.call("generate_and_test",{
                "templates":True,"stop_on_hit":False,
                "code":"import json\nprint(json.dumps([str(n)+'\\n'+str(n)+'\\n' for n in stress.numbers(1,4)]))"})
            self.assertEqual(r["checked"],4,r)
            self.assertNotIn("generator_error",r["status"])
