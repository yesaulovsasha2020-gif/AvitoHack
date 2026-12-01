import unittest
from unittest.mock import Mock

from evaluation.checkers import file_manager_checker, file_manager_input, tournament_checker
from evaluation.fixture_review import (ComparisonPolicy, compare_output,
                                      review_fixture, review_cpu_times)


class ComparisonTests(unittest.TestCase):
    def test_exact_tokens(self):
        p = ComparisonPolicy("tokens")
        self.assertEqual(compare_output("", "1 2\n", "1\n2", p), "correct")
        self.assertEqual(compare_output("", "1 2", "2 1", p), "incorrect")
        self.assertEqual(compare_output("", None, "1", p), "unknown")
        self.assertEqual(compare_output("", "1", None, p), "unknown")

    def test_numeric_tolerance(self):
        p = ComparisonPolicy("numeric", abs_tol="0.000001")
        for actual, expected in [("1.000001", "correct"),
                                 ("0.999999", "correct"),
                                 ("1.000001000000000001", "incorrect"),
                                 ("NaN", "incorrect"), ("inf", "incorrect"),
                                 ("1e999999999", "unknown"), ("1 2", "incorrect")]:
            with self.subTest(actual=actual):
                self.assertEqual(compare_output("", "1", actual, p), expected)
        self.assertEqual(compare_output("", "NaN", "1", p), "unknown")
        self.assertEqual(compare_output("", "1e1001", "1", p), "unknown")

    def test_relative_tolerance(self):
        p = ComparisonPolicy("numeric", rel_tol="0.001", abs_tol="0.000001")
        self.assertEqual(compare_output("", "1000000 0", "1001000 0.000001", p), "correct")
        self.assertEqual(compare_output("", "1000000 0", "1001001 0.000001", p), "incorrect")

    def test_explicit_policy_only(self):
        for kwargs in ({"mode":"numeric"}, {"mode":"numeric","abs_tol":"NaN"},
                       {"mode":"numeric","abs_tol":"-1"},
                       {"mode":"semantic"}, {"mode":"tokens","abs_tol":"0.1"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                ComparisonPolicy(**kwargs)
        self.assertEqual(compare_output("", "1", "2", ComparisonPolicy()), "unknown")

    def test_semantic_alternative_and_bad_checker(self):
        def set_checker(stdin, expected, actual):
            return sorted(actual.split()) == ["a", "b"]
        p = ComparisonPolicy("semantic", checker=set_checker)
        self.assertEqual(compare_output("", "a b", "b a", p), "correct")
        self.assertEqual(compare_output("", "a b", "a a", p), "incorrect")
        self.assertEqual(compare_output("", "a a", "b a", p), "unknown")
        for result in (None, "ACCEPT", 1):
            p = ComparisonPolicy("semantic", checker=lambda *args: result)
            self.assertEqual(compare_output("", "a b", "b a", p), "unknown")
        p = ComparisonPolicy("semantic", checker=Mock(side_effect=RuntimeError))
        self.assertEqual(compare_output("", "a b", "b a", p), "unknown")


class IndependentReviewTests(unittest.TestCase):
    def test_unknown_invalid_and_malformed_input_block_comparison(self):
        checker = Mock(return_value=False)
        policy = ComparisonPolicy("semantic", checker=checker)
        for validator, validity in [(None, "unknown"), (lambda s: False, "invalid"),
                                    (lambda s: 1, "unknown"),
                                    (Mock(side_effect=ValueError), "unknown")]:
            r = review_fixture("input", "a", ["b", "b"], validator=validator, policy=policy)
            self.assertEqual(r.input_validity, validity)
            self.assertEqual(r.output_results, ("unknown", "unknown"))
            self.assertEqual(r.repeatability, "insufficient")
        checker.assert_not_called()

    def test_repeatability_separate_from_correctness(self):
        for outputs, repeatability in [(["1","1"], "consistent"),
                                       (["2","2"], "consistent"),
                                       (["1","2"], "mixed"),
                                       (["1",None], "insufficient"),
                                       (["1"], "insufficient")]:
            r = review_fixture("input", "1", outputs, validator=lambda s: True,
                               policy=ComparisonPolicy("tokens"))
            self.assertEqual(r.repeatability, repeatability)
            self.assertEqual(r.input_validity, "valid")

    def test_cpu_measurements(self):
        self.assertEqual(review_cpu_times([2.1,2.2], 2), "consistently_over")
        self.assertEqual(review_cpu_times([1.98,2.01], 2), "mixed")
        self.assertEqual(review_cpu_times([1.98,2.0], 2), "consistently_within")
        for samples in ([2.1], [2.1,None], [float("nan"), 2.1], [-1, 2.1]):
            self.assertEqual(review_cpu_times(samples, 2), "insufficient")
        with self.assertRaises(ValueError):
            review_cpu_times([1,1], 0)


class ExistingCheckerInputTests(unittest.TestCase):
    def test_file_manager_rejects_mismatched_query_count(self):
        for malformed in ("2\na\nb\n1\n1 2\n", "2\na\nb\n2\n1\n",
                          "2\na\na\n1\n2\n", "", "2\na\nb\n1\n3\n"):
            with self.subTest(malformed=malformed):
                with self.assertRaises(ValueError):
                    file_manager_input(malformed)
                self.assertFalse(file_manager_checker(malformed, "", "0 1 down"))

    def test_tournament_rejects_malformed_input(self):
        for malformed in ("", "2\n1\n", "2\n1 1 1\n", "2\n2 2\n", "x\n"):
            with self.subTest(malformed=malformed):
                self.assertFalse(tournament_checker(malformed, "", "0 1 1 0"))
        self.assertTrue(tournament_checker("2\n1 1\n", "", "0 1 1 0"))
