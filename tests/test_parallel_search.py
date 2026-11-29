"""No real API: concurrency, ownership, profiles, deadlines and ordinary Docker."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent.bench import config_for,execute,session_for,process_task
from agent.generator import generate,profiles
from agent.launch import export_run
from agent.loop import run_loop
from agent.parallel import ParallelTask,export_collected
from agent.quota import Quota
from evaluation.dataset import Task
from evaluation.storage import RunStore

A='x=int(input());print(0 if x==2 else x) # hash1 mod1'
B='x=int(input());print(0 if x==3 else x)'
GEN="def generate(seed,count,size=None,mode='random'): return [str(size or 1)+'\\n']"


def task(two=False):
    return Task('979','Read x in 1..3. Output x.\n**Ввод**\n```\n1\n```\n',
        [{'id':'979-1','language':'python','code':A}]+([{'id':'979-2','language':'python','code':B}] if two else []),
        {'validator':lambda s:s.split() in (['1'],['2'],['3']),
         'oracle':lambda s:s.strip()+'\n','comparison':'tokens','time_limit_s':1,'memory_limit_mb':256},'parallel-fixture-v1')


def config(t,**kw):
    opts=dict(rag=False,coverage=False,diagnostics=False,random_tests=0,bootstrap_tests=0,rag_tests=0,
              parallel_search=True,task_seconds=60,finalize_seconds=2,background_tests=64,setup_rounds=1)
    opts.update(kw)
    return config_for({t.id:t},[t.id],None,False,**opts)


def reply(action):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(action)),finish_reason='stop')],
                           usage=SimpleNamespace(prompt_tokens=20,completion_tokens=10))


def runner(code,language,stdin,**kw):
    x=int(stdin)
    return {'status':'OK','stdout':str(0 if (code==A and x==2) or (code==B and x==3) else x)+'\n','stderr':'','cpu_s':0.001}


class ParallelSearch(unittest.TestCase):
    def test_sequential_scheduler_full_task_then_next_and_reuses_time(self):
        from agent.bench import save_state,read_state
        with TemporaryDirectory() as d:
            root=Path(d)/'run';a=task();b=task();b.id='980'
            b.solutions=[dict(b.solutions[0],id='980-1')]
            tasks={a.id:a,b.id:b}
            cfg=config_for(tasks,list(tasks),None,False,rag=False,parallel_search=True)
            self.assertEqual(cfg['task_schedule'],'sequential')
            calls=[]
            def dispatch(root,t,cfg,quota,request,deadline,notify,**kw):
                self.assertNotIn('round_ceiling',kw)
                self.assertNotIn('auto_prepass',kw)
                calls.append((t.id,kw['slice_deadline']-time.monotonic()))
                state=read_state(root,t.id);state.update(stage='done',finished=True)
                save_state(root,t.id,state)
                kw['parallel'].state['finalized']=True
                return 'complete'
            with patch('agent.bench.process_task',side_effect=dispatch),patch('agent.bench.make_report',return_value={}):
                execute(root,tasks,cfg,Quota(Path(d)/'quota.json'),wall_seconds=120,notify=lambda _:None)
            self.assertEqual([x[0] for x in calls],['979','980'])
            self.assertAlmostEqual(calls[0][1],60,delta=2)
            self.assertAlmostEqual(calls[1][1],120,delta=2)

    def test_sequential_api_error_does_not_dispatch_other_tasks(self):
        with TemporaryDirectory() as d:
            root=Path(d)/'run';a=task();b=task();b.id='980'
            b.solutions=[dict(b.solutions[0],id='980-1')]
            tasks={a.id:a,b.id:b}
            cfg=config_for(tasks,list(tasks),None,False,rag=False,parallel_search=True)
            calls=[]
            def dispatch(root,t,cfg,quota,request,deadline,notify,**kw):
                calls.append(t.id)
                kw['parallel'].state['finalized']=True
                return 'api_error'
            with patch('agent.bench.process_task',side_effect=dispatch),patch('agent.bench.make_report',return_value={}),patch.object(ParallelTask,'tail') as tail:
                execute(root,tasks,cfg,Quota(Path(d)/'quota.json'),wall_seconds=120,notify=lambda _:None)
                tail.assert_not_called()
            self.assertEqual(calls,['979'])

    def test_sequential_slice_deadline_is_task_local(self):
        from agent.bench import read_state
        with TemporaryDirectory() as d:
            root=Path(d)/'run';t=task();cfg=config(t)
            q=Quota(Path(d)/'quota.json')
            ctx=ParallelTask(root,t,cfg,q,lambda _:None)
            slice_end=time.monotonic()+35
            with patch('agent.bench._process_task',return_value='deadline') as work,patch.object(ctx,'tail') as tail,patch.object(ctx,'finalize') as finalize:
                result=process_task(root,t,cfg,q,lambda *a,**k:None,time.monotonic()+120,lambda _:None,parallel=ctx,slice_deadline=slice_end)
            self.assertEqual(result,'complete')
            self.assertLess(work.call_args.args[5],slice_end)
            tail.assert_called_once_with(request=None)
            finalize.assert_called_once_with(slice_end)
            self.assertEqual(read_state(root,t.id)['stop_reason'],'task_deadline')

    def test_two_http_roles_one_writer_and_stale_actions_discarded(self):
        with TemporaryDirectory() as d:
            root=Path(d);t=task(two=True);cfg=config(t);q=Quota(root/'quota.json')
            ctx=ParallelTask(root/'run',t,cfg,q,lambda _:None);ctx.deadline=time.monotonic()+50
            s=session_for(ctx.root,t,'979-1',cfg,'qwen',ctx.deadline,store=ctx.store)
            s.benchmark_context={}
            controller=threading.get_ident();started=threading.Event();hit=threading.Event();calls=[]
            def chat(msgs,**kw):
                calls.append((threading.get_ident(),'Quick-search role' in msgs[0]['content']))
                if len(calls)==2:started.set()
                self.assertTrue(started.wait(5));self.assertTrue(hit.wait(5))
                return reply({'hypothesis':'stale','calls':[{'tool':'try_tests','args':{'inputs':[{'stdin':'999\n'}]}}]})
            def run(code,language,stdin,**kw):
                self.assertEqual(threading.get_ident(),controller)
                if stdin.strip()=='2':hit.set()
                self.assertNotEqual(stdin.strip(),'999')
                return runner(code,language,stdin,**kw)
            append=ctx.store.append
            def record(*args,**kw):
                self.assertEqual(threading.get_ident(),controller)
                return append(*args,**kw)
            with patch('sandbox.checker.run',side_effect=run),patch.object(ctx.store,'append',side_effect=record):
                result=run_loop(s,quota=q,chat=ctx.wrap(chat,s),max_rounds=1,deadline=ctx.deadline,
                    allow_rag=False,allow_coverage=False)
            self.assertEqual(result['status'],'verified')
            self.assertEqual(len(calls),2);self.assertEqual({x[1] for x in calls},{True,False})
            self.assertTrue(all(x[0]!=controller for x in calls))
            self.assertEqual(q.summary()['requests'],2);self.assertEqual(q.summary()['uncertain'],0)
            self.assertTrue((ctx.root/'sessions/qwen/979-2/roles/quick/rounds.jsonl').exists())

    def test_primary_preserves_math_then_ordinary_judge_loop(self):
        with TemporaryDirectory() as d:
            root=Path(d);t=task();cfg=config(t,parallel_llms=1);q=Quota(root/'quota.json')
            ctx=ParallelTask(root/'run',t,cfg,q,lambda _:None);ctx.deadline=time.monotonic()+50
            s=session_for(ctx.root,t,'979-1',cfg,'qwen',ctx.deadline,store=ctx.store);s.benchmark_context={}
            calls=[]
            def chat(msgs,**kw):
                p=json.loads(msgs[1]['content']);calls.append(p)
                if len(calls)==1:
                    self.assertIn('find_hash_collision',p['tools'])
                    return reply({'hypothesis':'collision','calls':[{'tool':'find_hash_collision','args':{'base':31,'mod':101,'length':4,'budget':1000}}]})
                self.assertIn('pending_evidence',p)
                return reply({'hypothesis':'boundary','calls':[{'tool':'try_tests','args':{'inputs':[{'stdin':'2\n'}]}}]})
            with patch.object(ctx,'safe_step',return_value=False),patch('sandbox.checker.run',side_effect=runner):
                r=run_loop(s,quota=q,chat=ctx.wrap(chat,s),max_rounds=2,deadline=ctx.deadline,allow_rag=False,allow_coverage=False)
            self.assertEqual(r['status'],'verified');self.assertEqual(len(calls),2)

    def test_quick_api_error_stops_more_paid_rounds(self):
        with TemporaryDirectory() as d:
            root=Path(d);t=task();cfg=config(t);q=Quota(root/'quota.json')
            ctx=ParallelTask(root/'run',t,cfg,q,lambda _:None);ctx.deadline=time.monotonic()+50
            s=ctx.session('979-1','qwen');s.benchmark_context={}
            failed=threading.Event();calls=[]
            def chat(msgs,**kw):
                quick='Quick-search role' in msgs[0]['content'];calls.append(quick)
                if quick:
                    failed.set();raise ConnectionError('synthetic quick failure')
                self.assertTrue(failed.wait(5))
                return reply({'hypothesis':'read','calls':[{'tool':'history','args':{}}]})
            with patch.object(ctx,'safe_step',return_value=False):
                result=run_loop(s,quota=q,chat=ctx.wrap(chat,s),max_rounds=3,deadline=ctx.deadline,
                                allow_rag=False,allow_coverage=False)
            self.assertEqual(result['status'],'api_error')
            self.assertEqual(sorted(calls),[False,True]);self.assertEqual(q.summary()['uncertain'],1)

    def test_api_failure_keeps_reservation_even_when_background_closes_target(self):
        with TemporaryDirectory() as d:
            root=Path(d);t=task();cfg=config(t,parallel_llms=1);q=Quota(root/'quota.json')
            ctx=ParallelTask(root/'run',t,cfg,q,lambda _:None);ctx.deadline=time.monotonic()+40
            s=session_for(ctx.root,t,'979-1',cfg,'qwen',ctx.deadline,store=ctx.store);s.benchmark_context={}
            hit=threading.Event()
            def run(*a,**kw):
                if a[2].strip()=='2':hit.set()
                return runner(*a,**kw)
            def chat(*a,**kw):
                self.assertTrue(hit.wait(5));raise ConnectionError('synthetic')
            with patch('sandbox.checker.run',side_effect=run):
                result=run_loop(s,quota=q,chat=ctx.wrap(chat,s),max_rounds=1,deadline=ctx.deadline,allow_rag=False,allow_coverage=False)
            self.assertTrue(s.solved);self.assertEqual(result['status'],'api_error')
            self.assertEqual(q.summary()['uncertain'],1)

    def test_mode_profiles_are_bounded_and_source_is_immutable(self):
        self.assertEqual(profiles([{'mode':'stress','size':3},{'mode':'stress','size':3}]),[{'mode':'stress','size':3}])
        for value in ([{'size':-1}],[{'mode':'unknown'}],[{'code':'x'}],[{}]*9):
            with self.assertRaises(ValueError):profiles(value)
        with TemporaryDirectory() as d:
            root=Path(d);t=task();ctx=ParallelTask(root,t,config(t),Quota(root/'quota.json'),lambda _:None)
            for x in range(4):ctx.register(str(x),schedule=[{'mode':'random','size':1}])
            self.assertEqual(len(ctx.state['sources']),3)
            first=ctx.state['sources'][0]
            self.assertEqual((ctx.folder/'generators'/(first+'.py')).read_text(),'0')
            self.assertEqual(len(ParallelTask(root,t,config(t),ctx.quota,lambda _:None).state['sources']),3)
            for size in range(2,20):ctx.register('0',schedule=[{'size':size}])
            self.assertEqual(sum(p['source']==first for p in ctx.state['profiles'].values()),8)

    def test_pending_batch_and_finite_cursor_survive_restart(self):
        with TemporaryDirectory() as d:
            root=Path(d);t=task();cfg=config(t);q=Quota(root/'quota.json')
            ctx=ParallelTask(root,t,cfg,q,lambda _:None);ctx.deadline=time.monotonic()+20
            s=ctx.session('979-1')
            with patch.object(s,'call',return_value={'status':'checked','checked':0,'counts':{}}):
                self.assertFalse(ctx.step())
            self.assertEqual(ctx.state['finite_cursor'],0)
            pending=ctx.state['pending']['inputs'][:]
            ctx=ParallelTask(root,t,cfg,q,lambda _:None);ctx.deadline=time.monotonic()+20
            with patch('sandbox.checker.run',side_effect=runner):self.assertTrue(ctx.step())
            self.assertNotIn('pending',ctx.state);self.assertGreater(ctx.state['finite_cursor'],0)
            self.assertIn(pending[0],{r['input_hash'] for r in ctx.store.records})
            # A generated batch may hit the deadline after only its prefix.
            ctx.register('fixture');s=ctx.session('979-1')
            ctx.state.pop('pending',None)
            ctx.state['turn']=0
            with patch('agent.parallel.generate',return_value=(['1\n','2\n'],{})),patch.object(s,'call',return_value={'status':'checked','checked':1,'counts':{'valid':1}}):
                self.assertTrue(ctx.step())
            self.assertEqual(len(ctx.state['pending']['inputs']),1)
            ctx=ParallelTask(root,t,cfg,q,lambda _:None);ctx.deadline=time.monotonic()+20
            with patch('sandbox.checker.run',side_effect=runner),patch('agent.parallel.generate') as gen:
                self.assertTrue(ctx.step());gen.assert_not_called()
            self.assertEqual(ctx.remaining(),[])

    def test_collected_export_obeys_latest_record_and_corpus_integrity(self):
        with TemporaryDirectory() as d:
            root=Path(d);t=task();ctx=ParallelTask(root,t,config(t),Quota(root/'quota.json'),lambda _:None)
            ctx.deadline=time.monotonic()+30
            with patch('sandbox.checker.run',side_effect=runner):
                s=ctx.session('979-1');s.call('try_tests',{'inputs':[{'stdin':'2\n'}]})
                ctx.finalize(time.monotonic()+30)
            self.assertEqual(export_collected(root,{t.id:t},ctx.store,root/'out.zip')['count'],1)
            row=ctx.store.verified(t,t.solutions[0])[0]
            ctx.store.append(t,t.solutions[0],'2\n',{'status':'passed'},strategy='recheck')
            self.assertEqual(ctx.store.verified(t,t.solutions[0]),[])
            self.assertEqual(RunStore(root).verified(t,t.solutions[0]),[])
            self.assertEqual(export_collected(root,{t.id:t},ctx.store,root/'out.zip')['count'],0)
            ctx.store.append(t,t.solutions[0],'2\n',{'status':'verified','verdict':'WA'},strategy='export_recheck')
            ctx.store.input_path(t.id,row['input_hash']).write_text('corrupted')
            result=export_collected(root,{t.id:t},ctx.store,root/'out.zip')
            self.assertEqual(result['count'],0);self.assertEqual(result['failed_rechecks'],['979-1'])
            self.assertEqual(RunStore(root).verified(t,t.solutions[0]),[])

    def test_invalid_profile_does_not_stop_other_sources(self):
        with TemporaryDirectory() as d:
            root=Path(d);t=task();ctx=ParallelTask(root,t,config(t),Quota(root/'quota.json'),lambda _:None)
            ctx.deadline=time.monotonic()+30;ctx.register('bad');ctx.register('good')
            def gen(source,seed,count,**kw):
                return (['0\n'] if source=='bad' else ['1\n']),{'status':'generated'}
            with patch('agent.parallel.generate',side_effect=gen),patch('sandbox.checker.run',side_effect=runner):
                for _ in range(5):ctx.step()
            bad=next(p for p in ctx.state['profiles'].values() if (ctx.folder/'generators'/(p['source']+'.py')).read_text()=='bad')
            self.assertEqual(bad['stopped'],'invalid_or_error')
            self.assertGreater(ctx.state['counts'].get('valid',0),0)

    def test_deadline_before_work_and_export_does_not_invent_hits(self):
        with TemporaryDirectory() as d:
            root=Path(d);t=task();ctx=ParallelTask(root,t,config(t),Quota(root/'quota.json'),lambda _:None)
            ctx.deadline=time.monotonic()-1
            with patch('agent.parallel.generate') as gen,patch('sandbox.checker.run') as run:
                self.assertFalse(ctx.step());gen.assert_not_called();run.assert_not_called()
            ctx.store.append(t,t.solutions[0],'2\n',{'status':'verified','verdict':'WA'},strategy='fixture')
            ctx.finalize(time.monotonic()-1)
            report=json.loads((ctx.folder/'verified.report.json').read_text())
            self.assertEqual(report['count'],0);self.assertEqual(report['budget_skipped'],['979-1'])
            self.assertEqual(len(ctx.store.verified(t,t.solutions[0])),1)

    def test_late_response_is_accounted_without_running_new_tools(self):
        with TemporaryDirectory() as d:
            root=Path(d);t=task();cfg=config(t);q=Quota(root/'quota.json')
            s=session_for(root/'run',t,'979-1',cfg,'qwen',time.monotonic()+1)
            def chat(*a,**kw):
                time.sleep(.04)
                return reply({'calls':[{'tool':'try_tests','args':{'inputs':[{'stdin':'2\n'}]}}]})
            with patch('sandbox.checker.run') as run:
                result=run_loop(s,quota=q,chat=chat,max_rounds=1,deadline=time.monotonic()+.02,
                                allow_rag=False,allow_coverage=False)
                run.assert_not_called()
            self.assertEqual(result['status'],'deadline');self.assertEqual(s.state['rounds'],1)
            self.assertEqual(q.summary()['uncertain'],0)

    def test_elapsed_task_budget_prevents_api_and_other_tasks_continue(self):
        with TemporaryDirectory() as d:
            root=Path(d);t=task();cfg=config(t);q=Quota(root/'quota.json')
            ctx=ParallelTask(root/'run',t,cfg,q,lambda _:None)
            ctx.state['elapsed_s']=cfg['task_seconds'];ctx.save()
            with patch('sandbox.checker.run') as run:
                result=process_task(ctx.root,t,cfg,q,lambda *a,**k:self.fail('API after task deadline'),
                                    time.monotonic()+60,lambda _:None,parallel=ctx)
                run.assert_not_called()
            self.assertEqual(result,'complete');self.assertEqual(q.summary()['requests'],0)

    def test_execute_report_roles_and_collected_export(self):
        with TemporaryDirectory() as d:
            root=Path(d)/'run';t=task();cfg=config(t,first_rounds=1,max_rounds=1);q=Quota(Path(d)/'quota.json')
            hit=threading.Event()
            def run(*a,**kw):
                if a[2].strip()=='2':hit.set()
                return runner(*a,**kw)
            def chat(msgs,**kw):
                p=json.loads(msgs[1]['content'])
                self.assertNotIn('_deadline',kw)
                if 'requested' in p:return reply({'generator':"def generate(seed,count): return ['1\\n']"})
                self.assertTrue(hit.wait(5));return reply({'finish':True})
            with patch('sandbox.checker.run',side_effect=run),patch('agent.bench.generate',return_value=(['1\n'],{'produced':1,'unique':1})),patch('agent.parallel.generate',return_value=(['1\n'],{})):
                report=execute(root,{t.id:t},cfg,q,wall_seconds=60,chat=chat,notify=lambda _:None)
            self.assertEqual(report['score']['verified'],1)
            self.assertIn('parallel',report['tasks'][t.id])
            with patch('sandbox.checker.run') as run:
                result=export_run(root,{t.id:t},'local');run.assert_not_called()
            self.assertEqual(result['count'],1);self.assertEqual(result['mode'],'collected_current_export_rechecks')
            self.assertIn('background', (root/'timeline.md').read_text())

    def test_cpu_search_also_runs_during_setup(self):
        with TemporaryDirectory() as d:
            root=Path(d)/'run';t=task();cfg=config(t,random_tests=1);q=Quota(Path(d)/'quota.json')
            hit=threading.Event()
            def run(*a,**kw):
                if a[2].strip()=='2':hit.set()
                return runner(*a,**kw)
            def chat(msgs,**kw):
                self.assertIn('requested',json.loads(msgs[1]['content']))
                self.assertTrue(hit.wait(5))
                return reply({'generator':'not valid python; stale and must not execute'})
            with patch('sandbox.checker.run',side_effect=run),patch('agent.bench.generate') as gen:
                report=execute(root,{t.id:t},cfg,q,wall_seconds=60,chat=chat,notify=lambda _:None)
                gen.assert_not_called()
            self.assertEqual(report['score']['verified'],1);self.assertEqual(q.summary()['requests'],1)

    def test_interrupt_does_not_start_background_tail(self):
        with TemporaryDirectory() as d:
            root=Path(d)/'run';t=task();cfg=config(t,random_tests=1);q=Quota(Path(d)/'quota.json')
            with patch('sandbox.checker.run',side_effect=runner),patch.object(ParallelTask,'safe_step',return_value=False),patch.object(ParallelTask,'tail') as tail:
                def chat(*a,**kw):raise KeyboardInterrupt()
                report=execute(root,{t.id:t},cfg,q,wall_seconds=60,chat=chat,notify=lambda _:None)
                tail.assert_not_called()
            self.assertEqual(report['stop_reason'],'interrupted');self.assertEqual(q.summary()['uncertain'],1)

    @unittest.skipUnless(os.environ.get('AVITOHACK_TEST_PARALLEL_DOCKER')=='1','opt-in Docker')
    def test_external_provisional_validator_is_not_promoted(self):
        from evaluation.external import load_manifest
        from test_external_agent import fixture,VALIDATOR,ORACLE,SRC
        with TemporaryDirectory() as d:
            root=Path(d);f=fixture(root/'manifest.json');data=json.loads(f.read_text())
            data['problems'][0]['oracle']=SRC(ORACLE);f.write_text(json.dumps(data))
            tasks=load_manifest(f,trust_judge=True)
            cfg=config_for(tasks,['71'],str(f),True,parallel_search=True,task_seconds=60,finalize_seconds=2,
                rag=False,coverage=False,diagnostics=False,random_tests=2,bootstrap_tests=0,rag_tests=0,
                first_rounds=1,max_rounds=1)
            q=Quota(root/'quota.json')
            controller=ParallelTask(root/'reserve',tasks['71'],cfg,q,lambda _:None)
            limit=tasks['71'].judge['time_limit_s']
            self.assertGreater(360-controller.search_deadline(0,360),26+max(8,limit)+2*limit)
            def chat(msgs,**kw):
                self.assertNotIn(ORACLE,json.dumps(msgs))
                return reply({'validator':VALIDATOR,'generator':"def generate(seed,count):return ['1 9\\n','3 2\\n'][:count]"})
            report=execute(root/'run',tasks,cfg,q,wall_seconds=60,chat=chat,notify=lambda _:None)
            self.assertEqual(report['score']['verified'],0);self.assertEqual(report['score']['candidate'],1)
            self.assertEqual(export_run(root/'run',tasks,'external')['count'],0)

    @unittest.skipUnless(os.environ.get('AVITOHACK_TEST_PARALLEL_DOCKER')=='1','opt-in Docker')
    def test_real_docker_profile_and_legacy_mode_rejection(self):
        cases,info=generate(GEN,1,1,size=2,mode='boundary')
        self.assertEqual(cases,['2\n'],info)
        cases,info=generate("def generate(seed,count): return ['1\\n']",1,1,mode='stress')
        self.assertIsNone(cases);self.assertIn('explicit mode requires',info['reason'])
        with TemporaryDirectory() as d:
            root=Path(d);t=task(two=True);cfg=config(t);ctx=ParallelTask(root,t,cfg,Quota(root/'quota.json'),lambda _:None)
            ctx.deadline=time.monotonic()+45
            ctx.register(GEN,schedule=[{'mode':'boundary','size':2},{'mode':'stress','size':3}])
            while ctx.remaining() and ctx.step():pass
            self.assertEqual(ctx.remaining(),[])
            ctx.finalize(time.monotonic()+35)
            self.assertEqual(export_collected(root,{t.id:t},ctx.store,root/'out.zip')['count'],2)


if __name__=='__main__':unittest.main()
