from pathlib import Path
import unittest

from sandbox.manual import check_folder, run_solution

ROOT = Path(__file__).resolve().parents[2] / "data/problems"


class ManualTests(unittest.TestCase):
    def test_real_task(self):
        results = check_folder(ROOT / "1", "1 2 1 1 1\n",
                               input_valid=True, comparison="tokens")
        self.assertEqual(len(results), 5)
        r = results["1-1"]
        self.assertEqual((r["status"], r["verdict"]), ("verified", "WA"), r)
        single = check_folder(ROOT / "1", "1 2 1 1 1\n", 1)
        self.assertEqual(list(single), ["1-1"])
        self.assertEqual(single["1-1"]["status"], "candidate")

    def test_raw(self):
        r = run_solution(ROOT / "1", "correct", "1 2 1 1 1\n")
        self.assertEqual(r["stdout"].split(), ["1", "1"])
        with self.assertRaises(ValueError):
            run_solution(ROOT / "1", 99, "")
