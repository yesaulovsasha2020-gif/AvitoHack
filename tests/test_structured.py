import unittest

from agent.structured import proposals, structured_neighbors, mixed_neighbors
from evaluation.dataset import load_task, examples

class StructuredTests(unittest.TestCase):
    def test_counted_vectors(self):
        seed="2 5\n2 3\n4 5\n"
        v=load_task(4).judge["validator"]
        out=structured_neighbors(seed,v,64)
        self.assertIn("3 5\n2 3 2\n4 5 4\n",out)
        self.assertTrue(all(v(x) for x in out))

    def test_constrained_sum(self):
        v=load_task(7).judge["validator"]
        out=structured_neighbors("4\n3 3 3 3\n",v,64)
        self.assertTrue(any(x.startswith("4\n4 3 3 2") for x in out))
        self.assertTrue(all(v(x) for x in out))

    def test_prefix_words(self):
        seed="4\nabc\nxyz\naab\nbcd\n1\n4\n"
        v=load_task(3).judge["validator"]
        out=structured_neighbors(seed,v,64)
        self.assertTrue(any("\nabca\n" in x or "\naabc\n" in x for x in out))
        self.assertTrue(all(v(x) for x in out))

    def test_all_samples_deterministic_and_bounded(self):
        for pid in range(1,11):
            task=load_task(pid)
            for seed in examples(task):
                v=task.judge["validator"]
                first=mixed_neighbors(seed,v,24)
                self.assertEqual(first,mixed_neighbors(seed,v,24))
                self.assertEqual(len(first),len(set(first)))
                self.assertLessEqual(len(first),24)
                self.assertTrue(all(v(x) for x in first))
