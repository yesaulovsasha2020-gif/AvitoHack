"""Generator smoke policy and end-to-end repair with injected model responses."""
from contextlib import ExitStack
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from agent.bench import config_for, execute, install_generator, setup_feedback
from agent.external import ExternalSession
from agent.launch import export_run
from agent.quota import Quota
from agent.session import dump
from evaluation.external import load_manifest
from evaluation.storage import RunStore

VALIDATOR="import sys\na=sys.stdin.read().split();print('VALID' if len(a)==1 and a[0].isdigit() and 1<=int(a[0])<=9 else 'INVALID')"
ORACLE="# PRIVATE_REFERENCE_SMOKE\nprint(int(input())+1)"
BUGGY="x=int(input());print(x+1 if x!=9 else 0)"
BAD="def generate(seed,count): return ['2\\n','99\\n','99\\n','0\\n','-1\\n']"
GOOD_FUNCTION="def generate(seed,count): return ['2\\n','9\\n','9\\n']"
GOOD_LEGACY="import json;print(json.dumps(['2\\n','9\\n','9\\n']))"


def src(code):
    return {"language":"python","code":code}


def manifest(path, trusted=True, supplied_validator=True):
    row={"id":"932","statement":"Read an integer x in [1,9] and print x+1.",
         "comparison":"tokens","samples":[{"stdin":"1\n","stdout":"2\n"}],
         "oracle":src(ORACLE),"solutions":[{"id":"932-1",**src(BUGGY)}]}
    if supplied_validator:
        row["validator"]=src(VALIDATOR)
    path.write_text(json.dumps({"problems":[row]}))
    return load_manifest(path,trust_judge=trusted)


def reply(value):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content=json.dumps(value)),finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=40,completion_tokens=20))


def fake_sandbox(code,language,stdin,**kw):
    # Explicit fixture outputs, not execution of model code on the host.
    if code==VALIDATOR:
        return {"status":"OK","stdout":"VALID\n" if stdin in {"1\n","2\n","9\n"} else "INVALID\n"}
    if code==ORACLE:
        return {"status":"OK","stdout":{"1\n":"2\n","2\n":"3\n","9\n":"10\n"}[stdin]}
    if code==BUGGY:
        return {"status":"OK","stdout":{"1\n":"2\n","2\n":"3\n","9\n":"0\n"}[stdin]}
    raise AssertionError("unexpected source in mock sandbox")


def fake_generator(code,**options):
    if code==BAD:
        emitted=["2\n","99\n","99\n","0\n","-1\n"]
    elif code in (GOOD_FUNCTION,GOOD_LEGACY):
        emitted=["2\n","9\n","9\n"]
    else:
        raise AssertionError("unexpected source in mock generator")
    unique=list(dict.fromkeys(emitted)); kept=unique[:options["count"]]
    return {"cases":kept,"info":{"status":"generated","produced":len(emitted),
        "unique":len(unique),"returned":len(kept),"truncated":len(unique)>len(kept),
        "mode":"script_stdout" if code==GOOD_LEGACY else "function_return"}}


class SmokePolicyTests(unittest.TestCase):
    def test_unknown_is_distinct_from_invalid_and_large_input_is_preserved(self):
        with TemporaryDirectory() as d:
            p=Path(d);task=manifest(p/"manifest.json")["932"]
            session=ExternalSession(p/"run","932-1",task=task)
            large="x"*5000
            with patch("agent.bench.generate",return_value=(["2\n",large],{"produced":3,"unique":2})), \
                 patch("agent.bench.validator_result",side_effect=lambda src,text:True if text=="2\n" else None):
                result=install_generator(p/"run",task,session,"unused")
            self.assertEqual(result["status"],"generator_error")
            self.assertEqual(result["stats"]["valid"],2)
            self.assertEqual(result["stats"]["unknown"],2)
            self.assertEqual(result["stats"]["invalid"],0)
            self.assertEqual(result["stats"]["duplicates"],2)
            self.assertEqual(result["stats"]["unique_across_seeds"],2)
            self.assertEqual(result["stats"]["cross_seed_repeats"],2)
            self.assertTrue(result["problem_input"]["truncated"])
            self.assertIn("unknown",result["problem_input"]["reason"])
            self.assertEqual(session.store.read_input(task.id,result["problem_input"]["input_id"]),large)
            self.assertFalse((p/"run/tasks/932/generator.py").exists())
            self.assertEqual(session.store.records,[])
            feedback=setup_feedback({"generator":result,"ready_inputs":{"status":"checked","samples":["a"*9000]}})
            self.assertLessEqual(len(dump(feedback)),2400)
            self.assertEqual(feedback["generator"]["problem_input"],result["problem_input"])
            self.assertEqual(feedback["generator"]["stats"],result["stats"])

    def test_rejected_input_over_unknown_and_deterministic_valid_duplicates(self):
        with TemporaryDirectory() as d:
            p=Path(d);task=manifest(p/"manifest.json")["932"]
            session=ExternalSession(p/"run","932-1",task=task)
            with patch("agent.bench.generate",return_value=(["2\n","?","99\n"],{"produced":4,"unique":3})), \
                 patch("agent.bench.validator_result",side_effect=lambda src,text:{"2\n":True,"?":None,"99\n":False}[text]):
                bad=install_generator(p/"run",task,session,"unused")
            self.assertEqual(bad["stats"]["invalid"],2)
            self.assertEqual(bad["stats"]["unknown"],2)
            self.assertEqual(bad["problem_input"]["stdin"],"99\n")
            self.assertEqual(bad["problem_input"]["validity"],"invalid")
            with patch("agent.bench.generate",return_value=(["2\n"],{"produced":8,"unique":1})), \
                 patch("agent.bench.validator_result",return_value=True):
                good=install_generator(p/"run",task,session,GOOD_FUNCTION)
            self.assertEqual(good["status"],"generator_installed")
            self.assertEqual(good["stats"]["duplicates"],14)
            self.assertEqual(good["stats"]["unique_across_seeds"],1)
            self.assertEqual(good["stats"]["cross_seed_repeats"],1)
            self.assertEqual(good["stats"]["valid"],2)
            self.assertEqual(session.store.records,[])
            meta=json.loads((p/"run/tasks/932/generator-meta.json").read_text())
            self.assertEqual(meta["stats"],good["stats"])

    def test_unchecked_tail_is_not_claimed_valid(self):
        with TemporaryDirectory() as d:
            p=Path(d);task=manifest(p/"manifest.json")["932"]
            session=ExternalSession(p/"run","932-1",task=task)
            with patch("agent.bench.generate",return_value=(["2\n"],{"produced":10,"unique":7})), \
                 patch("agent.bench.validator_result",return_value=True):
                result=install_generator(p/"run",task,session,GOOD_FUNCTION)
            self.assertEqual(result["stats"]["checked_unique"],2)
            self.assertEqual(result["stats"]["unchecked_unique"],12)
            self.assertEqual(result["stats"]["duplicates"],6)


class SmokeRepairTests(unittest.TestCase):
    def exercise(self, *, real, generated_validator, good):
        with TemporaryDirectory() as d, ExitStack() as stack:
            p=Path(d);root=p/"run"
            tasks=manifest(p/"manifest.json",supplied_validator=not generated_validator)
            cfg=config_for(tasks,["932"],str(p/"manifest.json"),True,
                           bootstrap_tests=0,rag=False,rag_tests=0,coverage=False,diagnostics=False,
                           random_tests=4,batch=4,setup_rounds=2,first_rounds=1,max_rounds=1)
            if real:
                import sandbox
                probe=sandbox.run("print(123)","python","",timeout_s=2,memory_mb=256)
                self.assertEqual(probe["status"],"OK",probe)
                self.assertEqual(probe["stdout"].strip(),"123")
            else:
                stack.enter_context(patch("sandbox.run",side_effect=fake_sandbox))
                stack.enter_context(patch("agent.generator._request",side_effect=fake_generator))
            requests=[]
            def chat(messages,**kwargs):
                self.assertNotIn("PRIVATE_REFERENCE_SMOKE",json.dumps(messages))
                self.assertEqual(kwargs["response_format"],{"type":"json_object"})
                payload=json.loads(messages[1]["content"]);requests.append(payload)
                self.assertIn("requested",payload)
                if len(requests)==1:
                    data={"generator":BAD}
                    if generated_validator:
                        data["validator"]=VALIDATOR
                    return reply(data)
                self.assertEqual(len(requests),2)
                self.assertFalse((root/"tasks/932/generator.py").exists())
                feedback=payload["previous_feedback"]["generator"]
                self.assertEqual(feedback["status"],"generator_error")
                self.assertEqual(feedback["problem_input"]["stdin"],"99\n")
                self.assertIn("rejected",feedback["problem_input"]["reason"])
                self.assertEqual(feedback["stats"]["valid"],2)
                self.assertEqual(feedback["stats"]["invalid"],6)
                self.assertEqual(feedback["stats"]["unknown"],0)
                self.assertEqual(feedback["stats"]["duplicates"],2)
                self.assertEqual(feedback["stats"]["cross_seed_repeats"],4)
                self.assertEqual(feedback["stats"]["unique_across_seeds"],4)
                return reply({"generator":good})
            quota=Quota(p/"quota.json")
            result=execute(root,tasks,cfg,quota,chat=chat,notify=lambda _:None)
            self.assertEqual(len(requests),2)
            self.assertEqual(result["stop_reason"],"complete")
            self.assertEqual(quota.summary()["requests"],2)
            self.assertEqual(quota.summary()["output"],40)
            self.assertEqual(result["tools"]["model:install_generator_attempt"],2)
            self.assertEqual(result["tools"]["model:install_generator"],1)
            meta=json.loads((root/"tasks/932/generator-meta.json").read_text())
            self.assertEqual(meta["stats"]["invalid"],0)
            self.assertEqual(meta["stats"]["unknown"],0)
            self.assertEqual(meta["stats"]["duplicates"],2)
            self.assertEqual(meta["stats"]["unique_across_seeds"],2)
            self.assertEqual(meta["stats"]["cross_seed_repeats"],2)
            self.assertEqual(meta["stats"]["validator_kind"],
                             "provisional_validator" if generated_validator else "trusted_validator")
            store=RunStore(root)
            hit=store.lookup(tasks["932"],tasks["932"].solutions[0],"9\n")
            self.assertEqual(hit["verdict"],"WA")
            self.assertEqual(hit["status"],"candidate" if generated_validator else "verified")
            self.assertTrue(hit["evidence"]["reproduced"])
            self.assertIsNone(store.lookup(tasks["932"],tasks["932"].solutions[0],"99\n"))
            strict=export_run(root,tasks,"external")
            self.assertEqual(strict["verified"],0 if generated_validator else 1)
            self.assertEqual(strict["candidates"],0)
            if generated_validator:
                provisional=export_run(root,tasks,"external",True)
                self.assertEqual(provisional["candidates"],1)
                archive=root/"candidates.zip"
            else:
                archive=root/"submission.zip"
            with ZipFile(archive) as z:
                self.assertEqual(z.namelist(),["932-1.in"])
                self.assertEqual(z.read("932-1.in"),b"9\n")
            if generated_validator:
                with ZipFile(root/"submission.zip") as z:
                    self.assertEqual(z.namelist(),[])

    def test_mock_repair_verified_function(self):
        self.exercise(real=False,generated_validator=False,good=GOOD_FUNCTION)

    def test_mock_repair_candidate_legacy(self):
        self.exercise(real=False,generated_validator=True,good=GOOD_LEGACY)

    def test_docker_repair_verified_function(self):
        self.exercise(real=True,generated_validator=False,good=GOOD_FUNCTION)

    def test_docker_repair_candidate_legacy(self):
        self.exercise(real=True,generated_validator=True,good=GOOD_LEGACY)


if __name__=="__main__":
    unittest.main()
