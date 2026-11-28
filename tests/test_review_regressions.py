"""Controller/feedback regressions; mock provider, no real API or quota file."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from agent.bench import auto_call,auto_session,task_context,read_state,ScopedQuota,scope_for
from agent.feedback import compact_args,size
from agent.launch import export_run
from agent.loop import messages
from agent.parallel import ParallelTask
from agent.quota import Quota
from agent.search_state import observation,record_round
from agent.session import Session
from test_math_extensions_session import task as math_task
from test_parallel_search import task,config,reply,runner


class ReviewRegressions(unittest.TestCase):
    def context(self,d,**opts):
        root=Path(d);t=task(two=True);cfg=config(t,**opts)
        ctx=ParallelTask(root/'run',t,cfg,Quota(root/'quota.json'),lambda _:None)
        ctx.deadline=time.monotonic()+50
        return ctx

    def test_automatic_replay_reuses_controller_store_and_counters(self):
        with TemporaryDirectory() as d:
            ctx=self.context(d);s=ctx.session('979-1')
            with patch('sandbox.checker.run',side_effect=runner):
                s.call('try_tests',{'inputs':[{'stdin':'1\n'}]})
                self.assertIs(auto_session(ctx.root,ctx.task,ctx.cfg,ctx.deadline,parallel=ctx),s)
                s.benchmark_stage='background:previous'
                auto_call(ctx.root,ctx.task,ctx.cfg,ctx.deadline,'try_tests',
                          {'inputs':[{'stdin':'2\n'}]},lambda _:None,parallel=ctx)
            self.assertEqual(s.state['calls'],2);self.assertEqual(s.state['tests'],2)
            self.assertEqual(ctx.store.records[-1]['strategy'],'auto:samples:try_tests')
            self.assertEqual(ctx.remaining(),['979-2'])
            ctx.session('979-1').save()
            state=json.loads(s.state_path.read_text())
            self.assertEqual(state['calls'],2);self.assertEqual(state['tests'],2)

    def test_quick_prefers_other_solution_and_reports_primary(self):
        with TemporaryDirectory() as d:
            ctx=self.context(d);primary=ctx.session('979-1','qwen');seen=[]
            def chat(req,**kw):
                p=json.loads(req[1]['content']);seen.append(p)
                return reply({'finish':True})
            with patch.object(ctx,'safe_step',return_value=False):ctx.quick(chat,primary)
            self.assertEqual(seen[0]['problem']['id'],'979-2')
            self.assertEqual(seen[0]['task_progress']['parallel']['primary_solution_id'],'979-1')

    def test_context_refreshes_after_sibling_closes_during_http(self):
        with TemporaryDirectory() as d:
            ctx=self.context(d);s=ctx.session('979-1','qwen')
            s.benchmark_context=task_context(ctx.root,ctx.task,ctx.cfg,read_state(ctx.root,ctx.task.id),s.id,ctx.store)
            finished=threading.Event()
            def chat(*a,**kw):
                self.assertTrue(finished.wait(5));return reply({'finish':True})
            def quick(*a):
                ctx.session('979-2').call('try_tests',{'inputs':[{'stdin':'3\n'}]})
                finished.set()
            with patch.object(ctx,'quick',side_effect=quick),patch('sandbox.checker.run',side_effect=runner):
                ctx.wrap(chat,s)(messages(s))
            self.assertEqual(s.benchmark_context['verified_solutions'],['979-2'])
            self.assertEqual(s.benchmark_context['remaining_count'],1)

    def test_background_error_reason_survives_next_model_prompt(self):
        with TemporaryDirectory() as d:
            ctx=self.context(d,parallel_llms=1);ctx.register('bad source',schedule=[{'mode':'stress','size':3}])
            with patch('agent.parallel.generate',return_value=(None,{
                    'status':'generator_error','reason':'explicit mode requires mode parameter',
                    'line':7,'error_type':'TypeError'})):
                self.assertTrue(ctx.step())
            s=ctx.session('979-1','qwen');s.benchmark_context={'parallel':ctx.summary()}
            payload=json.loads(messages(s)[1]['content'])
            issue=payload['task_progress']['parallel']['last_issue']
            self.assertEqual(issue['reason'],'explicit mode requires mode parameter')
            self.assertEqual(issue['error_type'],'TypeError');self.assertEqual(issue['line'],'7')
            self.assertEqual(ctx.store.records,[])

    def test_expired_batch_keeps_pending_and_does_not_blame_profile(self):
        with TemporaryDirectory() as d:
            ctx=self.context(d);ctx.register('fixture')
            s=ctx.session('979-1')
            with patch('agent.parallel.generate',return_value=(['1\n'],{})),patch.object(s,'call',return_value={
                    'status':'budget_exceeded','reason':'deadline'}):
                self.assertFalse(ctx.step())
            self.assertEqual(len(ctx.state['pending']['inputs']),1)
            p=next(iter(ctx.state['profiles'].values()))
            self.assertIsNone(p['stopped']);self.assertEqual(p['smoke'],0)
            other=ParallelTask(ctx.root,ctx.task,ctx.cfg,ctx.quota,lambda _:None)
            other.deadline=time.monotonic()+30
            with patch('agent.parallel.generate') as gen,patch('sandbox.checker.run',side_effect=runner):
                self.assertTrue(other.step());gen.assert_not_called()

    def test_deadline_blocks_single_execution_without_spending_test(self):
        with TemporaryDirectory() as d:
            s=Session(d,'979-1',task=task());s.hard_deadline=time.monotonic()-1
            with patch('sandbox.run') as run:
                result=s.call('run_solution',{'stdin':'1\n'});run.assert_not_called()
            self.assertEqual(result['status'],'budget_exceeded')
            self.assertEqual(s.state['calls'],0);self.assertEqual(s.state['tests'],0)

    def test_crt_arguments_are_exact_or_explicitly_omitted(self):
        rows=[[2,3],[3,5]]
        self.assertEqual(compact_args('math_operation',{'op':'crt','congruences':rows})['congruences'],rows)
        result=compact_args('math_operation',{'op':'crt','congruences':[[2**4095,2**4095-1]]})
        self.assertNotIn('congruences',result);self.assertTrue(result['congruences_omitted'])
        self.assertLessEqual(size(result),600)
        for bad in ([[{'x':1},3]],[[True,3]],[['2',3]]):
            self.assertNotIn('congruences',compact_args('math_operation',{'op':'crt','congruences':bad}))

    def test_exact_negative_math_result_is_preparation_not_failed_test(self):
        cases=[{'op':'inverse','a':2,'modulus':4},
               {'op':'solve_congruence','a':2,'b':1,'modulus':4},
               {'op':'diophantine','a':0,'b':0,'c':0},
               {'op':'crt','congruences':[[0,2],[1,2]]}]
        for args in cases:
            with self.subTest(args=args),TemporaryDirectory() as d:
                s=Session(d,'2-1',task=math_task(),mode='qwen');s.benchmark_context={}
                r=s.call('math_operation',args);o=observation('math_operation',r)
                self.assertFalse(o['tested']);self.assertIn('evidence_id',o)
                record_round(s.state,[o]);s.save()
                s.call('history',{'limit':1})
                p=json.loads(messages(s)[1]['content'])
                self.assertEqual(p['pending_evidence']['tool'],'math_operation')
                self.assertEqual(s.state['stalled_rounds'],0)
                self.assertEqual(s.store.records,[]);self.assertFalse(s.solved)

    def test_collected_export_lists_only_planned_tasks(self):
        with TemporaryDirectory() as d:
            root=Path(d);t=task();other=replace(t,id='980',solutions=[dict(t.solutions[0],id='980-1')])
            (root/'benchmark-plan.json').write_text(json.dumps({'parallel_search':True,'targets':['979']}))
            result=export_run(root,{'979':t,'980':other},'local')
            self.assertEqual(result['unfinalized_tasks'],['979']);self.assertEqual(result['count'],0)

    def test_quick_budget_labels_do_not_overwrite_each_other(self):
        with TemporaryDirectory() as d:
            q=Quota(Path(d)/'quota.json');scope=scope_for(d,'979')
            scoped=ScopedQuota(q,{scope:{'total':35000},
                scope+':solution:979-2:quick':{'output':6000},
                scope+':quick':{'output':6666}})
            left=scoped.remaining()
            self.assertEqual(len(left),3)
            self.assertEqual(left['979:solution:979-2:quick']['output'],6000)
            self.assertEqual(left['979:quick']['output'],6666)


if __name__=='__main__':unittest.main()
