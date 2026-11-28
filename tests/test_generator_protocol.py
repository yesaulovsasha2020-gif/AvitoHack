"""Regression shapes from model replies, with synthetic inputs and real Docker."""
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace

from agent.generator import generate, inspect_source
from agent.setup_protocol import parse_setup
from agent.bench import config_for, execute
from agent.quota import Quota
from agent.launch import export_run
from evaluation.external import load_manifest


def reply(value):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(value)))],
                           usage=SimpleNamespace(prompt_tokens=40,completion_tokens=20))


class GeneratorProtocolTests(unittest.TestCase):
    def test_ready_reply_shapes_never_become_source(self):
        for wire in (["2\n"],{"inputs":[{"stdin":"2\n"}]},
                     {"tests":["2\n"]},{"input":"2\n"},{"generator":["2\n"]},
                     {"generator":json.dumps(["2\n"])}):
            self.assertEqual(parse_setup(json.dumps(wire),generator_only=True),{"inputs":["2\n"]})
        for wire in ({"inputs":[]},{"inputs":[3]},
                     {"generator":["2\n"],"inputs":["3\n"]},
                     {"inputs":["a"*4_000_001]}):
            with self.assertRaises(ValueError):
                parse_setup(json.dumps(wire),generator_only=True)

    def test_deep_json_is_a_protocol_error(self):
        from agent.protocol import parse_action
        for parser in (parse_setup,parse_action):
            with self.assertRaisesRegex(ValueError,"nesting"):
                parser('{"inputs":'+"["*2000+"0"+"]"*2000+'}')

    def test_host_rechecks_generator_boundaries(self):
        from unittest.mock import patch
        for case in ("a"*4_000_001,"\ud800"):
            with patch("agent.generator._request",return_value={"cases":[case],"info":{}}):
                self.assertIsNone(generate("unused",0,1)[0])

    def test_function_contract_is_seeded_and_reproducible(self):
        code="def generate(seed,count):\n return [str(seed+i)+'\\n' for i in range(count)]"
        cases,info=generate(code,7,3)
        self.assertEqual(cases,["7\n","8\n","9\n"])
        self.assertEqual(generate(code,7,3)[0],cases)
        self.assertNotEqual(generate(code,8,3)[0],cases)
        self.assertEqual(info["mode"],"function_return")
        self.assertTrue(info["seed_parameters"])

    def test_legacy_stdout_and_function_aliases(self):
        snippets=["import json;print(json.dumps([str(seed),'x']))",
                  "def generate_input(seed,count):\n return [str(seed),'x']",
                  "def generate_cases(seed,count):\n return [str(seed),'x']",
                  "def generate():\n return [str(seed),'x']"]
        for code in snippets:
            cases,info=generate(code,5,1)
            self.assertEqual(cases,["5"],info)
            self.assertEqual(info["produced"],2)
            self.assertTrue(info["truncated"])

    def test_one_complete_source_transport_layer_only(self):
        code="def generate(seed,count):\n return [str(seed)+'\\n']"
        encoded=json.dumps(code)[1:-1]
        cases,info=generate(encoded,7,2)
        self.assertEqual(cases,["7\n"],info)
        self.assertEqual(info["normalized_source"],code)
        self.assertIsNone(inspect_source(code)["normalization"])
        broken="def generate(seed,count):\n return ['unfinished"
        cases,info=generate(broken,0,2)
        self.assertIsNone(cases)
        self.assertEqual(info["error_type"],"SyntaxError")

    def test_deduplication_bounds_and_concrete_errors(self):
        cases,info=generate("def generate(seed,count): return ['a','a','b','c']",0,2)
        self.assertEqual(cases,["a","b"])
        self.assertEqual((info["produced"],info["unique"],info["returned"]),(4,3,2))
        for code in ("def generate(seed,count): return ['a']*65",
                     "def generate(seed,count): return [123]",
                     "def generate(seed,count): return ['a'*4_000_001]",
                     "def generate(seed,count): raise ValueError('specific repair hint')"):
            cases,info=generate(code,0,2)
            self.assertIsNone(cases)
            self.assertEqual(info["status"],"generator_error")
            self.assertIn("reason",info)
        self.assertIn("specific repair hint",info["reason"])
        self.assertEqual(info["line"],1)

    def test_stress_library_available_only_when_requested(self):
        code="def generate(seed,count): return [str(x) for x in stress.numbers(1,8)][:count]"
        self.assertIsNotNone(generate(code,0,4,templates=True)[0])
        cases,info=generate(code,0,4,templates=False)
        self.assertIsNone(cases)
        self.assertEqual(info["error_type"],"NameError")

    def test_unseen_task_setup_repair_then_generator_and_diagnostics(self):
        def source(code):
            return {"language":"python","code":code}
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)
            manifest={"problems":[{"id":"902","statement":"Read x in [1,9], output x+1.",
                "comparison":"tokens","samples":[{"stdin":"1\n","stdout":"2\n"}],
                "validator":source("import sys\na=sys.stdin.read().split();print('VALID' if len(a)==1 and a[0].isdigit() and 1<=int(a[0])<=9 else 'INVALID')"),
                "oracle":source("# HIDDEN_REFERENCE\nprint(int(input())+1)"),
                "solutions":[{"id":"902-1",**source("x=int(input());print(x+1 if x<9 else 0)")}]}]}
            file=path/"manifest.json";file.write_text(json.dumps(manifest))
            tasks=load_manifest(file,trust_judge=True)
            cfg=config_for(tasks,["902"],str(file),True,bootstrap_tests=0,rag=False,
                           rag_tests=0,coverage=False,random_tests=4,batch=4,first_rounds=1,max_rounds=1)
            seen=[]
            def chat(messages,**kwargs):
                self.assertEqual(kwargs["response_format"],{"type":"json_object"})
                self.assertNotIn("HIDDEN_REFERENCE",json.dumps(messages))
                payload=json.loads(messages[1]["content"])
                seen.append(payload)
                if "requested" in payload:
                    if len(seen)==1:
                        return reply({"generator":"def generate(seed,count):\n return [undefined_variable]"})
                    self.assertIn("NameError",json.dumps(payload["previous_feedback"]))
                    return reply({"generator":"def generate(seed,count):\n return ['2\\n','3\\n','4\\n','5\\n'][:count]"})
                self.assertTrue(payload["task_progress"]["shared_generator_installed"])
                self.assertIn("python_ast",json.dumps(payload))
                return reply({"hypothesis":"Boundary branch returns zero for nine","calls":[
                    {"tool":"diagnose","args":{"inputs":[{"stdin":"9\n"}]}},
                    {"tool":"try_test","args":{"stdin":"9\n"}}]})
            root=path/"run"
            result=execute(root,tasks,cfg,Quota(path/"quota.json"),chat=chat,notify=lambda _:None)
            self.assertEqual(result["score"]["verified"],1)
            self.assertEqual(result["tools"]["model:install_generator_attempt"],2)
            self.assertEqual(result["tools"]["model:install_generator"],1)
            self.assertEqual(result["run_usage"]["requests"],3)
            self.assertEqual(export_run(root,tasks,"external")["verified"],1)
            self.assertTrue((root/"tasks/902/generator-meta.json").exists())

    def test_setup_ready_inputs_are_checked_without_installing_generator(self):
        # Use an independent trusted fixture to exercise escaped stdin provenance.
        from evaluation.dataset import load_task
        task=load_task("2")
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)/"run"
            cfg=config_for({"2":task},["2"],None,False,bootstrap_tests=0,rag=False,
                           rag_tests=0,coverage=False,diagnostics=False,random_tests=1,
                           setup_rounds=1,first_rounds=1,max_rounds=1,json_mode=False)
            def chat(messages,**kwargs):
                self.assertNotIn("response_format",kwargs)
                if "requested" in json.loads(messages[1]["content"]):
                    return reply({"inputs":["12\\n14\\n"]})
                return reply({"finish":True})
            result=execute(root,{"2":task},cfg,Quota(Path(directory)/"quota.json"),chat=chat,notify=lambda _:None)
            self.assertFalse((root/"tasks/2/generator.py").exists())
            self.assertNotIn("model:install_generator",result["tools"])
            self.assertIn("model:try_tests",result["tools"])
            self.assertTrue((root/"tasks/2/setup-input-provenance.jsonl").exists())
