"""Offline regressions for the model-facing request, not replayed model answers."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agent.feedback import compact_prompt_feedback
from agent.loop import messages, run_loop
from agent.quota import Quota
from agent.search_state import observation, record_round
from agent.session import Session
from test_audit_feedback import hash_task, reply


class PromptContextTests(unittest.TestCase):
    def test_new_workflow_metadata_survives_compaction(self):
        rejection={"status":"invalid","input_id":"bad","stdin":"2\n",
                   "reason":"missing values","reason_known":True}
        reuse={"sha256":"a"*64,"seed":1,"size":12,"checked_valid":3}
        raw={"status":"checked","counts":{"valid":1,"invalid":1},
             "unprocessed_unique":2,"invalid_example":rejection,
             "input_format_hint":"return complete stdin","validation_status":"invalid",
             "error_type":"AssertionError","line":7,"execution":"RE",
             "reusable_generator":reuse,"generator_id":"a"*64}
        p={"recent_attempts":[{"tool":"generate_and_test","result":raw}]}
        compact_prompt_feedback(p)
        result=p["recent_attempts"][0]["result"]
        for key in raw:
            self.assertEqual(result[key],raw[key],key)
        self.assertNotIn("samples",result)

    def test_one_error_counts_and_no_repeated_hypothesis(self):
        h = "Wrong invariant on a boundary input."
        artifact = {"artifact_id": "a" * 64, "total_chars": 1234}
        p = {"problem": {"statement": "whole statement" * 1000, "code": "whole source" * 1000,
                         "memory_limit_mb": 256, "time_limit_s": 2},
             "tools": {"history": "h", "get_artifact": "g"},
             "last_hypothesis": h,
             "failed_hypotheses": [{"hypothesis": h, "status": "tested_no_hit",
                                    "outcomes": [{"counts": {"passed": 3}}]}],
             "task_progress": {"checks_by_strategy": {"auto:bootstrap:x": 10,
                                                       "model:targeted:try_tests": 3},
                               "recent_target_inputs": [{"input_id": "x", "input_preview": "duplicate"}],
                               "token_budgets": {"input": 2000}},
             "recent_attempts": [
                 {"tool": "try_tests", "args": {"inputs_count": 3}, "result": {
                     "status": "checked", "counts": {"passed": 3}, "artifact": artifact,
                     "samples": [{"status": "passed", "input_id": "x", "input_preview": "duplicate"}]}},
                 {"tool": "generate_and_test", "args": {"count": 6}, "result": {
                     "status": "checked", "counts": {"valid": 1, "invalid": 3, "duplicate": 1, "verified": 0},
                     "requested": 6, "produced": 5, "unique": 4, "artifact": artifact,
                     "generation": {"requested": 6, "produced": 5, "unique": 4, "mode": "function_return"},
                     "samples": [{"status": "invalid", "input_id": "bad", "input_preview": "1\\n", "reason": None},
                                 {"status": "invalid", "input_id": "other", "input_preview": "2\\n"}]}}]}
        original = deepcopy(p)
        compact_prompt_feedback(p)
        self.assertEqual(p["problem"], original["problem"])
        self.assertEqual(p["tools"], original["tools"])
        self.assertEqual(json.dumps(p).count(h), 1)
        self.assertNotIn("outcomes", p["failed_hypotheses"][0])
        self.assertNotIn("recent_target_inputs", p["task_progress"])
        self.assertEqual(p["task_progress"]["prepass_checks_by_strategy"], {"auto:bootstrap:x": 10})
        self.assertEqual(p["task_progress"]["token_budgets"], {"input": 2000})
        self.assertNotIn("samples", p["recent_attempts"][0]["result"])
        r = p["recent_attempts"][1]["result"]
        self.assertEqual(r["counts"], original["recent_attempts"][1]["result"]["counts"])
        self.assertEqual((r["requested"], r["produced"], r["unique"]), (6, 5, 4))
        self.assertEqual(r["artifact"], artifact)
        self.assertEqual(len(r["samples"]), 1)
        self.assertEqual(r["samples"][0]["input_id"], "bad")
        self.assertIn("exact violation unknown", r["samples"][0]["reason"])

    def test_invalid_example_prefers_real_reason_and_keeps_artifact(self):
        with TemporaryDirectory() as d:
            s = Session(d, "2-1", mode="qwen")
            s.benchmark_context = {}
            raw = {"status": "checked", "counts": {"invalid": 2}, "samples": [
                {"status": "invalid", "input_id": "a", "input_preview": "1", "reason": "first reason"},
                {"status": "invalid", "input_id": "b", "input_preview": "2", "reason": "second reason"}]}
            with patch.object(s, "_dispatch", return_value=raw):
                s.call("try_tests", {"inputs": [{"stdin": "1"}, {"stdin": "2"}]})
            p = json.loads(messages(s)[1]["content"])
            r = p["recent_attempts"][-1]["result"]
            self.assertEqual(r["samples"][0]["reason"], "first reason")
            self.assertEqual(len(r["samples"]), 1)
            page = s.call("get_artifact", {"artifact_id": r["artifact"]["artifact_id"]})
            self.assertEqual(page["status"], "ok")
            self.assertEqual(json.loads(page["content"])["samples"], raw["samples"])

    def test_pending_survives_history_reads_and_truncated_completion(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            s = Session(root / "run", "2-1", task=hash_task(), mode="qwen", code_mode=False)
            s.benchmark_context = {}
            result = s.call("find_hash_collision", {"base": 31, "mod": 101, "length": 8})
            self.assertEqual(result["status"], "found")
            record_round(s.state, [observation("find_hash_collision", result)])
            s.save()
            for _ in range(3):
                s.call("history", {"limit": 1})
            s = Session(root / "run", "2-1", task=hash_task(), mode="qwen", code_mode=False)
            s.benchmark_context = {}
            p = json.loads(messages(s)[1]["content"])
            self.assertIn("pending_evidence", p)
            self.assertIn("find_hash_collision", p["tools"])
            pair = next(x["result"]["strings"] for x in p["recent_attempts"] if x["tool"] == "find_hash_collision")
            self.assertEqual(pair, result["strings"])
            with patch.object(s, "call", wraps=s.call) as call:
                run_loop(s, quota=Quota(root / "quota.json"), max_rounds=1,
                         chat=lambda *a, **k: reply({"calls": [{"tool": "budget", "args": {}}]}, "length"),
                         allow_rag=False, allow_coverage=False)
                call.assert_not_called()
            p = json.loads(messages(s, s.state["protocol_feedback"])[1]["content"])
            self.assertIn("token limit", p["protocol_feedback"])
            self.assertIn("pending_evidence", p)
            self.assertEqual(s.state["rounds"], 1)

    def test_long_hypothesis_is_advisory_and_disabled_tools_are_not_executed(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            s = Session(root / "run", "2-1", mode="qwen")
            s.benchmark_context = {}
            def chat(req, **kw):
                self.assertIn("40 words", req[0]["content"])
                p = json.loads(req[1]["content"])
                for name in ("diagnose", "search_examples", "get_coverage"):
                    self.assertNotIn(name, p["tools"])
                self.assertIn("try_test", p["tools"])
                return reply({"hypothesis": "word " * 55, "calls": [
                    {"tool": "diagnose", "args": {}},
                    {"tool": "search_examples", "args": {}},
                    {"tool": "budget", "args": {}}]})
            with patch.object(s, "call", wraps=s.call) as call:
                run_loop(s, quota=Quota(root / "quota.json"), chat=chat, max_rounds=1,
                         allow_rag=False, allow_coverage=False, allow_diagnostics=False)
                self.assertEqual([x.args[0] for x in call.call_args_list], ["budget"])
            self.assertEqual(s.state.get("protocol_errors", 0), 0)
            self.assertEqual(len(s.state["last_hypothesis"].split()), 55)

    def test_task_progress_separates_prepass_from_target_trace(self):
        from types import SimpleNamespace
        from agent.bench import task_context
        from evaluation.dataset import load_task
        task = load_task("2")
        target = next(s for s in task.solutions if s["id"] == "2-1")
        fp = task.fingerprint(target)
        rows = [dict(problem_id="2", solution_id="2-1", fingerprint=fp,
                     input_hash="prepass", status="passed", strategy="auto:bootstrap:test"),
                dict(problem_id="2", solution_id="2-1", fingerprint=fp,
                     input_hash="model", status="invalid", strategy="model:targeted:try_tests"),
                dict(problem_id="3", solution_id="3-1", fingerprint="foreign",
                     input_hash="foreign", status="passed", strategy="auto:bootstrap:test")]
        store = SimpleNamespace(records=rows, verified=lambda task, sol: False)
        with TemporaryDirectory() as d, patch("agent.bench.RunStore", return_value=store), \
             patch("agent.bench.remaining", return_value=["2-1"]):
            progress = task_context(Path(d), task, {}, {}, "2-1")
        self.assertEqual(progress["prepass_checks_by_strategy"], {"auto:bootstrap:test": 1})
        self.assertEqual(progress["prior_target_input"]["input_id"], "prepass")
        self.assertNotIn("recent_target_inputs", progress)

    def test_pending_diagnostic_line_survives_other_tools(self):
        with TemporaryDirectory() as d:
            s = Session(d, "2-1", mode="qwen")
            s.benchmark_context = {}
            finding = {"kind": "runtime", "line": 19, "message": "specific diagnostic message", "source": "a[i]"}
            raw = {"status": "ok", "advisory": True,
                   "reports": [{"status": "observed", "input_id": "input", "findings": [finding]}]}
            with patch.object(s, "_dispatch", return_value=raw):
                r = s.call("diagnose", {"inputs": [{"stdin": "example"}]})
            record_round(s.state, [observation("diagnose", r)])
            for _ in range(3):
                s.call("budget", {})
            p = json.loads(messages(s, allow_diagnostics=True)[1]["content"])
            row = next(r for r in p["recent_attempts"] if r["tool"] == "diagnose")
            self.assertEqual(row["result"]["reports"][0]["findings"], [finding])
            self.assertEqual(p["pending_evidence"]["tool"], "diagnose")
            self.assertIn("diagnose", p["tools"])
            self.assertEqual(p["problem"], s.problem)
