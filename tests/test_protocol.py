import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest

from agent.loop import messages, parse_action, run_loop
from agent.quota import Quota
from agent.session import Session


def reply(content, reason="stop"):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content), finish_reason=reason)],
                           usage=SimpleNamespace(prompt_tokens=20, completion_tokens=10))


class ProtocolTests(unittest.TestCase):
    def test_observed_generator_wire_format_is_recovered_without_changing_code(self):
        code = "import json\nprint(json.dumps(['1\\n']))"
        wire = json.dumps({"hypothesis": "test", "calls": ["generate_and_test"], "code": code})[:-1]
        action = parse_action(wire)
        self.assertEqual(action["calls"], [{"tool": "generate_and_test", "args": {"code": code}}])
        self.assertEqual(action["_protocol_repairs"], ["closed_root_object", "normalized_generator_call"])

    def test_incomplete_code_and_ambiguous_actions_are_rejected(self):
        for wire in ['{"calls":[{"tool":"generate_and_test","args":{"code":"unfinished',
                     '{"finish":true,"calls":[]}', '{"calls":["try_test"],"stdin":"1"}',
                     '{"calls":[{"tool":"try_test","args":{},"extra":1}]}',
                     '{"calls":[{"tool":"try_test","args":{}}]} trailing']:
            with self.subTest(wire=wire), self.assertRaises(ValueError):
                parse_action(wire)

    def test_api_failure_does_not_consume_search_round_or_release_reserve(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            session = Session(root / "run", "4-1", mode="qwen")
            quota = Quota(root / "quota.json")
            def fail(*args, **kwargs):
                raise RuntimeError("simulated transport failure")
            first = run_loop(session, quota=quota, chat=fail, max_rounds=1, max_tokens=50)
            self.assertEqual(first["status"], "api_error")
            self.assertEqual(session.state["rounds"], 0)
            self.assertEqual(quota.summary()["uncertain"], 1)
            resumed = Session(root / "run", "4-1", mode="qwen")
            calls = []
            def success(*args, **kwargs):
                calls.append(1)
                return reply('{"finish":true}')
            run_loop(resumed, quota=quota, chat=success, max_rounds=1, max_tokens=50)
            self.assertEqual(calls, [1])
            self.assertEqual(resumed.state["rounds"], 1)
            self.assertEqual(resumed.state["api_requests"], 2)
            self.assertEqual(quota.summary()["uncertain"], 1)

    def test_retry_after_prevents_another_request_until_resume_time(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            session = Session(root / "run", "4-1", mode="qwen")
            quota = Quota(root / "quota.json")
            class Limited(Exception):
                status_code = 429
                response = SimpleNamespace(headers={"Retry-After": "60"})
            def fail(*args, **kwargs):
                raise Limited()
            run_loop(session, quota=quota, chat=fail, max_rounds=1, max_tokens=50)
            def unexpected(*args, **kwargs):
                self.fail("should not call API during Retry-After")
            result = run_loop(session, quota=quota, chat=unexpected, max_rounds=1, max_tokens=50)
            self.assertEqual(result["status"], "api_error")
            self.assertGreater(session.state["last_api_error"]["retry_at"], time.time())
            self.assertEqual(quota.summary()["requests"], 1)

    def test_truncated_response_is_not_executed_and_feedback_survives_resume(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            session = Session(root / "run", "4-1", mode="qwen")
            quota = Quota(root / "quota.json")
            run_loop(session, quota=quota, chat=lambda *a, **k: reply('{"finish":true}', "length"),
                     max_rounds=1, max_tokens=50)
            self.assertFalse(session.state["finished"])
            ctx = json.loads(messages(session, session.state["protocol_feedback"])[1]["content"])
            self.assertIn("token limit", ctx["protocol_feedback"])
            session.state["stalled_rounds"] = 2
            offered = json.loads(messages(session)[1]["content"])["tools"]
            self.assertNotIn("try_test", offered)
            self.assertIn("generate_and_test", offered)
