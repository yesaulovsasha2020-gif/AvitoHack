from dataclasses import replace
import json
from tempfile import TemporaryDirectory
import unittest

from agent.session import Session
from agent.loop import messages
from evaluation.dataset import load_task


class MathSessionTests(unittest.TestCase):
    def test_relevant_tools_and_hints_in_prompt(self):
        task=load_task("2")
        task=replace(task,solutions=[dict(s,code="hash1=0;mod1=101\nprint(hash1)") if s["id"]=="2-1" else s for s in task.solutions])
        with TemporaryDirectory() as path:
            session=Session(path,"2-1",task=task)
            payload=json.loads(messages(session)[1]["content"])
            self.assertIn("find_hash_collision",payload["tools"])
            self.assertIn("find_double_hash_collision",payload["tools"])
            self.assertTrue(payload["math_hints"])
            before=session.budget()
            result=session.call("find_hash_collision",{"base":31,"mod":101,"length":4,"budget":1000})
            self.assertEqual(result["status"],"found",result)
            self.assertTrue(result["verified_collision"])
            self.assertTrue(result["advisory"])
            self.assertFalse(session.solved)
            self.assertEqual(session.store.records,[])
            self.assertEqual(session.budget()["tests_left"],before["tests_left"])
            self.assertEqual(session.budget()["calls_left"],before["calls_left"]-1)
            self.assertGreater(session.state["active_s"],0)

    def test_irrelevant_tool_not_offered_or_executed(self):
        task=load_task("2")
        task=replace(task,statement="Read an integer.",solutions=[dict(s,code="print(1)") for s in task.solutions])
        with TemporaryDirectory() as path:
            session=Session(path,"2-1",task=task)
            self.assertNotIn("find_hash_collision",session.tools)
            result=session.call("find_hash_collision",{"base":31,"mod":101})
            self.assertEqual(result["status"],"invalid_tool_call")
