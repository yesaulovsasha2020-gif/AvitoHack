import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from evaluation.external import load_manifest,check_external,verify_scripts
from evaluation.storage import RunStore
from agent.external import ExternalSession,candidate_rows
from agent.contest import summarize,export
from agent.loop import messages,run_loop
from agent.quota import Quota
from types import SimpleNamespace

VALIDATOR = """import sys
try:
 a,b=map(int,sys.stdin.read().split())
 print('VALID' if 1<=a<=100 and 1<=b<=100 else 'INVALID')
except ValueError: print('INVALID')
"""
ORACLE = "a,b=map(int,input().split());print(max(a,b))"
ORACLE2 = "a,b=map(int,input().split());print(a if a>b else b)"
BUGGY = "a,b=map(int,input().split());print(a)"
SRC=lambda code:{"language":"python","code":code}


def fixture(path,*,supplied=False,comparison="tokens",samples=True):
    task={"id":"71","statement":"Read two integers A and B in 1..100. Print their maximum.",
          "comparison":comparison,
          "samples":[{"stdin":"3 2\n","stdout":"3\n"}] if samples else [],
          "solutions":[{"id":"71-1",**SRC(BUGGY)}]}
    if supplied:
        task.update(validator=SRC(VALIDATOR),oracle=SRC(ORACLE))
    path.write_text(json.dumps({"problems":[task]}))
    return path


class ExternalTests(unittest.TestCase):
    def test_real_generated_judge_never_verified_and_replay_zip(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            task=load_manifest(fixture(path/"tasks.json"))["71"]
            s=ExternalSession(path/"run","71-1",task=task,share=False)
            result=s.call("install_judge",{"validator":VALIDATOR,"oracle":ORACLE,"oracle2":ORACLE2})
            self.assertEqual(result["status"],"judge_installed",result)
            self.assertEqual(result["sample_check"]["status"],"passed_samples")
            self.assertNotIn("reference_code",s.context()["problem"])
            r=s.call("generate_and_test",{"code":"import json;print(json.dumps(['4 2\\n','1 9\\n']))"})
            self.assertEqual(r["candidate_count"],1,r)
            self.assertFalse(s.solved)
            self.assertTrue(s.has_candidate)
            candidate=s.candidates()[0]
            self.assertEqual(candidate["evidence"]["expected_source"],"two_provisional_oracles")
            self.assertEqual(candidate["evidence"]["validity"],"provisional_validator")
            self.assertEqual(candidate["verdict"],"WA")
            self.assertEqual(summarize({"71":task},s.store)["provisional_only"],1)
            strict=export({"71":task},s.store,path/"verified.zip")
            self.assertEqual(strict["verified"],0)
            self.assertEqual(strict["candidates"],0)
            loose=export({"71":task},s.store,path/"candidates.zip",True)
            self.assertEqual(loose["candidates"],1)
            with ZipFile(path/"candidates.zip") as z:
                self.assertEqual(z.namelist(),["71-1.in"])
                self.assertEqual(z.read("71-1.in"),b"1 9\n")
            again=ExternalSession(path/"run","71-1",task=task,share=False)
            self.assertEqual(again.generated["oracle"]["code"],ORACLE)
            self.assertTrue(again.has_candidate)
            self.assertIn("install_judge",json.loads(messages(again)[1]["content"])["tools"])

    def test_reject_bad_judge_and_oracle_disagreement(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            task=load_manifest(fixture(path/"tasks.json"))["71"]
            s=ExternalSession(path/"run","71-1",task=task,share=False)
            self.assertEqual(s.call("install_judge",{"oracle":"print(0)"})["status"],"judge_rejected")
            self.assertEqual(s.generated,{})
            r=s.call("install_judge",{"validator":VALIDATOR,"oracle":ORACLE,"oracle2":BUGGY})
            self.assertEqual(r["status"],"judge_installed")
            r=s.call("try_test",{"stdin":"1 9\n"})
            self.assertEqual(r["evidence"]["expected_source"],"oracle_disagreement")
            self.assertNotIn(r["verdict"],("WA","RE","TLE"))
            self.assertFalse(s.has_candidate)

    def test_trust_is_explicit(self):
        with tempfile.TemporaryDirectory() as name:
            path=fixture(Path(name)/"tasks.json",supplied=True)
            task=load_manifest(path)["71"]
            s=task.solutions[0]
            self.assertEqual(check_external(task,s,"1 9\n",{})["status"],"candidate")
            trusted=load_manifest(path,trust_judge=True)["71"]
            result=check_external(trusted,s,"1 9\n",{})
            self.assertEqual(result["status"],"verified")
            self.assertEqual(result["verdict"],"WA")
            self.assertEqual(check_external(trusted,s,"0 9\n",{})["status"],"invalid")

    def test_official_samples_and_multiple_outputs(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)/"tasks.json"
            raw={"problems":[{"id":"72","statement":"Print any pair summing to N.",
                 "samples":[{"stdin":"3\n","stdout":"1 2\n"}],
                 "comparison":"unknown",
                 "solutions":[{"id":"72-1",**SRC("print('0 3')")},
                              {"id":"72-2",**SRC("print('2 2')")}],
                 "checker":SRC("import sys,json\nr=json.load(sys.stdin)\nprint('ACCEPT' if len(r['actual'].split())==2 and sum(map(int,r['actual'].split()))==int(r['stdin']) else 'REJECT')")} ]}
            path.write_text(json.dumps(raw))
            task=load_manifest(path,trust_judge=True)["72"]
            r=check_external(task,task.solutions[0],"3\n",{})
            self.assertNotEqual(r.get("verdict"),"WA")
            r=check_external(task,task.solutions[1],"3\n",{})
            self.assertEqual(r["status"],"verified")
            self.assertEqual(r["verdict"],"WA")

    def test_mock_model_portable_run(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            task=load_manifest(fixture(path/"tasks.json"))["71"]
            s=ExternalSession(path/"run","71-1",task=task,mode="qwen",share=False)
            q=Quota(path/"quota.json",output_limit=100)
            actions=iter([{"calls":[{"tool":"install_judge","args":{"validator":VALIDATOR,"oracle":ORACLE}}]},
                          {"calls":[{"tool":"try_test","args":{"stdin":"1 9\n"}}]},
                          {"finish":True}])
            def chat(req,**kw):
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                    content=json.dumps(next(actions))))],usage=SimpleNamespace(prompt_tokens=30,completion_tokens=10))
            result=run_loop(s,quota=q,chat=chat,max_rounds=3,max_tokens=40)
            self.assertEqual(result["status"],"candidate",result)
            self.assertEqual(q.summary()["output"],30)
            self.assertEqual(summarize({"71":task},s.store)["provisional_only"],1)

    def test_wall_timeout_never_exportable(self):
        with tempfile.TemporaryDirectory() as name:
            task=load_manifest(fixture(Path(name)/"tasks.json"))["71"]
            with patch("evaluation.external.execute",return_value={
                "status":"TLE","stdout":"","timeout_kind":"wall"}):
                result=check_external(task,task.solutions[0],"3 2\n",{})
            self.assertEqual(result["status"],"candidate")
            self.assertFalse(result["evidence"]["cpu_timeout"])
            store=RunStore(Path(name)/"run")
            store.append(task,task.solutions[0],"3 2\n",result,strategy="test")
            self.assertFalse(candidate_rows(store,task,task.solutions[0]))


    def test_shared_judge_and_single_reference_run(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            manifest=fixture(path/"tasks.json")
            raw=json.loads(manifest.read_text())
            raw["problems"][0]["solutions"].append({"id":"71-2",**SRC("a,b=map(int,input().split());print(min(a,b))")})
            manifest.write_text(json.dumps(raw))
            task=load_manifest(manifest)["71"]
            a=ExternalSession(path/"run","71-1",task=task,share=True)
            self.assertEqual(a.call("install_judge",{"validator":VALIDATOR,"oracle":ORACLE})["status"],"judge_installed")
            b=ExternalSession(path/"run","71-2",task=task,share=True)
            self.assertEqual(b.generated["oracle"]["code"],ORACLE)
            with patch("evaluation.external.expected_output",return_value=("9\n","provisional_oracle")) as expected:
                r=b.call("try_test",{"stdin":"1 9\n"})
                self.assertEqual(expected.call_count,1)
            self.assertEqual(r["status"],"candidate")
            self.assertEqual(summarize({"71":task},b.store)["provisional_only"],2)
            independent=ExternalSession(path/"isolated","71-2",task=task,share=False)
            self.assertEqual(independent.generated,{})

    def test_unknown_validity_not_exported(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            task=load_manifest(fixture(path/"tasks.json"))["71"]
            s=ExternalSession(path/"run","71-1",task=task,share=False)
            r=s.call("install_judge",{"oracle":ORACLE})
            self.assertEqual(r["status"],"judge_installed")
            r=s.call("try_test",{"stdin":"1 9\n"})
            self.assertEqual(r["status"],"candidate")
            self.assertEqual(r["evidence"]["validity"],"unknown")
            result=export({"71":task},s.store,path/"c.zip",True)
            self.assertEqual(result["candidates"],0)

    def test_generated_checker_cannot_verify_wa(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            task=load_manifest(fixture(path/"tasks.json",comparison="unknown"))["71"]
            s=ExternalSession(path/"run","71-1",task=task,share=False)
            code="import json,sys\nr=json.load(sys.stdin); a,b=map(int,r['stdin'].split()); print('ACCEPT' if r['actual'].split()==[str(max(a,b))] else 'REJECT')"
            r=s.call("install_judge",{"checker":code,"validator":VALIDATOR})
            self.assertEqual(r["status"],"judge_installed")
            r=s.call("try_test",{"stdin":"1 9\n"})
            self.assertEqual(r["status"],"candidate")
            self.assertEqual(r["verdict"],"WA")
            self.assertFalse(s.solved)

    def test_external_neighbors_require_validator_and_keep_provisional(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            task=load_manifest(fixture(path/"tasks.json"))["71"]
            s=ExternalSession(path/"run","71-1",task=task,share=False)
            self.assertEqual(s.call("neighbor_search",{"limit":24})["status"],"unavailable")
            self.assertEqual(s.call("install_judge",{"validator":VALIDATOR,"oracle":ORACLE,
                                                    "oracle2":ORACLE2})["status"],"judge_installed")
            result=s.call("neighbor_search",{"limit":24})
            self.assertGreater(result["candidate_count"],0,result)
            self.assertTrue(s.has_candidate)
            self.assertFalse(s.solved)
            for row in s.candidates():
                self.assertEqual(row["evidence"]["validity"],"provisional_validator")
                self.assertEqual(row["evidence"]["expected_source"],"two_provisional_oracles")
                self.assertEqual(row["status"],"candidate")
            before=s.budget()["tests_left"]
            row=s.candidates()[0]
            text=s.store.read_input(task.id,row["input_hash"])
            self.assertEqual(s.call("try_test",{"stdin":text})["status"],"duplicate")
            self.assertEqual(s.budget()["tests_left"],before)
            self.assertEqual(export({"71":task},s.store,path/"verified.zip")["verified"],0)
            self.assertEqual(export({"71":task},s.store,path/"candidate.zip",True)["candidates"],1)

    def test_revision_change_rechecks_same_input(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            task=load_manifest(fixture(path/"tasks.json"))["71"]
            s=ExternalSession(path/"run","71-1",task=task,share=False)
            s.call("install_judge",{"validator":VALIDATOR,"oracle":ORACLE})
            result=s.call("try_test",{"stdin":"1 9\n"})
            self.assertEqual(result["status"],"candidate")
            self.assertEqual(s.call("try_test",{"stdin":"1 9\n"})["status"],"duplicate")
            s.call("install_judge",{"oracle2":ORACLE2})
            result=s.call("try_test",{"stdin":"1 9\n"})
            self.assertEqual(result["status"],"candidate")
            self.assertEqual(result["evidence"]["expected_source"],"two_provisional_oracles")
            self.assertEqual(len(s.candidates()),2)

    def test_unknown_validity_does_not_finish_search(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            task=load_manifest(fixture(path/"tasks.json"))["71"]
            s=ExternalSession(path/"run","71-1",task=task,share=False)
            s.call("install_judge",{"oracle":ORACLE})
            s.call("try_test",{"stdin":"1 9\n"})
            self.assertFalse(s.has_candidate)
            self.assertEqual(s.context()["judge"]["eligible_candidate_count"],0)
            self.assertEqual(len(s.candidates()),1)

    def test_independent_audit_rejects_bad_provisional_oracle(self):
        from agent.audit import audit
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            task=load_manifest(fixture(path/"tasks.json"))["71"]
            s=ExternalSession(path/"run","71-1",task=task,share=False)
            wrong="a,b=map(int,input().split());print(a+b if a==b else max(a,b))"
            self.assertEqual(s.call("install_judge",{"validator":VALIDATOR,"oracle":wrong})["status"],"judge_installed")
            self.assertEqual(s.call("try_test",{"stdin":"2 2\n"})["status"],"candidate")
            self.assertEqual(s.call("try_test",{"stdin":"1 9\n"})["status"],"candidate")
            trusted=load_manifest(fixture(path/"reviewed.json",supplied=True),trust_judge=True)
            result=audit({"71":task},trusted,path/"run",path/"audit")
            self.assertEqual(result["tested"],2)
            self.assertEqual(result["confirmed"],1)
            self.assertEqual(result["disproved"],1)
            self.assertEqual(result["score"]["verified"],1)
            self.assertFalse(s.solved)
            self.assertEqual(export(trusted,RunStore(path/"audit"),path/"audit.zip")["verified"],1)
            with ZipFile(path/"audit.zip") as z:
                self.assertEqual(z.read("71-1.in"),b"1 9\n")

    def test_audit_rejects_mismatched_solution(self):
        from agent.audit import assert_compatible
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)
            source_tasks=load_manifest(fixture(path/"tasks.json"))
            reviewed=fixture(path/"reviewed.json",supplied=True)
            raw=json.loads(reviewed.read_text())
            raw["problems"][0]["solutions"][0]["code"]="print(0)"
            reviewed.write_text(json.dumps(raw))
            trusted=load_manifest(reviewed,trust_judge=True)
            with self.assertRaises(ValueError):
                assert_compatible(source_tasks,trusted)
