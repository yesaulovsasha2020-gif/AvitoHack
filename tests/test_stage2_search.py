import time
import unittest
from agent.structural_search import bounded_families, upper_bounds
from agent.performance import search
from evaluation.dataset import load_task, examples


class Stage2Tests(unittest.TestCase):
    def test_public_input_pools_have_valid_cases(self):
        for pid in map(str,range(1,11)):
            task=load_task(pid)
            for perf in (False,True):
                with self.subTest(pid=pid,performance=perf):
                    rows=bounded_families(task.statement,examples(task),performance=perf,accept=task.judge["validator"])
                    self.assertTrue(rows)
                    self.assertEqual(len(rows),len({x for _,_,x in rows}))
                    self.assertTrue(all(task.judge["validator"](x) for _,_,x in rows))
                    self.assertLessEqual(len(rows),96)

    def test_large_scalar_and_graph_sizes(self):
        for pid,expected in [("2",10**9),("8",100000)]:
            task=load_task(pid)
            rows=bounded_families(task.statement,examples(task),performance=True,accept=task.judge["validator"])
            self.assertEqual(max(n for _,n,_ in rows),expected)

    def test_clock_and_parallel_vectors(self):
        for pid,prefix in [("4","parallel_arrays"),("5","clock_"),("6","fixed_vector_")]:
            task=load_task(pid)
            rows=bounded_families(task.statement,examples(task),performance=True,accept=task.judge["validator"])
            self.assertTrue(all(f.startswith(prefix) for f,_,_ in rows))
            self.assertGreater(len({n for _,n,_ in rows}),1)

    def test_bounds_and_deadline(self):
        self.assertIn(90000,upper_bounds(r"$N \leqslant 90\,000$"))
        self.assertIn(100,upper_bounds("не превышающее $100$"))
        self.assertEqual(bounded_families("",["12\n14\n"],deadline=time.monotonic()-1),[])

    def test_scheduler_uses_cpu_and_memory(self):
        order=[]
        def check(f,n,x):
            order.append((f,n))
            return {"status":"checked","timing":{"max_cpu_s":0.01,"max_memory_mb":250 if f=="mem" else 10,"memory_limit_mb":256},"counts":{"valid":1}}
        cases=[(f,n,str(n)) for f in ("cpu","mem") for n in (1,2,3)]
        self.assertEqual(search(cases,check,limit=3),3)
        self.assertEqual(set(order[:2]),{("cpu",3),("mem",3)})
        self.assertEqual(order[2],("mem",2))

    def test_scheduler_retires_invalid_family(self):
        order=[]
        def check(f,n,x):
            order.append(n);return {"status":"checked","counts":{"invalid":1}}
        self.assertEqual(search([("a",n,str(n)) for n in range(10)],check,limit=10),3)
        self.assertEqual(order,[9,8,7])
