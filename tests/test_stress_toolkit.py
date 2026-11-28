"""Universal stress templates, compact tool feedback, and sandbox integration."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agent import stress_templates as stress
from agent.stress_catalog import CATALOG, help_for
from agent.feedback import compact_result, size
from agent.generator import generate
from agent.loop import run_loop
from agent.external import ExternalSession
from agent.quota import Quota
from agent.bench import setup_prompt, install_generator
from test_generator_smoke import manifest, fake_sandbox
from test_audit_feedback import action

SOURCE = ("def generate(seed,count):\n"
          "    return [str(x)+'\\n' for x in "
          "stress.array(2,2,9,'alternating',seed)][:count]\n")


class StressTemplatesTests(unittest.TestCase):
    def test_arrays(self):
        for kind in ("random","equal","few","alternating","saw","mountain","outlier",
                     "ascending","descending","almost_sorted","distinct"):
            a=stress.array(16,-10,20,kind,19)
            self.assertEqual(len(a),16)
            self.assertTrue(all(-10<=x<=20 for x in a))
            self.assertEqual(a,stress.array(16,-10,20,kind,19))
        self.assertEqual(len(set(stress.array(20,-10,10,"distinct",0))),20)
        self.assertEqual(len(set(stress.array(10,-2**63,2**63-1,"distinct",0))),10)
        self.assertEqual(stress.array(5,2,2,"mountain"),[2]*5)

    def test_permutation(self):
        for n in (1,2,3,20,21):
            for kind in ("identity","reverse","random","rotate","adjacent","zigzag"):
                a=stress.permutation(n,kind,7)
                self.assertEqual(sorted(a),list(range(1,n+1)))

    def test_exact_edges_and_connectivity(self):
        for n in range(1,12):
            for kind in ("undirected","connected","dag","directed","bipartite"):
                total=n*(n-1)//2
                if kind=="directed":total*=2
                if kind=="bipartite":total=(n//2)*(n-n//2)
                for m in {total,min(total,n-1),max(n-1,total//2)}:
                    if m>total:continue
                    for seed in range(3):
                        e=stress.edges(n,m,kind,seed)
                        self.assertEqual(len(e),m)
                        self.assertEqual(len(set(e)),m)
                        self.assertTrue(all(1<=a<=n and 1<=b<=n and a!=b for a,b in e))
                        if kind in ("undirected","connected"):
                            self.assertTrue(all(a<b for a,b in e))
                        if kind=="connected":
                            adj={i:[] for i in range(1,n+1)}
                            for a,b in e:adj[a].append(b);adj[b].append(a)
                            reached={1}; todo=[1]
                            while todo:
                                for j in adj[todo.pop()]:
                                    if j not in reached:reached.add(j);todo.append(j)
                            self.assertEqual(len(reached),n)
                        if kind=="dag":
                            order={v:i for i,v in enumerate(stress.permutation(n,seed=seed))}
                            self.assertTrue(all(order[a]<order[b] for a,b in e))
                        if kind=="bipartite":
                            self.assertTrue(all(a<=n//2<b for a,b in e))
        for n in range(2,15):
            split=n//2
            total=split*(split-1)//2+(n-split)*(n-split-1)//2
            for m in (0,total//2,total):
                e=stress.edges(n,m,"disconnected",7)
                self.assertEqual(len(set(e)),m)
                self.assertTrue(all(1<=a<b<=n and (b<=split or a>split) for a,b in e))
        sparse=stress.edges(100000,100,"undirected",0)
        self.assertEqual(len(sparse),100)
        self.assertEqual([(a,b) for a,b,w in stress.weighted_edges(sparse,-5,9)],sparse)

    def test_ranges_matrices_and_geometry(self):
        for n in (1,2,9,10):
            for kind in ("random","full","point","nested","alternating","prefix","suffix"):
                rows=stress.ranges(n,17,kind,8)
                self.assertEqual(len(rows),17)
                self.assertTrue(all(1<=a<=b<=n for a,b in rows))
        for kind in ("random","equal","checkerboard","border","stripes","diagonal","sparse","dense"):
            grid=stress.matrix(3,5,-2,7,kind,5)
            self.assertEqual([len(x) for x in grid],[5]*3)
            self.assertTrue(all(-2<=v<=7 for row in grid for v in row))
        for kind in ("random","collinear","diagonal","corners","equal","distinct"):
            p=stress.points(9,-1,1,kind,3)
            self.assertEqual(len(p),9)
            self.assertTrue(all(-1<=a<=1 and -1<=b<=1 for a,b in p))
            if kind=="distinct":self.assertEqual(len(set(p)),9)

    def test_brackets_numbers_partitions_exhaustive(self):
        for n in (1,2,20):
            for kind in ("random","flat","nested"):
                s=stress.brackets(n,kind,10)
                bal=0
                for c in s:
                    bal+=1 if c=="(" else -1
                    self.assertGreaterEqual(bal,0)
                self.assertEqual(bal,0)
                self.assertEqual(len(s),2*n)
        for kind in ("equal","consecutive","extremes","common_factor","random"):
            pairs=stress.pairs(20,-7,11,kind,3)
            self.assertTrue(all(-7<=a<=11 and -7<=b<=11 for a,b in pairs))
            if kind=="common_factor":self.assertTrue(all(a%2==b%2==0 for a,b in pairs))
        for n in (1,2,12):
            a=stress.partition(123,n,2,5)
            self.assertEqual(len(a),n)
            self.assertEqual(sum(a),123)
            self.assertTrue(all(x>=2 for x in a))
        self.assertEqual(stress.partition(0,1),[0])
        self.assertEqual(stress.exhaustive(2,[0,1]),[[0,0],[0,1],[1,0],[1,1]])
        self.assertEqual(len(stress.exhaustive(64,[0,1],limit=3)),3)
        self.assertIn(1024,stress.sizes(1,1024))
        self.assertIn(1023,stress.sizes(1,1024))
        self.assertIn(999,stress.sizes(1,1024))

    def test_impossible_constraints_rejected(self):
        cases=[(stress.array,(3,0,1,"distinct")),
               (stress.edges,(4,2,"connected")), (stress.edges,(2,3)),
               (stress.edges,(1,0,"disconnected")), (stress.edges,(2,1,"disconnected")),
               (stress.points,(5,0,1,"distinct")), (stress.matrix,(1001,1000)),
               (stress.partition,(4,3,2)), (stress.exhaustive,(65,[0,1])),
               (stress.ranges,(0,1)), (stress.pairs,(1,1,1,"consecutive"))]
        for fn,args in cases:
            with self.subTest(fn=fn.__name__),self.assertRaises(ValueError):fn(*args)

    def test_legacy_and_compact_catalog(self):
        self.assertEqual(len(list(stress.arrays(4))),9)
        self.assertEqual(len(stress.graphs(4,"path")),3)
        self.assertEqual(len(list(stress.strings(4))),7)
        self.assertEqual(len(list(stress.matrices(2,2))),5)
        self.assertEqual(len(list(stress.intervals(2))),5)
        for name in ("all",*CATALOG):
            value=help_for(name)
            self.assertEqual(value,compact_result("stress_help",value))
            self.assertLessEqual(size(value),2600)


class StressAgentTests(unittest.TestCase):
    def exercise(self,real):
        with TemporaryDirectory() as d:
            root=Path(d)
            task=manifest(root/"manifest.json")["932"]
            s=ExternalSession(root/"run","932-1",task=task,mode="qwen",share=False)
            s.benchmark_context={}
            requests=[]
            def chat(req,**kw):
                payload=json.loads(req[1]["content"]);requests.append(payload)
                self.assertNotIn("PRIVATE_REFERENCE_SMOKE",json.dumps(req))
                if len(requests)==1:
                    self.assertIn("stress_help",payload["tools"])
                    return action("stress_help",{"category":"arrays"})
                self.assertEqual(len(requests),2)
                result=payload["recent_attempts"][-1]["result"]
                self.assertIn("stress.array(",result["catalog"][0])
                self.assertEqual(result["category"],"arrays")
                return action("generate_and_test",{"code":SOURCE,"seed":7,"count":2,"templates":True})
            def run():
                return run_loop(s,quota=Quota(root/"quota.json"),chat=chat,max_rounds=2,
                         allow_rag=False,allow_coverage=False)
            if real:
                import sandbox
                probe=sandbox.run("print(123)","python","",timeout_s=2,memory_mb=256)
                self.assertEqual(probe["status"],"OK",probe)
                result=run()
            else:
                def fake_request(code,**options):
                    self.assertEqual(code,SOURCE)
                    self.assertIn("def array(",options["library"])
                    self.assertEqual(options["seed"],7)
                    return {"cases":["2\n","9\n"],"info":{"status":"generated","produced":2}}
                with patch("agent.generator._request",side_effect=fake_request),patch("sandbox.run",side_effect=fake_sandbox):
                    result=run()
            self.assertEqual(result["status"],"verified",result)
            self.assertEqual(len(requests),2)
            self.assertEqual(s.state["tests"],2)
            self.assertEqual(s.state["calls"],2)
            self.assertEqual(s.store.verified(task,task.solutions[0])[0]["verdict"],"WA")
            self.assertIn("stress.array(",setup_prompt(task,s,False,True,False,None)[0]["content"])

    def test_mock_model_and_judge(self):
        self.exercise(False)

    @unittest.skipUnless(os.environ.get("AVITOHACK_TEST_STRESS_DOCKER")=="1","opt-in Docker integration")
    def test_real_docker_model_and_judge(self):
        self.exercise(True)

    @unittest.skipUnless(os.environ.get("AVITOHACK_TEST_STRESS_DOCKER")=="1","opt-in Docker integration")
    def test_real_docker_install_and_reuse(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            task=manifest(root/"manifest.json")["932"]
            s=ExternalSession(root/"run","932-1",task=task,share=False)
            result=install_generator(root/"run",task,s,SOURCE)
            self.assertEqual(result["status"],"generator_installed",result)
            self.assertEqual(s.store.records,[])
            s.benchmark_generator=(root/"run/tasks/932/generator.py").read_text()
            s.tools["stress_test"]="test installed generator"
            r=s.call("stress_test",{"seed":7,"count":2})
            self.assertEqual(r["status"],"verified",r)
            self.assertEqual(s.state["tests"],2)


if __name__=="__main__":
    unittest.main()
