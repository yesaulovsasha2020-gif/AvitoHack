"""Explicit benchmark budgets apply to exactly one run."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent.contest_run import benchmark_command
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
    def test_explicit_million_token_budget_only_counts_its_own_reservations(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"quota.json"
            earlier=Quota(p,clock=lambda:100)
            k,_=earlier.reserve([],1)
            earlier.settle(k,{"prompt_tokens":2_000_000,"completion_tokens":600_000})
            with self.assertRaises(QuotaExceeded):
                earlier.reserve([],1)

            scope={"benchmark:new":{}}
            q=Quota(p,clock=lambda:100,run_budget=("benchmark:new",1_000_000,1_000_000))
            k,cap=q.reserve([],1_000_000,scopes=scope)
            self.assertEqual(cap,1_000_000)
            q.settle(k,{"prompt_tokens":999_600,"completion_tokens":800_000})
            with self.assertRaisesRegex(QuotaExceeded,"run input"):
                q.reserve([],1,scopes=scope)
            self.assertEqual(q.scoped_summary("benchmark:new")["input"],999_600)
            self.assertEqual(q.summary()["input"],2_999_600)

    def test_short_command_preserves_the_token_and_wall_limits(self):
        cmd=benchmark_command(1_000_000,1_000_000,40,Path("manifest.json"),Path("run"))
        self.assertEqual(cmd[:6],["timeout","-s","INT","-k","15s","2385s"])
        for flag,value in {"--run-input-budget":"1000000","--run-output-budget":"1000000",
                           "--wall-seconds":"2280","--task-total":"2000000"}.items():
            self.assertEqual(cmd[cmd.index(flag)+1],value)
