import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from agent.loop import run_loop
from agent.quota import Quota
from agent.session import Session
from evaluation.external import load_manifest
from agent.external import ExternalSession


class DiagnosticSessionTests(unittest.TestCase):
    def test_diagnostic_does_not_create_verified_judge_records(self):
        with TemporaryDirectory() as name:
            session = Session(name, "4-1")
            result = session.call("diagnose", {"inputs": [{"stdin": "2 1\n1 1\n1 9\n"}]})
            self.assertEqual(result["status"], "ok", result)
            self.assertTrue(result["advisory"])
            self.assertEqual(session.store.records, [])
            self.assertFalse(session.solved)
            self.assertEqual(session.budget()["tests_left"], 95)

    def test_unseen_external_task_gets_diagnostics_without_reference_leak(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            manifest = {"problems": [{"id": "819", "statement": "Read one positive integer and print its reciprocal.",
                "samples": [{"stdin": "1\n", "stdout": "1\n"}], "comparison": "tokens",
                "oracle": {"language": "python", "code": "SECRET_REFERENCE_MARKER=1\nprint(1/int(input()))"},
                "solutions": [{"id": "819-1", "language": "python", "code": "x=int(input())\nprint(1//x)"}]}]}
            path = root / "manifest.json"
            path.write_text(json.dumps(manifest))
            task = load_manifest(path, trust_judge=True)["819"]
            session = ExternalSession(root / "run", "819-1", task=task, mode="qwen")
            seen = []
            def chat(messages, **kwargs):
                seen.append(messages)
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"finish":true}'))],
                                       usage=SimpleNamespace(prompt_tokens=20, completion_tokens=5))
            run_loop(session, quota=Quota(root / "quota.json"), chat=chat, max_rounds=1,
                     allow_diagnostics=True)
            payload = json.loads(seen[0][1]["content"])
            self.assertIn("diagnose", payload["tools"])
            self.assertIn("analyze_source", payload["tools"])
            self.assertIn("python_ast", json.dumps(payload))
            self.assertNotIn("SECRET_REFERENCE_MARKER", json.dumps(seen))
            self.assertEqual(session.store.records, [])
