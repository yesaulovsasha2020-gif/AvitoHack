import itertools
import random
import heapq
import unittest
from evaluation.checkers import (optimal_costs, file_manager_checker,
                                 tournament_checker)


def brute(names,start,target):
    n=len(names)
    dist=[100000]*n
    dist[start]=0
    queue=[(0,start)]
    prefixes={s[:i] for s in names for i in range(1,len(s)+1)}
    while queue:
        d,i=heapq.heappop(queue)
        if d!=dist[i]:
            continue
        if i==target:
            return d
        edges=[((i-1)%n,1),((i+1)%n,1)]
        for p in prefixes:
            for k in range(n):
                j=(i+k)%n
                if names[j].startswith(p):
                    edges.append((j,len(p)+1))
                    break
        for j,w in edges:
            if d+w<dist[j]:
                dist[j]=d+w
                heapq.heappush(queue,(d+w,j))


class CheckerTests(unittest.TestCase):
    def test_file_manager_examples(self):
        x="6\na\nb\nc\nd\ne\nf\n4\n4 3 1 6\n"
        self.assertEqual(optimal_costs(x),(2,1,2,1))
        self.assertTrue(file_manager_checker(x,"","2\nAlt\nd\n1\nup\n2\nAlt\na\n1\nup\n"))
        self.assertTrue(file_manager_checker(x,"","2 Alt d 1 up 2 up up 1 up"))
        self.assertFalse(file_manager_checker(x,"","3 down down down 1 up 2 up up 1 up"))
        self.assertFalse(file_manager_checker(x,"","2 Alt c 1 up 2 up up 1 up"))
        self.assertFalse(file_manager_checker(x,"","2 Alt d 1 up 2 up up 1 up extra"))

    def test_prefix_stays_on_current(self):
        x="6\na\nb\nc\nab\nd\ne\n1\n4\n"
        self.assertFalse(file_manager_checker(x,"","2 Alt a"))
        self.assertTrue(file_manager_checker(x,"","3 Alt a b"))

    def test_optimal_costs_against_brute(self):
        rng=random.Random(741)
        pool=["".join(p) for k in range(1,4) for p in itertools.product("abc",repeat=k)]
        for _ in range(100):
            n=rng.randrange(1,13)
            names=rng.sample(pool,n)
            targets=[rng.randrange(n) for _ in range(6)]
            x=f"{n}\n"+"\n".join(names)+"\n6\n"+" ".join(str(t+1) for t in targets)+"\n"
            self.assertEqual(optimal_costs(x),tuple(brute(names,a,b) for a,b in zip([0]+targets,targets)))

    def test_tournament(self):
        x="4\n3 3 3 3\n"
        self.assertTrue(tournament_checker(x,"","0 1 1 1 1 0 1 1 1 1 0 1 1 1 1 0"))
        self.assertTrue(tournament_checker(x,"","0 2 0 1 0 0 2 1 2 0 0 1 1 1 1 0"))
        self.assertFalse(tournament_checker(x,"","0 2 0 1 0 0 2 1 2 0 0 1 1 1 2 0"))
        self.assertFalse(tournament_checker(x,"","1 "*16))


class VerificationTests(unittest.TestCase):
    def test_runtime_failure_without_reference_requires_validation(self):
        from sandbox import check_test
        from unittest.mock import Mock
        execution = {"status":"RE","stdout":"","exit_code":1}
        runner = Mock(return_value=execution)
        problem = {"code":"unused","language":"python","validator":lambda s: s=="1\n"}
        self.assertEqual(check_test(problem,"1\n",runner=runner)["status"],"verified")
        self.assertEqual(runner.call_count,2)
        self.assertEqual(check_test(problem,"0\n",runner=runner)["status"],"invalid")
        problem.pop("validator")
        self.assertEqual(check_test(problem,"1\n",runner=runner)["status"],"candidate")

    def test_wall_timeout_not_verified(self):
        from sandbox import check_test
        problem = {"code":"unused","language":"python","validator":lambda s:True}
        runner = lambda *a,**k:{"status":"TLE","stdout":"","timeout_kind":"wall"}
        self.assertEqual(check_test(problem,"1\n",runner=runner)["status"],"candidate")
