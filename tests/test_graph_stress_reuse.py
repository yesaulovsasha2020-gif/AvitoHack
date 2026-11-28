"""Property tests and normal generator/judge integration on synthetic graphs."""
from collections import deque
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from agent import stress_templates as stress
from agent.bench import setup_prompt
from agent.generator import generate
from agent.loop import messages, run_loop
from agent.quota import Quota
from agent.session import Session
from agent.stress_catalog import graph_hint, help_for
from evaluation.dataset import Task, digest
from test_audit_feedback import reply

SOURCE = """def generate(seed,count,size=None):
    k=size or 1
    e=stress.diamond_chain(k,seed,max_n=31,max_m=40)
    return [str(3*k+1)+' '+str(len(e))+'\\n'+''.join(str(u)+' '+str(v)+'\\n' for u,v in e)]
"""


def distances(n,edges,directed=False):
    adj=[[] for _ in range(n+1)]
    for u,v in edges:
        adj[u].append(v)
        if not directed:
            adj[v].append(u)
    d={1:0}; ways={1:1}; q=deque([1])
    while q:
        u=q.popleft()
        for v in adj[u]:
            if v not in d:
                d[v]=d[u]+1
                ways[v]=0
                q.append(v)
            if d[v]==d[u]+1:
                ways[v]+=ways[u]
    return d,ways


def serialize(n,edges):
    return str(n)+" "+str(len(edges))+"\n"+"".join(f"{u} {v}\n" for u,v in edges)


def valid_graph(stdin):
    try:
        lines=stdin.splitlines()
        n,m=map(int,lines[0].split())
        e=[tuple(map(int,x.split())) for x in lines[1:]]
        return (1<=n<=31 and 0<=m<=40 and len(e)==m and len(set(e))==m
                and all(1<=u<v<=n for u,v in e) and len(distances(n,e)[0])==n)
    except (ValueError,IndexError):
        return False


def fixture_task(two=False):
    solutions=[{"id":"973-1","language":"python","code":"print(int(input().split()[0]))"}]
    if two:
        solutions.append({"id":"973-2","language":"python","code":"n,m=map(int,input().split());print(n)"})
    return Task("973","Given a connected graph, count shortest paths. Synthetic input: n m, then m edges; output n.",
                solutions,{"validator":valid_graph,"oracle":lambda text:text.split()[0]+"\n",
                           "time_limit_s":1,"memory_limit_mb":256,"comparison":"tokens"},"graph-fixture-v1")


def fake_request(code,**options):
    # Test fixture only; not host execution of generator source.
    assert code==SOURCE
    k=options.get("size",1)
    seed=options["seed"]
    return {"cases":[serialize(3*k+1,stress.diamond_chain(k,seed,max_n=31,max_m=40))],
            "info":{"status":"generated","requested":options["count"],"produced":1,"unique":1,"returned":1}}


class GraphProperties(unittest.TestCase):
    def assert_edges(self,n,m,e,simple=True,directed=False):
        self.assertEqual(len(e),m)
        self.assertTrue(all(1<=u<=n and 1<=v<=n and u!=v for u,v in e))
        if not directed:
            self.assertTrue(all(u<v for u,v in e))
        if simple:
            self.assertEqual(len(set(e)),m)
        self.assertEqual(len(distances(n,e,directed)[0]),n)

    def test_parallel_exact_connected_and_deterministic(self):
        for n,m in ((2,2),(4,6),(15,15),(100,500)):
            for seed in (0,1,29):
                e=stress.parallel_edges(n,m,seed,max_n=n,max_m=m)
                self.assert_edges(n,m,e,simple=False)
                self.assertEqual(len(set(e)),n-1)
                self.assertEqual(e,stress.parallel_edges(n,m,seed,max_n=n,max_m=m))

    def test_layered_shortest_paths(self):
        for width,layers in ((2,1),(3,2),(4,5)):
            n=2+width*layers
            m=2*width+(layers-1)*width**2
            for directed in (False,True):
                for seed in (0,5):
                    e=stress.layered_graph(width,layers,seed,max_n=n,max_m=m,directed=directed)
                    self.assert_edges(n,m,e,directed=directed)
                    d,ways=distances(n,e,directed)
                    self.assertEqual((d[n],ways[n]),(layers+1,width**layers))
                    self.assertEqual(e,stress.layered_graph(width,layers,seed,max_n=n,max_m=m,directed=directed))
                    if directed:
                        self.assertTrue(all(d[v]==d[u]+1 for u,v in e))

    def test_diamond_shortest_paths(self):
        for k in (1,2,9):
            n,m=3*k+1,4*k
            for directed in (False,True):
                for seed in (0,1,15):
                    e=stress.diamond_chain(k,seed,max_n=n,max_m=m,directed=directed)
                    self.assert_edges(n,m,e,directed=directed)
                    d,ways=distances(n,e,directed)
                    self.assertEqual((d[n],ways[n]),(2*k,2**k))
                    self.assertEqual(e,stress.diamond_chain(k,seed,max_n=n,max_m=m,directed=directed))
                    if directed:
                        self.assertTrue(all(d[v]==d[u]+1 for u,v in e))

    def test_caps_and_invalid_parameters(self):
        for fn,args,kwargs in (
            (stress.parallel_edges,(4,6),{"max_m":5}),
            (stress.parallel_edges,(4,3),{}),
            (stress.parallel_edges,(1,1),{}),
            (stress.layered_graph,(2,3),{"max_n":7}),
            (stress.layered_graph,(100000,100000),{}),
            (stress.layered_graph,(1,3),{}),
            (stress.diamond_chain,(4,),{"max_m":15}),
            (stress.diamond_chain,(4,),{"max_n":12}),
            (stress.diamond_chain,(0,),{}),
            (stress.diamond_chain,(True,),{}),
            (stress.diamond_chain,(3,),{"seed":-1}),
        ):
            with self.subTest(fn=fn.__name__,args=args,kwargs=kwargs),self.assertRaises(ValueError):
                fn(*args,**kwargs)

    def test_short_relevant_hint(self):
        self.assertIn("parallel_edges",graph_hint("Connected graph with parallel edges")["signature"])
        self.assertIsNone(graph_hint("Tree graph, no parallel edges"))
        self.assertIn("layered_graph",graph_hint("Find shortest distance in the graph")["signature"])
        self.assertIn("diamond_chain",graph_hint("Count shortest paths in a graph")["signature"])
        self.assertIsNone(graph_hint("Sort an array"))
        self.assertLess(len(json.dumps(help_for("graphs"))),1600)
        with TemporaryDirectory() as d:
            s=Session(d,"973-1",task=fixture_task(),mode="qwen")
            payload=json.loads(messages(s)[1]["content"])
            self.assertIn("diamond_chain",payload["stress_hint"]["signature"])
            self.assertNotIn("catalog",payload["stress_hint"])
            setup=setup_prompt(s.task,s,False,True,False,None)
            self.assertIn("stress_hint",json.loads(setup[1]["content"]))
            self.assertNotIn("stress.array(",setup[0]["content"])


class ReuseTests(unittest.TestCase):
    def test_replay_new_seeds_sizes_without_second_model_call(self):
        with TemporaryDirectory() as d:
            root=Path(d); task=fixture_task()
            s=Session(root/"run","973-1",task=task,mode="qwen",share=False)
            s.benchmark_context={}
            requests=[]
            def chat(req,**kw):
                requests.append(req)
                self.assertEqual(len(requests),1)
                return reply({"hypothesis":"test graph families","calls":[{"tool":"generate_and_test","args":{
                    "code":SOURCE,"seed":5,"count":1,"size":1,"replay_sizes":[2,3],
                    "templates":True,"stop_on_hit":False}}]})
            def runner(code,language,stdin,**kw):
                self.assertTrue(valid_graph(stdin))
                n=stdin.split()[0]
                return {"status":"OK","stdout":("0" if n=="10" else n)+"\n","stderr":""}
            with patch("agent.generator._request",side_effect=fake_request) as adapter, \
                 patch("sandbox.checker.run",side_effect=runner):
                r=run_loop(s,quota=Quota(root/"quota.json"),chat=chat,max_rounds=3,
                           allow_rag=False,allow_coverage=False)
            self.assertEqual(r["status"],"verified")
            self.assertEqual(len(requests),1)
            self.assertEqual(s.state["tests"],3)
            self.assertEqual([(c.kwargs["seed"],c.kwargs["size"]) for c in adapter.call_args_list],
                             [(5,1),(6,2),(7,3)])
            self.assertEqual([x["tool"] for x in s.trace()],["generate_and_test","stress_test","stress_test"])
            self.assertEqual([x["origin"] for x in s.trace()],["model","auto","auto"])
            resumed=Session(root/"run","973-1",task=task,mode="qwen",share=False)
            self.assertIn("stress_test",resumed.tools)
            meta,source=resumed._saved_generator()
            self.assertEqual((meta["sha256"],source),(digest(SOURCE),SOURCE))
            self.assertEqual(resumed.state["generator_auto_replays"],2)

    def test_duplicate_only_replay_stops_and_null_keeps_size(self):
        with TemporaryDirectory() as d:
            s=Session(d,"973-1",task=fixture_task(),share=False)
            text=serialize(4,stress.diamond_chain(1,0))
            def fixed(code,**options):
                return {"cases":[text],"info":{"status":"generated","produced":1,"unique":1}}
            with patch("agent.generator._request",side_effect=fixed) as adapter, \
                 patch("sandbox.checker.run",return_value={"status":"OK","stdout":"4\n","stderr":""}) as judge:
                result=s.call("generate_and_test",{"code":SOURCE,"seed":1,"count":1,"size":1,
                           "replay_sizes":[None,2],"templates":True})
                self.assertIn("reusable_generator",result)
                r=s.replay_generator()
                self.assertEqual(r["counts"]["duplicate"],1)
                self.assertIsNone(s.replay_generator())
                self.assertEqual(judge.call_count,1)
                self.assertEqual(adapter.call_count,2)
                self.assertEqual(adapter.call_args.kwargs["size"],1)
            self.assertEqual(s.state["tests"],1)

    def test_deadline_budget_and_invalid_source(self):
        for guard in ("deadline","budget","corrupt"):
            with self.subTest(guard=guard),TemporaryDirectory() as d:
                s=Session(d,"973-1",task=fixture_task(),share=False,max_tests=1 if guard=="budget" else 8)
                with patch("agent.generator._request",side_effect=fake_request) as adapter, \
                     patch("sandbox.checker.run",return_value={"status":"OK","stdout":"4\n","stderr":""}):
                    s.call("generate_and_test",{"code":SOURCE,"size":1,"count":1,
                            "replay_sizes":[2],"templates":True})
                    if guard=="deadline":
                        s.hard_deadline=time.monotonic()-1
                    elif guard=="corrupt":
                        s._generator_slot().with_suffix(".py").write_text("different")
                    self.assertIsNone(s.replay_generator())
                    self.assertEqual(adapter.call_count,1)

    def test_remaining_sibling_uses_saved_source_and_skips_solved(self):
        with TemporaryDirectory() as d:
            task=fixture_task(two=True)
            owner=Session(d,"973-1",task=task,share=True)
            owner.skip_solved=True
            executed=[]
            def runner(code,language,stdin,**kw):
                n=stdin.split()[0]
                executed.append((code,n))
                wrong=code==task.solutions[0]["code"] or n=="7"
                return {"status":"OK","stdout":("0" if wrong else n)+"\n","stderr":""}
            with patch("agent.generator._request",side_effect=fake_request),patch("sandbox.checker.run",side_effect=runner):
                r=owner.call("generate_and_test",{"code":SOURCE,"size":1,"count":1,
                            "replay_sizes":[2],"templates":True})
                self.assertEqual(r["status"],"verified")
                sibling=Session(d,"973-2",task=task,share=True)
                sibling.skip_solved=True
                self.assertIn("stress_test",sibling.tools)
                replay=owner.replay_generator(sibling)
                self.assertEqual(replay["status"],"verified")
                self.assertTrue(sibling.solved)
            self.assertNotIn((task.solutions[0]["code"],"7"),executed)
            self.assertEqual(sibling.state["tests"],1)

    @unittest.skipUnless(os.environ.get("AVITOHACK_TEST_GRAPH_DOCKER")=="1","opt-in real Docker regression")
    def test_real_docker_adapter_and_replay(self):
        # Actual adapter executes only in Docker, not this host test process.
        for n,expr in ((4,"stress.parallel_edges(4,6,seed,max_n=4,max_m=6)"),
                       (8,"stress.layered_graph(2,3,seed,max_n=8,max_m=12)"),
                       (10,"stress.diamond_chain(3,seed,max_n=10,max_m=12)")):
            code="def generate(seed,count):\n e="+expr+"\n return ["+repr(str(n)+" ")+"+str(len(e))+'\\n'+''.join(f'{u} {v}\\n' for u,v in e)]"
            cases,info=generate(code,3,1)
            self.assertIsNotNone(cases,info)
            self.assertEqual(int(cases[0].split()[0]),n)
            rows=cases[0].splitlines()
            self.assertEqual(len(rows)-1,int(rows[0].split()[1]))
        cases,info=generate("def generate(seed,count): return ['1\\n']",0,1,size=2)
        self.assertIsNone(cases)
        self.assertIn("explicit size requires",info["reason"])
        with TemporaryDirectory() as d:
            s=Session(d,"973-1",task=fixture_task(),share=False)
            initial=s.call("generate_and_test",{"code":SOURCE,"seed":3,"size":1,"count":1,
                           "replay_sizes":[2],"templates":True})
            self.assertEqual(initial["counts"]["valid"],1,initial)
            r=s.replay_generator()
            self.assertEqual(r["counts"]["valid"],1,r)
            self.assertEqual(s.state["tests"],2)
            self.assertFalse(s.solved)


if __name__=="__main__":
    unittest.main()
