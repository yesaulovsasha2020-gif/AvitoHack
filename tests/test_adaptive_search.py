"""Adaptive generator pool and budget policy; real judge/Docker where useful."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from agent import adaptive
from agent.bench import config_for,read_state,save_state,setup
from agent.exhaustive import Family
from agent.parallel import ParallelTask
from agent.quota import Quota
from evaluation.dataset import digest
from test_parallel_search import task,config,reply,runner


def controller(root,t=None,**kw):
    t=t or task()
    cfg=config(t,task_total=80000,task_input=80000,task_output=40000,
               max_rounds=6,**kw)
    ctx=ParallelTask(root,t,cfg,Quota(root/'quota.json'),lambda _:None)
    ctx.deadline=time.monotonic()+80
    return ctx


class AdaptiveTests(unittest.TestCase):
    def test_spent_slot_replaced_and_old_profile_not_resurrected(self):
        with TemporaryDirectory() as d:
            root=Path(d);ctx=controller(root)
            for s in ('a','b','c'):ctx.register(s)
            self.assertFalse(ctx.register('d'))
            self.assertEqual(len(ctx.state['queued']),1)
            key=next(k for k,p in ctx.state['profiles'].items() if p['source']==digest('a'))
            ctx.state['profiles'][key]['stopped']='duplicate_only';ctx.save()
            ctx._promote()
            self.assertEqual(set(ctx.state['sources']),{digest('b'),digest('c'),digest('d')})
            self.assertIn(digest('a'),ctx.state['retired'])
            self.assertFalse(ctx.register('a'))
            self.assertNotIn(key,ctx.state['profiles'])
            self.assertTrue((ctx.folder/'generators'/(digest('a')+'.py')).exists())
            ctx=controller(root)
            self.assertFalse(ctx.register('a'))
            self.assertIn(key,ctx.state['retired'][digest('a')]['profiles'])
            # New explicit mode of the same source is allowed, not the spent one.
            for p in ctx.state['profiles'].values():
                if p['source']==digest('b'):p['stopped']='duplicate_only'
            self.assertTrue(ctx.register('a',schedule=[{'mode':'structured'}]))
            self.assertNotIn(key,ctx.state['profiles'])

    def test_mixed_batch_not_immediately_retired(self):
        p={}
        adaptive.record(p,{'valid':3,'invalid':1},4,.1)
        self.assertIsNone(adaptive.stop_reason(p))
        adaptive.record(p,{'duplicate':4},4,.1)
        self.assertIsNone(adaptive.stop_reason(p))
        adaptive.record(p,{'duplicate':4},4,.1)
        self.assertEqual(adaptive.stop_reason(p),'no_valid_progress')

    def test_task_priority_favors_evidence_and_progress_without_excluding_others(self):
        rows=[{},{"closed":2,"seconds":10},{"closed":0,"pending_evidence":1},{"closed":1,"seconds":20}]
        self.assertEqual(sorted(range(4),key=lambda i:adaptive.task_priority(rows[i],i)),[2,1,3,0])

    def test_source_stagnation_preserves_unvisited_profiles(self):
        progress={"valid_since_hit":48,"seconds_since_hit":4}
        self.assertFalse(adaptive.source_stopped(progress,[{"steps":3},{"steps":0}]))
        self.assertTrue(adaptive.source_stopped(progress,[{"steps":3},{"steps":1}]))
        self.assertFalse(adaptive.source_stopped({"valid_since_hit":10,"seconds_since_hit":4},[{"steps":3}]))

    def test_stagnation_and_hit_reset(self):
        p={}
        for i in range(7):
            adaptive.record(p,{'valid':4},4,.1)
            self.assertIsNone(adaptive.stop_reason(p))
        adaptive.record(p,{'valid':4},4,.1)
        self.assertEqual(adaptive.stop_reason(p),'stagnant_valid_search')
        adaptive.record(p,{'valid':4,'verified':1},4,.1,['979-1'])
        self.assertIsNone(adaptive.stop_reason(p))
        self.assertEqual(p['valid_since_hit'],0)
        self.assertEqual(p['hits'],['979-1'])
        q={}
        adaptive.record(q,{'valid':4},4,25)
        self.assertEqual(adaptive.stop_reason(q),'stagnant_slow_search')

    def test_finite_invalid_family_stops_without_exhausting_huge_domain(self):
        with TemporaryDirectory() as d:
            ctx=controller(Path(d))
            ctx.items=[Family('invalid',100000,lambda rank:str(100+rank)+'\n')]
            with patch('sandbox.checker.run',side_effect=runner):
                while ctx.step():pass
            self.assertEqual(ctx.state['finite_attempted'],4)
            self.assertTrue(ctx.state['finite_complete'])
            self.assertEqual(ctx.state['finite_families']['0']['stopped'],'finite_no_valid_progress')
            self.assertEqual(ctx.quota.summary()['requests'],0)

    def test_finite_global_cap(self):
        with TemporaryDirectory() as d:
            ctx=controller(Path(d))
            ctx.items=[Family(str(i),100,lambda rank,i=i:str(10*i+rank)+'\n') for i in range(10)]
            s=ctx.session('979-1')
            def fake(*a,**kw):return {'status':'checked','checked':1,'counts':{'valid':1}}
            with patch.object(s,'call',side_effect=fake):
                while ctx.step():pass
            self.assertEqual(ctx.state['finite_attempted'],adaptive.FINITE_LIMIT)
            self.assertTrue(ctx.state['finite_complete'])

    def test_seed_advances_by_batch_and_stagnation_is_persistent(self):
        with TemporaryDirectory() as d:
            root=Path(d);ctx=controller(root)
            ctx.state['finite_complete']=True;ctx.register('fixture')
            s=ctx.session('979-1');seeds=[]
            def gen(source,seed,count,**kw):
                seeds.append((seed,count));return [str(seed+i)+'\n' for i in range(count)],{}
            def call(name,args,**kw):
                n=len(args['inputs'])
                return {'status':'checked','checked':n,'counts':{'valid':n}}
            with patch('agent.parallel.generate',side_effect=gen),patch.object(s,'call',side_effect=call):
                while ctx.step():pass
            self.assertEqual(seeds,[(i,4) for i in range(0,32,4)])
            self.assertEqual(next(iter(ctx.state['profiles'].values()))['stopped'],'stagnant_valid_search')
            ctx=controller(root)
            self.assertFalse(ctx.step())
            self.assertEqual(ctx.state['attempted'],32)

    def test_refresh_reuses_quick_role_and_cpu_finds_countertest(self):
        with TemporaryDirectory() as d:
            root=Path(d);ctx=controller(root)
            ctx.state['finite_complete']=True;ctx.save()
            s=ctx.session('979-1','qwen','quick')
            s.state['rounds']=2;s.state['finished']=True;s.save()
            requests=[]
            def chat(msgs,**kw):
                body=json.loads(msgs[1]['content']);requests.append(body)
                self.assertEqual(body['task_progress']['adaptive_directive']['reason'],'no_generator')
                self.assertLessEqual(kw['max_tokens'],1800)
                return reply({'hypothesis':'new family','test_family':'seed-dependent family',
                    'calls':[{'tool':'generate_and_test','args':{
                    'code':"def generate(seed,count): return [str(1+seed%3)+'\\n']",
                    'seed':0,'count':1}}]})
            with patch('sandbox.checker.run',side_effect=runner):
                self.assertTrue(ctx.quick(chat,None,refresh_only=True))
                self.assertEqual(ctx.state['refresh_requests'],1)
                self.assertEqual(ctx.quota.summary()['requests'],1)
                self.assertFalse(ctx.quick(chat,None,refresh_only=True))
                self.assertEqual(len(requests),1)
                self.assertTrue(ctx.step())
            self.assertEqual(ctx.remaining(),[])
            self.assertEqual(ctx.state['hit_solutions'],['979-1'])
            source=next(iter(ctx.state['source_meta'].values()))
            self.assertEqual(source['role'],'quick')
            self.assertEqual(source['family'],'seed-dependent family')
            self.assertIn('auto:background:',ctx.store.verified(ctx.task,ctx.task.solutions[0])[0]['strategy'])

    def test_refresh_cap_and_deadline(self):
        with TemporaryDirectory() as d:
            ctx=controller(Path(d));ctx.state['finite_complete']=True
            s=ctx.session('979-1','qwen','quick')
            s.state['rounds']=2;s.state['finished']=True;s.save()
            calls=[]
            def chat(*a,**kw):
                calls.append(1);return reply({'finish':True,'hypothesis':'no candidate'})
            for _ in range(2):
                ctx.state['last_refresh_at']=0
                self.assertTrue(ctx.quick(chat,None,refresh_only=True))
            ctx.state['last_refresh_at']=0
            self.assertFalse(ctx.quick(chat,None,refresh_only=True))
            self.assertEqual(len(calls),2)
            self.assertEqual(ctx.state['refresh_requests'],2)
            ctx.state['refresh_requests']=0;ctx.deadline=time.monotonic()+5
            self.assertFalse(ctx.quick(chat,None,refresh_only=True))

    def test_refresh_after_all_ordinary_rounds_and_separate_round_credit(self):
        from agent.bench import search_rounds
        with TemporaryDirectory() as d:
            ctx=controller(Path(d));ctx.state['finite_complete']=True
            main=ctx.session('979-1','qwen')
            main.state['rounds']=4;main.state['finished']=True;main.save()
            quick=ctx.session('979-1','qwen','quick')
            quick.state['rounds']=2;quick.state['finished']=True;quick.save()
            self.assertEqual(search_rounds(ctx.root,'979-1'),6)
            self.assertTrue(ctx.quick(lambda *a,**kw:reply({'finish':True}),None,refresh_only=True))
            self.assertEqual(ctx.state['refresh_requests'],1)
            self.assertEqual(quick.state['rounds'],3)
            self.assertEqual(quick.state['adaptive_rounds'],1)
            self.assertEqual(search_rounds(ctx.root,'979-1'),6)

    def test_replay_sizes_belong_to_adaptive_pool_not_second_replay_queue(self):
        with TemporaryDirectory() as d:
            ctx=controller(Path(d));ctx.state['finite_complete']=True
            s=ctx.session('979-1','qwen')
            code=r"def generate(seed,count,size=None): return ['1\n']"
            with patch('sandbox.checker.run',side_effect=runner):
                r=s.call('generate_and_test',{'code':code,'count':1,'size':1,
                       'replay_sizes':[2,3],'profiles':[{'size':4}]},origin='model')
            self.assertEqual(r['status'],'checked')
            self.assertNotIn('generator_replay',s.state)
            self.assertIsNone(s.replay_generator())
            ctx.observe(s)
            self.assertCountEqual([row['params'] for row in ctx.state['profiles'].values()],
                                  [{'size':1},{'size':2},{'size':3},{'size':4}])

    def test_optional_setup_skips_one_and_caps_repeated_failure(self):
        for two in (False,True):
            with TemporaryDirectory() as d:
                t=task(two);root=Path(d)
                cfg=config(t,task_total=80000,task_input=80000,task_output=40000,setup_rounds=4,random_tests=128)
                ctx=ParallelTask(root,t,cfg,Quota(root/'quota.json'),lambda _:None);ctx.deadline=time.monotonic()+80
                state=read_state(root,t.id);state['stage']='setup';save_state(root,t.id,state)
                calls=[]
                def chat(*a,**kw):
                    calls.append(1);return reply({'generator':'Python source'})
                with patch.object(ctx,'safe_step',return_value=False):
                    self.assertEqual(setup(root,t,cfg,state,ctx.quota,chat,ctx.deadline,parallel=ctx,notify=lambda _:None),'ok')
                self.assertEqual(len(calls),int(two))
                self.assertEqual(state['generator_setup_skipped'],'optional_attempt_used' if two else 'one_remaining_target')
                self.assertFalse((ctx.folder/'generator.py').exists())


if __name__=='__main__':unittest.main()
