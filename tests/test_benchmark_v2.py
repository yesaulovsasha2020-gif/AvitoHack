import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from agent.controller_policy import finite_precheck, bound_auxiliary


class V2Tests(unittest.TestCase):
    def test_prescreen_does_not_skip_uncertain(self):
        task=SimpleNamespace(judge={"validator":lambda x:x=="valid"})
        store=Mock(); sol={}
        for status in ("candidate","unknown"):
            store.lookup.return_value={"status":status}
            self.assertIsNone(finite_precheck(task,store,sol,"valid"))
        store.lookup.return_value={"status":"passed"}
        self.assertEqual(finite_precheck(task,store,sol,"valid"),"duplicate")
        store.lookup.return_value=None
        self.assertEqual(finite_precheck(task,store,sol,"bad"),"invalid")

    def test_auxiliary_limit_preserves_required(self):
        payload={"problem":{"code":"x"*20000},"tools":{"try_tests":"desc"},"pending_evidence":{"id":"a"},"protocol_feedback":"repair", "large_optional":"z"*10000}
        out=bound_auxiliary(payload)
        for key in ("problem","tools","pending_evidence","protocol_feedback"):
            self.assertEqual(out[key],payload[key])
        self.assertNotIn("large_optional",out)

    def test_auxiliary_preserves_budget(self):
        out=bound_auxiliary({"task_progress":{"token_budgets":{"input":123},"siblings":"x"*9000}})
        self.assertEqual(out["task_progress"]["token_budgets"],{"input":123})
