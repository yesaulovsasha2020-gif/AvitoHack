"""Regression cases for observed generator/feedback mistakes, without live API."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from agent import stress_templates as stress
from agent.feedback import compact_result
from agent.loop import messages
from agent.search_state import observation,plan_feedback
from agent.session import Session
from agent.stress_catalog import graph_hint,help_for
from evaluation.dataset import Task,digest


def fixture():
    def valid(text):
        try:
            lines=text.splitlines()
            return 1<=int(lines[0])<=3 and len(lines)==int(lines[0])+1 and all(x.isdigit() for x in lines[1:])
        except (ValueError,IndexError):
            return False
    return Task('978','Read N, then N integer lines. Output their sum.',
        [{'id':'978-1','language':'python','code':"n=int(input());a=[int(input()) for _ in range(n)];print(sum(a) if n<3 else 0)"}],
        {'validator':valid,'oracle':lambda s:str(sum(map(int,s.splitlines()[1:])))+'\n',
         'comparison':'tokens','time_limit_s':1,'memory_limit_mb':256},'counted-lines-fixture-v1')


class SearchDiscipline(unittest.TestCase):
    def test_counted_lines_is_one_input_not_records(self):
        self.assertEqual(stress.counted_lines(['12','34']),'2\n12\n34\n')
        self.assertEqual(stress.counted_lines([]),'0\n')
        self.assertEqual(stress.counted_lines(['one two']),'1\none two\n')
        for rows in (['1\n2'],['x\ry'],[1],'123',['x'*4000000]):
            with self.subTest(rows_type=type(rows).__name__),self.assertRaises(ValueError):
                stress.counted_lines(rows)

    def test_large_decimals_never_convert_big_ints(self):
        for kind in ('random','nines','power_of_ten','alternating'):
            for n in (1,2,5000):
                s=stress.decimal_string(n,kind,7)
                self.assertEqual(len(s),n)
                self.assertTrue(s.isascii() and s.isdigit() and s[0]!='0')
                self.assertEqual(s,stress.decimal_string(n,kind,7))
        self.assertEqual(stress.decimal_string(4,'power_of_ten'),'1000')
        self.assertNotEqual(stress.decimal_string(64,seed=1),stress.decimal_string(64,seed=2))
        for args in ((0,), (1000001,), (True,), (10,'bad'), (10,'random',-1)):
            with self.assertRaises(ValueError):stress.decimal_string(*args)

    def test_unique_prefix_families_and_legal_character_budget(self):
        for n,length,common in ((1,1,1),(10,20,18),(1000,2000,1997)):
            names=stress.prefix_strings(n,length,common,seed=7)
            self.assertEqual(len(names),n)
            self.assertEqual(len(set(names)),n)
            self.assertTrue(all(len(x)==length and x.islower() and x.isalpha() for x in names))
            self.assertEqual(len({x[:common] for x in names}),1)
            self.assertEqual(names,stress.prefix_strings(n,length,common,seed=7))
        for args in ((2,1,1),(0,4),(4000,2000),(3,2,0,'aa'),(3,2,0,'a b')):
            with self.assertRaises(ValueError):stress.prefix_strings(*args)

    def test_format_repair_does_not_refute_or_weaken_family(self):
        plan={'fault_line':'fixed buffer','failure_type':'runtime','trigger':'n > capacity','test_family':'legal large n'}
        state={'last_hypothesis':'buffer capacity','last_test_plan':plan}
        invalid=observation('generate_and_test',{'status':'checked','counts':{'invalid':8,'valid':0}})
        for _ in range(3):
            note=plan_feedback(state,[invalid])
            self.assertIn('preserving the intended legal trigger',note)
            self.assertNotIn('Repeated hypothesis',note)
            self.assertNotIn('recent_test_plans',state)
        good=observation('try_tests',{'status':'checked','counts':{'passed':1,'valid':1}})
        self.assertNotIn('Repeated hypothesis',plan_feedback(state,[good]))
        self.assertIn('Repeated hypothesis',plan_feedback(state,[good]))
        self.assertEqual(state['last_test_plan'],plan)

    def test_failed_assertion_is_repair_not_tested_family(self):
        state={'last_test_plan':{'trigger':'n > 10'}}
        error=observation('generate_and_test',{'status':'generator_error','error_type':'AssertionError'})
        self.assertIn('tests were not run',plan_feedback(state,[error]))
        self.assertNotIn('recent_test_plans',state)

    def test_shortest_paths_hint_precedes_optional_parallel_edges(self):
        hint=graph_hint('Connected graph, shortest paths; multiple edges are allowed.')
        self.assertIn('layered_graph',hint['signature'])
        self.assertIn('parallel_edges',graph_hint('Connected multigraph with multiple edges')['signature'])
        self.assertIn('counted_lines',json.dumps(help_for('numbers')))
        self.assertIn('prefix_strings',json.dumps(help_for('strings')))

    def test_slowest_checked_case_survives_compaction(self):
        with TemporaryDirectory() as d:
            s=Session(d,'978-1',task=fixture(),mode='qwen')
            s.benchmark_context={}
            texts=['1\n1\n','1\n2\n','1\n3\n']
            results=[{'status':'passed','input_id':digest(t),'cpu_s':cpu,
                      'verified_solutions':{},'validation_status':'valid'} for t,cpu in zip(texts,(0.001,0.002,0.4))]
            with patch.object(s,'_check',side_effect=results):
                result=s.call('try_tests',{'inputs':[{'stdin':t} for t in texts]})
            timing=result['timing']
            self.assertEqual(timing['input_id'],digest(texts[-1]))
            self.assertEqual(timing['max_cpu_s'],0.4)
            self.assertTrue(timing['advisory'])
            self.assertEqual(compact_result('try_tests',result)['timing'],timing)
            self.assertEqual(json.loads(messages(s)[1]['content'])['recent_attempts'][-1]['result']['timing'],timing)
            self.assertFalse(s.solved)

    @unittest.skipUnless(os.environ.get('AVITOHACK_TEST_STRESS_DOCKER')=='1','opt-in Docker')
    def test_import_stress_and_large_decimal_inside_docker(self):
        from agent.generator import generate
        source="import stress\ndef generate(seed,count): return [stress.counted_lines([stress.decimal_string(5000,'nines')])]"
        cases,info=generate(source,1,1)
        self.assertIsNotNone(cases,info)
        self.assertEqual(cases,['1\n'+'9'*5000+'\n'])
        cases,info=generate(source,1,1,templates=False)
        self.assertIsNone(cases)
        self.assertEqual(info.get('error_type'),'ModuleNotFoundError')

    @unittest.skipUnless(os.environ.get('AVITOHACK_TEST_STRESS_DOCKER')=='1','opt-in Docker')
    def test_default_helpers_flow_through_ordinary_judge(self):
        source="def generate(seed,count): return [stress.counted_lines(['4','5','6'])]"
        with TemporaryDirectory() as d:
            s=Session(Path(d)/'enabled','978-1',task=fixture(),mode='qwen')
            r=s.call('generate_and_test',{'code':source,'count':1})
            self.assertEqual(r['status'],'verified',r)
            self.assertEqual(r['verdict'] if 'verdict' in r else r['samples'][0]['verdict'],'WA')
            self.assertTrue(s._saved_generator()[0]['templates'])
            s=Session(Path(d)/'disabled','978-1',task=fixture(),mode='qwen')
            r=s.call('generate_and_test',{'code':source,'count':1,'templates':False})
            self.assertEqual(r.get('error_type'),'NameError',r)
            self.assertEqual(s.store.records,[])
