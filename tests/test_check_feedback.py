"""Synthetic full-stdin and rejection feedback regressions, without real API."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agent.loop import messages, run_loop
from agent.quota import Quota
from agent.session import Session
from agent.external import ExternalSession
from agent.feedback import compact_result, size
from evaluation.dataset import Task, digest
from evaluation.external import load_manifest, validator_result
from evaluation.validation_feedback import ValidationResult
from test_audit_feedback import action, reply

GOOD="2\n3 4\n"
HIT="2\n9 1\n"
HEADER="2\n"
BODY="3 4\n"
BAD="3\n3 4\n"
REFERENCE="SYNTHETIC_PRIVATE_REFERENCE"
REMINDER="Each generate() list element"


def accepted(stdin):
    lines=stdin.splitlines()
    if len(lines)!=2:
        return False
    try:
        values=list(map(int,lines[1].split()))
        return int(lines[0])==len(values) and 1<=len(values)<=3
    except ValueError:
        return False


def synthetic_task(reason=False):
    def validate(stdin):
        good=accepted(stdin)
        if reason and not good:
            return ValidationResult(False,"Expected a size line and exactly that many integers.")
        return good
    return Task("971","Read n, then n integers; output their sum.",
        [{"id":"971-1","language":"python","code":"# fixture target"}],
        {"validator":validate,"oracle":lambda text:str(sum(map(int,text.splitlines()[1].split())))+"\n",
         "reference_code":REFERENCE,"comparison":"tokens","time_limit_s":1,"memory_limit_mb":256},
        "synthetic-judge-feedback-v1")


def fake_runner(code,language,stdin,**kw):
    if not accepted(stdin):
        raise AssertionError("invalid input reached execution")
    return {"status":"OK","stdout":"0\n" if stdin==HIT else
            str(sum(map(int,stdin.splitlines()[1].split())))+"\n","stderr":""}


def next_result(session):
    payload=json.loads(messages(session)[1]["content"])
    return payload["recent_attempts"][-1]["result"] if "recent_attempts" in payload else payload["recent"][-1]["result"]


def assert_counts(test,result,*,valid,invalid,duplicate,verified,requested,produced,unique):
    test.assertEqual({k:result["counts"][k] for k in ("valid","invalid","duplicate","verified")},
        dict(valid=valid,invalid=invalid,duplicate=duplicate,verified=verified))
    test.assertEqual({k:result[k] for k in ("requested","produced","unique")},
        dict(requested=requested,produced=produced,unique=unique))


class CheckFeedbackTests(unittest.TestCase):
    def session(self,d,reason=False,**kwargs):
        s=Session(Path(d)/"run","971-1",task=synthetic_task(reason),mode="qwen",share=False,**kwargs)
        s.benchmark_context={}
        return s

    def test_complete_stdin_is_valid(self):
        with TemporaryDirectory() as d:
            s=self.session(d)
            with patch("sandbox.checker.run",side_effect=fake_runner) as runner:
                r=s.call("try_test",{"stdin":GOOD})
            self.assertEqual(r["status"],"passed")
            self.assertEqual(runner.call_count,1)
            assert_counts(self,r,valid=1,invalid=0,duplicate=0,verified=0,requested=1,produced=1,unique=1)
            self.assertNotIn("invalid_example",r)

    def test_header_has_unknown_reason_and_no_execution(self):
        with TemporaryDirectory() as d:
            s=self.session(d)
            with patch("sandbox.checker.run") as runner:
                r=s.call("try_test",{"stdin":HEADER})
                runner.assert_not_called()
            self.assertEqual(r["status"],"invalid")
            self.assertEqual(r["invalid_example"]["stdin"],HEADER)
            self.assertEqual(r["invalid_example"]["input_id"],digest(HEADER))
            self.assertFalse(r["invalid_example"]["reason_known"])
            self.assertIn("unknown",r["reason"])
            self.assertIn(REMINDER,r["input_format_hint"])
            self.assertEqual(s.store.read_input("971",digest(HEADER)),HEADER)
            assert_counts(self,next_result(s),valid=0,invalid=1,duplicate=0,verified=0,requested=1,produced=1,unique=1)

    def test_all_invalid_generator_reaches_next_mock_request(self):
        with TemporaryDirectory() as d:
            s=self.session(d,reason=True)
            requests=[]
            def chat(req,**kw):
                payload=json.loads(req[1]["content"])
                requests.append(payload)
                self.assertNotIn(REFERENCE,json.dumps(req))
                if len(requests)==1:
                    return action("generate_and_test",{"code":"fixture generator","count":4,"stop_on_hit":False})
                r=payload["recent_attempts"][-1]["result"]
                assert_counts(self,r,valid=0,invalid=2,duplicate=1,verified=0,requested=4,produced=3,unique=2)
                self.assertEqual(r["invalid_example"]["stdin"],HEADER)
                self.assertEqual(r["invalid_example"]["input_id"],digest(HEADER))
                self.assertTrue(r["invalid_example"]["reason_known"])
                self.assertIn("exactly that many",r["invalid_example"]["reason"])
                self.assertIn(REMINDER,r["input_format_hint"])
                return reply({"finish":True})
            with patch("agent.generator.generate",return_value=([HEADER,BODY],
                        {"requested":4,"produced":3,"unique":2,"returned":2})),patch("sandbox.checker.run") as runner:
                run_loop(s,quota=Quota(Path(d)/"quota.json"),chat=chat,max_rounds=2,
                         allow_rag=False,allow_coverage=False)
                runner.assert_not_called()
            self.assertEqual(len(requests),2)
            self.assertFalse(s.solved)
            self.assertEqual(s.state["tests"],2)

    def test_mixed_batch_counts_and_verified_unchanged(self):
        with TemporaryDirectory() as d:
            s=self.session(d)
            with patch("sandbox.checker.run",side_effect=fake_runner):
                r=s.call("try_tests",{"inputs":[{"stdin":x} for x in (GOOD,HEADER,GOOD,HIT,BAD)],
                                      "stop_on_hit":False})
            self.assertEqual(r["status"],"verified")
            assert_counts(self,r,valid=2,invalid=2,duplicate=1,verified=1,requested=5,produced=5,unique=4)
            self.assertEqual(r["invalid_example"]["stdin"],HEADER)
            self.assertEqual(len(s.store.verified(s.task,s.solution)),1)
            self.assertEqual(r["hits"][0]["input_id"],digest(HIT))
            self.assertEqual(next_result(s)["invalid_example"],r["invalid_example"])
            self.assertEqual(s.state["tests"],4)
            with patch("sandbox.checker.run") as runner:
                dup=s.call("try_test",{"stdin":HEADER})
                runner.assert_not_called()
            assert_counts(self,dup,valid=0,invalid=0,duplicate=1,verified=0,requested=1,produced=1,unique=1)
            self.assertTrue(dup["invalid_example"]["duplicate"])

    def test_unprocessed_tail_and_large_invalid_preview(self):
        with TemporaryDirectory() as d:
            s=self.session(d,max_tests=1)
            long="x"*5000
            with patch("sandbox.checker.run") as runner,patch("agent.generator.generate",return_value=(
                    [long,GOOD],{"produced":5,"unique":4,"returned":2,"truncated":True})):
                r=s.call("generate_and_test",{"code":"fixture","count":2,"stop_on_hit":False})
                runner.assert_not_called()
            assert_counts(self,r,valid=0,invalid=1,duplicate=1,verified=0,requested=2,produced=5,unique=4)
            self.assertEqual(r["unprocessed_unique"],3)
            ex=next_result(s)["invalid_example"]
            self.assertTrue(ex["truncated"])
            self.assertNotIn("stdin",ex)
            self.assertEqual(ex["input_id"],digest(long))
            self.assertEqual(s.store.read_input("971",ex["input_id"]),long)
            self.assertLessEqual(size(compact_result("generate_and_test",r)),2600)


class ExternalFeedbackTests(unittest.TestCase):
    def exercise(self,root,real=False,trusted=True):
        validator=("import sys\n"
                   "s=sys.stdin.read().splitlines()\n"
                   "ok=len(s)==2 and s[0]=='2' and len(s[1].split())==2\n"
                   "print('VALID' if ok else 'INVALID')\n"
                   "if not ok: print('VALIDATOR_REASON: missing full input',file=sys.stderr)\n")
        oracle="print(7)"
        buggy="print(7)"
        path=root/"manifest.json"
        path.write_text(json.dumps({"problems":[{"id":"972",
            "statement":"Read 2, then two integers. Print 7.","comparison":"tokens",
            "validator":{"language":"python","code":validator},
            "oracle":{"language":"python","code":oracle},
            "solutions":[{"id":"972-1","language":"python","code":buggy}]}]}))
        task=load_manifest(path,trust_judge=trusted)["972"]
        s=ExternalSession(root/"run","972-1",task=task,share=False,mode="qwen")
        s.benchmark_context={}
        def fake(code,language,stdin,**kwargs):
            if code==validator:
                return {"status":"OK","stdout":"VALID\n" if stdin==GOOD else "INVALID\n",
                        "stderr":"" if stdin==GOOD else "VALIDATOR_REASON: missing full input\n"}
            self.assertEqual(stdin,GOOD)
            return {"status":"OK","stdout":"7\n","stderr":""}
        def calls():
            return s.call("try_tests",{"inputs":[{"stdin":HEADER},{"stdin":GOOD}],"stop_on_hit":False})
        if real:
            r=calls()
        else:
            with patch("sandbox.run",side_effect=fake):
                r=calls()
        assert_counts(self,r,valid=1,invalid=1,duplicate=0,verified=0,requested=2,produced=2,unique=2)
        ex=next_result(s)["invalid_example"]
        self.assertEqual(ex["reason"],"missing full input")
        self.assertTrue(ex["reason_known"])
        self.assertEqual(ex["stdin"],HEADER)
        old=s.store.lookup(task,s.solution,HEADER)
        self.assertEqual(old["status"],"invalid" if trusted else "candidate")
        self.assertEqual(old["evidence"]["validity"],"invalid" if trusted else "provisional_invalid")
        self.assertEqual(s.store.verified(task,s.solution),[])

    def test_external_reason_and_provisional_status(self):
        for trusted in (True,False):
            with self.subTest(trusted=trusted),TemporaryDirectory() as d:
                self.exercise(Path(d),trusted=trusted)

    def test_external_legacy_stdout_is_unchanged(self):
        for stdout,stderr,status,expected in (
                ("VALID\n","", "OK",True),("INVALID\n","arbitrary noise","OK",False),
                ("INVALID: wrong header","", "OK",None),("INVALID\n","", "RE",None)):
            with patch("evaluation.external.execute",return_value={"status":status,"stdout":stdout,"stderr":stderr}):
                self.assertIs(validator_result({},HEADER),expected)

    @unittest.skipUnless(os.environ.get("AVITOHACK_TEST_CHECK_FEEDBACK_DOCKER")=="1","opt-in Docker regression")
    def test_real_docker_external_reason(self):
        with TemporaryDirectory() as d:
            self.exercise(Path(d),real=True)


if __name__=="__main__":
    unittest.main()
