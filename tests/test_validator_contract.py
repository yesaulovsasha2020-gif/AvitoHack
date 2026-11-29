"""Independent smoke tests for the input-validation protocol."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from evaluation.external import verify_scripts


class ValidatorContractTests(unittest.TestCase):
    def setUp(self):
        self.task = SimpleNamespace(samples=[{"stdin": "3\n", "stdout": "3\n"}])
        self.scripts = {"validator": {"language": "python", "code": "pass"}}

    def test_explicit_invalid_fixture_must_be_rejected(self):
        with patch("evaluation.external.validator_details", side_effect=[(True, None), (True, None)]):
            report = verify_scripts(self.task, self.scripts, "unknown", invalid_examples=["not an integer\n"])
        self.assertEqual(report["status"], "failed_samples")
        self.assertEqual(report["checks"][-1]["kind"], "negative")
        self.assertFalse(report["checks"][-1]["passed"])

    def test_valid_and_invalid_fixtures_pass(self):
        with patch("evaluation.external.validator_details", side_effect=[(True, None), (False, None)]):
            report = verify_scripts(self.task, self.scripts, "unknown", invalid_examples=["not an integer\n"])
        self.assertEqual(report["status"], "passed_samples")

    def test_validator_failure_is_not_a_valid_rejection(self):
        with patch("evaluation.external.validator_details", side_effect=[(True, None), (None, "validator crashed")]):
            report = verify_scripts(self.task, self.scripts, "unknown", invalid_examples=["not an integer\n"])
        self.assertEqual(report["status"], "failed_samples")
        self.assertEqual(report["checks"][-1]["reason"], "validator crashed")
