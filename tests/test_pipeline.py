import unittest

from main import solve
from tools.stress import stress_test


class PipelineTest(unittest.TestCase):
    def test_retrieval_first(self):
        def no_search(*args):
            self.fail("LLM must not run after verified retrieval")

        result = solve({}, retrieve=lambda _: ["bad"], search=no_search,
                       check=lambda p, t: {"status": "verified", "verdict": "WA"})
        self.assertEqual(result["input"], "bad")
        self.assertEqual(result["tests_checked"], 1)

    def test_agent_fallback_and_dedup(self):
        def search(problem, try_test):
            stress_test(["ok", "bad"], try_test)

        def check(problem, test):
            return {"status": "verified" if test == "bad" else "passed"}

        result = solve({}, retrieve=lambda _: ["ok"], search=search, check=check)
        self.assertEqual(result["input"], "bad")
        self.assertEqual(result["tests_checked"], 2)

    def test_candidate_not_verified(self):
        result = solve({}, retrieve=lambda _: ["maybe"], search=lambda p, t: None,
                       check=lambda p, t: {"status": "candidate"})
        self.assertEqual(result["status"], "candidate")

    def test_budget(self):
        result = solve({}, retrieve=lambda _: ["a", "b"], max_tests=1,
                       check=lambda p, t: {"status": "passed"})
        self.assertEqual(result["status"], "budget_exceeded")
        self.assertEqual(result["tests_checked"], 1)

    def test_unimplemented_agent(self):
        result = solve({})
        self.assertEqual(result["status"], "not_implemented")
