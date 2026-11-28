"""Explicit benchmark allowances preserve historical and hourly accounting."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent.quota import Quota, QuotaExceeded

class ExplicitRunQuotaTests(unittest.TestCase):
    def test_explicit_run_does_not_reset_ledger_or_legacy_scope(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"quota.json"
            old=Quota(path,clock=lambda:100)
            k,_=old.reserve([],20,scopes={"benchmark:old":{}})
            old.settle(k,{"prompt_tokens":600,"completion_tokens":20})
            with patch("agent.quota.BENCHMARK_TOTAL_LIMIT",620):
                with self.assertRaises(QuotaExceeded):
                    old.reserve([],20,scopes={"benchmark:new":{}})
                q=Quota(path,clock=lambda:100,run_budget=("benchmark:new",1200,40))
                k,cap=q.reserve([],100,scopes={"benchmark:new":{}})
                self.assertEqual(cap,40)
                q.settle(k,{"prompt_tokens":650,"completion_tokens":25})
                resumed=Quota(path,clock=lambda:100,run_budget=("benchmark:new",1200,40))
                k,cap=resumed.reserve([],100,scopes={"benchmark:new":{}})
                self.assertEqual(cap,15)
                resumed.settle(k,None)
                with self.assertRaises(QuotaExceeded):
                    resumed.reserve([],100,scopes={"benchmark:new":{}})
                self.assertEqual(resumed.scoped_summary("benchmark:old")["input"],600)
                self.assertEqual(resumed.summary()["requests"],3)
                with self.assertRaises(QuotaExceeded):
                    resumed.reserve([],1,scopes={"benchmark:other":{}})
    def test_explicit_budget_respects_hourly_accounting(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"quota.json"
            q=Quota(p,clock=lambda:100)
            k,_=q.reserve([],1)
            q.settle(k,{"prompt_tokens":449600,"completion_tokens":1})
            q=Quota(p,clock=lambda:100,run_budget=("benchmark:new",400000,200000))
            with self.assertRaises(QuotaExceeded):
                q.reserve([],1,scopes={"benchmark:new":{}})
