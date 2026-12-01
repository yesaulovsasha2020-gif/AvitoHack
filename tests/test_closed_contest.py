import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from agent import background, bench
from agent.adaptive import contest_stop, record
from agent.contest_output import ContestOutput
from agent.external import ExternalSession, review_rows
from agent.parallel import ParallelTask
from agent.quota import Quota
from evaluation.external import check_external, empty_sequence_boundary, load_manifest
from evaluation.storage import RunStore


STATEMENT = r"""Read N ($0 \leq N \leq 10^6$).
Во второй строке содержатся $N$ целых чисел.
Print the numbers in sorted order."""


def manifest(directory, *, count=1, comparison="unknown"):
    path = Path(directory)/"manifest.json"
    path.write_text(json.dumps({"problems": [
        {"id":str(i),"statement":STATEMENT,"comparison":comparison,
         "samples":[{"stdin":"1\n1\n","stdout":"1\n"}],
         "solutions":[{"id":f"{i}-1","language":"python","code":"solution"}],
         "oracle":{"language":"python","code":"reference"}}
        for i in range(1,count+1)]}))
    return path, load_manifest(path,True)


class ClosedContestTests(unittest.TestCase):
    def test_stale_replay_skips_new_revision_before_limiting(self):
        with TemporaryDirectory() as directory:
            _, tasks = manifest(directory)
            task = tasks["1"]
            solution = task.solutions[0]
            store = RunStore(Path(directory)/"run")
            for text, revision in [("old", "a"), ("updated", "a"), ("updated", "b"), ("new", "b")]:
                store.append(task, solution, text, dict(status="candidate", verdict="RE",
                             evidence={"judge_revision":revision}), strategy="test")
            selected = review_rows(store, task, solution, limit=1, skip_revision="b")
            self.assertEqual([store.read_input(task.id, row["input_hash"]) for row in selected], ["old"])

    def test_funnel_counts_shared_input_once_and_separates_judge_outcomes(self):
        from agent.benchmark_metrics import probe_funnel
        row = dict(strategy="auto:bootstrap:neighbor_search", input_hash="a",
                   execution={"status":"RE"}, status="candidate", verdict="RE",
                   evidence={"validity":"unknown"})
        records = [dict(row, solution_id="1-1"), dict(row, solution_id="1-2")]
        result = probe_funnel(records, ["x", "x"], [{"inputs":["y", "y"]}])
        self.assertEqual(result["bootstrap"], dict(observed_inputs=1, accepted_inputs=0,
                         executed_inputs=1, verified_solutions=0))
        self.assertEqual(result["rag"]["observed_inputs"], 1)
        self.assertEqual(result["stress"]["executed_inputs"], 0)

    def test_contest_archives_exist_before_final_export_on_api_error(self):
        for workers in (1,2):
            with self.subTest(workers=workers), TemporaryDirectory() as d:
                manifest_path,tasks=manifest(d,count=2)
                root=Path(d)/"run"
                cfg=bench.config_for(tasks,list(tasks),manifest_path,True,closed_contest=True,
                                     rag=False,checker_workers=workers)
                judge_results=[
                    ("1","0\n\n",{"status":"verified","verdict":"WA"}),
                    ("2","1\n1\n",{"status":"candidate","verdict":"RE",
                     "evidence":{"reproduced":True,"validity":"provisional_validator"}}),
                ]

                def stop_on_api_error(root,task,cfg,quota,request,deadline,notify,**options):
                    session=bench.session_for(root,task,task.solutions[0]["id"],cfg,"manual",deadline)
                    for tid,stdin,result in judge_results:
                        session.store.append(tasks[tid],tasks[tid].solutions[0],stdin,result,strategy="fixture")
                    with ZipFile(root/"submission.zip") as archive:
                        self.assertEqual(archive.namelist(),["1-1.in"])
                        self.assertEqual(archive.read("1-1.in"),b"0\n\n")
                    with ZipFile(root/"candidates.zip") as archive:
                        self.assertEqual(archive.read("2-1.in"),b"1\n1\n")
                    return "api_error"

                q=Quota(Path(d)/"quota.json")
                with patch.object(bench,"process_task",side_effect=stop_on_api_error), patch(
                        "agent.parallel.ParallelTask.safe_step",return_value=False):
                    report=bench.execute(root,tasks,cfg,q,wall_seconds=30,checkpoint_candidates=True,
                                         notify=lambda _:None)
                self.assertEqual(report["stop_reason"],"api_error")

    def test_archive_recovery_uses_complete_records_and_removes_revoked_hit(self):
        with TemporaryDirectory() as d:
            _,tasks=manifest(d)
            root=Path(d)/"run"
            task=tasks["1"]
            sol=task.solutions[0]
            store=RunStore(root)
            store.append(task,sol,"0\n\n",{"status":"verified","verdict":"WA"},strategy="fixture")
            with store.journal.open("ab") as file:
                file.write(b'{"incomplete":"\xd0')
            output=ContestOutput(root,tasks,include_candidates=True)
            with ZipFile(root/"submission.zip") as archive:
                self.assertEqual(archive.read("1-1.in"),b"0\n\n")
            output.store.append(task,sol,"0\n\n",{"status":"passed"},strategy="export_recheck")
            with ZipFile(root/"submission.zip") as archive:
                self.assertEqual(archive.namelist(),[])
            with ZipFile(root/"candidates.zip") as archive:
                self.assertEqual(archive.namelist(),[])
            self.assertEqual(len(RunStore(root).records),2)

    def test_pending_archive_moves_input_to_candidates_and_revokes_invalid_input(self):
        with TemporaryDirectory() as directory:
            _, tasks = manifest(directory)
            task = tasks["1"]
            solution = task.solutions[0]
            root = Path(directory)/"run"
            output = ContestOutput(root, tasks, include_candidates=True)
            text = "2\n2 1\n"

            def entries(name):
                with ZipFile(root/name) as archive:
                    return archive.namelist()

            output.store.append(task, solution, text, dict(status="candidate", verdict="WA",
                                evidence={"validity":"unknown"}), strategy="unknown")
            self.assertEqual(entries("unverified.zip"), ["1-1.in"])
            self.assertEqual(entries("candidates.zip"), [])
            output.store.append(task, solution, text, dict(status="candidate", verdict="WA",
                                evidence={"validity":"provisional_validator","reproduced":True}),
                                strategy="validated")
            self.assertEqual(entries("unverified.zip"), [])
            self.assertEqual(entries("candidates.zip"), ["1-1.in"])
            output.store.append(task, solution, text, dict(status="candidate",
                                evidence={"validity":"provisional_invalid"}), strategy="rejected")
            self.assertEqual(entries("unverified.zip"), [])
            self.assertEqual(entries("candidates.zip"), [])
            self.assertEqual(bench.eligible_candidates(output.store,task,solution), [])
            self.assertEqual(entries("submission.zip"), [])

    def test_static_compile_failure_does_not_repeat_for_every_input(self):
        with TemporaryDirectory() as directory:
            _, tasks = manifest(directory)
            task = tasks["1"]
            root = Path(directory)/"run"
            session = ExternalSession(root, "1-1", task=task)
            session.closed_contest = True
            result=dict(status="error",execution={"status":"CE","stage":"compile"})
            with patch("agent.external.prepare_evidence"), patch("agent.external.check_external",
                                                               return_value=result) as check:
                session._check("1\n1\n","try_tests")
                session._check("1\n2\n","try_tests")
            self.assertEqual(check.call_count, 1)
            self.assertIsNotNone(RunStore(root).compile_failure(task,task.solutions[0]))

    def test_best_effort_only_exports_real_non_sample_search_inputs(self):
        from agent.contest_output import publish_best_effort
        with TemporaryDirectory() as directory:
            _, tasks = manifest(directory, count=5)
            root = Path(directory)/"run"
            store = RunStore(root)
            for task in tasks.values():
                template = task.solutions[0]
                task.solutions[:] = [dict(template,id=f"{task.id}-{i}") for i in range(1,6)]
                for sol in task.solutions:
                    store.append(task,sol,task.samples[0]["stdin"],
                                 dict(status="verified",verdict="WA"),strategy="sample")
            initial=publish_best_effort(root,tasks,store)
            self.assertEqual((initial["count"],initial["total"]),(0,25))
            self.assertEqual(len(initial["missing"]),25)

            for task in tasks.values():
                for sol in task.solutions:
                    store.append(task,sol,"1\n2\n",dict(status="candidate",verdict="WA",
                                 evidence={"validity":"unknown"}),strategy="auto:bootstrap")
            task=tasks["1"]
            solution=task.solutions[0]
            store.append(task,solution,"1\n3\n",dict(status="candidate",verdict="RE",
                         evidence={"validity":"provisional_validator","reproduced":True}),
                         strategy="model:targeted")
            store.append(task,task.solutions[1],"0\n2\n",dict(status="candidate",verdict="RE",
                         evidence={"validity":"unknown"}),strategy="malformed")
            results=publish_best_effort(root,tasks,store)
            self.assertEqual((results["count"],results["total"]),(25,25))
            self.assertEqual(results["missing"],[])
            self.assertEqual(results["entries"]["1-1"]["source"],"model:targeted")
            with ZipFile(root/"best-effort.zip") as archive:
                self.assertEqual(archive.read("1-1.in"),b"1\n3\n")
                self.assertEqual(archive.read("1-2.in"),b"1\n2\n")
                self.assertIsNone(archive.testzip())

    def test_closed_search_keeps_disagreement_after_generated_validator_rejects(self):
        with TemporaryDirectory() as directory:
            _, tasks = manifest(directory, comparison="tokens")
            task = tasks["1"]
            solution = task.solutions[0]
            generated = {"validator":{"language":"python","code":"validator"}}
            def run(src, stdin, **kwargs):
                return {"status":"OK", "stdout":{"validator":"INVALID","reference":"2","solution":"1"}[src["code"]]}
            with patch("evaluation.external.execute", side_effect=run) as execute:
                closed = check_external(task,solution,"1\n2\n",generated,closed=True)
                self.assertEqual(execute.call_count, 3)
                other = check_external(task,solution,"1\n2\n",generated)
                self.assertEqual(execute.call_count, 4)
            self.assertEqual((closed["status"],closed["verdict"]), ("candidate","WA"))
            self.assertEqual(closed["evidence"]["validity"], "unknown")
            self.assertTrue(closed["evidence"]["validator_disagreed"])
            self.assertEqual(other["evidence"]["validity"], "provisional_invalid")

    def test_failed_provisional_checker_preserves_raw_disagreement(self):
        with TemporaryDirectory() as directory:
            _, tasks = manifest(directory)
            task = tasks["1"]
            generated={"checker":{"language":"python","code":"checker"}}
            def run(src, stdin, **kwargs):
                return {"status":"OK", "stdout":{"reference":"2","solution":"1","checker":""}[src["code"]]}
            with patch("evaluation.external.execute", side_effect=run):
                result=check_external(task,task.solutions[0],"1\n2\n",generated,closed=True)
            self.assertTrue(result["evidence"]["output_disagreement"])
            self.assertIsNone(result.get("verdict"))

    def test_explicit_nonunique_output_blocks_generated_token_policy(self):
        from evaluation.external import explicit_nonunique_output
        for clause in ("Если способов несколько, выведите любой из них.",
                       "Абсолютная погрешность не должна превышать 10^-6.",
                       "If multiple answers exist, output any of them."):
            with self.subTest(clause=clause), TemporaryDirectory() as d:
                _,tasks=manifest(d)
                task=tasks["1"]
                task.statement="## Output\n"+clause
                self.assertIsNotNone(explicit_nonunique_output(task.statement))
                session=ExternalSession(Path(d)/"run","1-1",task=task)
                result=session._install({"comparison":"tokens"})
                self.assertEqual(result["status"],"judge_rejected")
                self.assertNotIn("comparison",session.generated)
        self.assertIsNone(explicit_nonunique_output("## Input\noutput any of them\n## Output\nPrint the count."))

    def test_semantic_checker_rejecting_reference_does_not_report_wa(self):
        with TemporaryDirectory() as d:
            _, tasks = manifest(d)
            task = tasks["1"]
            generated = {"checker":{"language":"python","code":"checker"}}
            def execute(src, stdin, **kwargs):
                return {"status":"OK", "stdout":{
                    "reference":"2", "solution":"1", "checker":"REJECT"
                }[src["code"]]}
            with patch("evaluation.external.execute", side_effect=execute):
                result = check_external(task,task.solutions[0],"1\n2\n",generated,closed=True)
            self.assertEqual(result["status"],"candidate")
            self.assertNotIn("verdict",result)
            self.assertFalse(result["evidence"]["checker_reference_accepted"])
            self.assertTrue(result["evidence"]["output_disagreement"])

    def test_solution_record_index_rebuilds_and_isolates_fingerprints(self):
        with TemporaryDirectory() as d:
            _, tasks=manifest(d,count=2)
            root=Path(d)/"run"
            store=RunStore(root)
            a,b=tasks["1"],tasks["2"]
            sa,sb=a.solutions[0],b.solutions[0]
            store.append(a,sa,"x",dict(status="candidate"),strategy="first")
            store.append(b,sb,"x",dict(status="passed"),strategy="other")
            store.append(a,sa,"x",dict(status="invalid"),strategy="recheck")
            for obj in (store,RunStore(root)):
                self.assertEqual([r["status"] for r in obj.records_for(a,sa)],["candidate","invalid"])
                self.assertEqual([r["status"] for r in obj.records_for(a,sa,latest_only=True)],["invalid"])
                self.assertEqual([r["status"] for r in obj.records_for(b,sb)],["passed"])

    def test_report_distinguishes_raw_disagreement_and_superseded_evidence(self):
        from agent.contest import summarize
        with TemporaryDirectory() as d:
            _, tasks = manifest(d,count=2)
            store=RunStore(Path(d)/"run")
            task=tasks["1"]
            solution=task.solutions[0]
            store.append(task,solution,"old",dict(status="candidate",verdict="WA",
                evidence={"validity":"provisional_validator","reproduced":True}),strategy="fixture")
            self.assertEqual(summarize(tasks,store)["provisional_only"],1)
            store.append(task,solution,"old",dict(status="invalid"),strategy="recheck")
            store.append(task,solution,"new",dict(status="candidate",
                evidence={"validity":"provisional_validator","output_disagreement":True}),strategy="fixture")
            report=summarize(tasks,store)
            self.assertEqual(report["provisional_only"],0)
            self.assertEqual(report["disagreement_only"],1)
            self.assertEqual(report["no_evidence"],1)
            self.assertEqual(report["solutions"]["1-1"]["output_disagreements"],1)
            self.assertEqual(report["verified"],0)

    def test_empty_row_and_unknown_comparison(self):
        with TemporaryDirectory() as d:
            _,tasks=manifest(d)
            task=tasks["1"]
            generated={"validator":{"language":"python","code":"validator"}}
            def run(src,stdin,**kwargs):
                return {"status":"OK","stdout":{"validator":"VALID","reference":"","solution":"0\n"}[src["code"]]}
            with patch("evaluation.external.execute",side_effect=run) as execute:
                bad=check_external(task,task.solutions[0],"0\n",generated,closed=True)
                self.assertEqual(bad["evidence"]["validity"],"provisional_invalid")
                execute.assert_not_called()
                boundary=empty_sequence_boundary(task.statement)
                self.assertEqual(boundary,"0\n\n")
                diff=check_external(task,task.solutions[0],boundary,{},closed=True)
                self.assertEqual(diff["status"],"candidate")
                self.assertTrue(diff["evidence"]["output_disagreement"])
                self.assertIsNone(diff.get("verdict"))
                known=check_external(task,task.solutions[0],boundary,dict(generated,comparison="tokens"),closed=True)
                self.assertEqual((known["status"],known["verdict"]),("candidate","WA"))
                self.assertTrue(known["evidence"]["reproduced"])

    def test_closed_setup_repairs_rejected_input_validator_once(self):
        with TemporaryDirectory() as directory:
            path, tasks = manifest(directory, comparison="tokens")
            task, root = tasks["1"], Path(directory)/"run"
            cfg = bench.config_for(tasks, ["1"], path, True, closed_contest=True,
                                   rag=False, random_tests=0, setup_rounds=2)
            messages = []
            def request(prompt, **options):
                messages.append(json.loads(prompt[1]["content"]))
                token = "NO" if len(messages)==1 else "VALID"
                content = json.dumps({"validator":f"print('{token}')"})
                choice = SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=content))
                return SimpleNamespace(choices=[choice], usage=SimpleNamespace(prompt_tokens=50,completion_tokens=15))
            def execute(src, stdin, **options):
                return {"status":"OK", "stdout":"VALID" if src["code"]=="print('VALID')" else "NO"}
            with patch("evaluation.external.execute", side_effect=execute):
                bench.setup(root, task, cfg, bench.read_state(root,"1"), Quota(Path(directory)/"quota.json"),
                            request, time.monotonic()+100, lambda _:None)
            self.assertEqual(len(messages), 2)
            feedback=messages[1]["previous_feedback"]["next_action"]
            self.assertIn("example 1", feedback)
            self.assertIn("validator printed 'NO'", feedback)
            session=bench.session_for(root,task,"1-1",cfg,"manual",time.monotonic()+30)
            self.assertEqual(session.generated["validator"]["code"], "print('VALID')")

    def test_can_install_comparison_without_a_validator(self):
        with TemporaryDirectory() as d:
            _,tasks=manifest(d)
            task=tasks["1"]
            session=ExternalSession(Path(d)/"run","1-1",task=task)
            session.closed_contest=True
            with patch("evaluation.external.execute",return_value={"status":"OK","stdout":"1\n"}):
                result=session._install({"comparison":"tokens"})
            self.assertEqual(result["status"],"judge_installed")
            self.assertEqual(result["sample_check"]["checks"],
                             [{"sample":1,"script":"comparison","passed":True}])

    def test_failing_validator_does_not_discard_usable_comparison(self):
        with TemporaryDirectory() as d:
            _,tasks=manifest(d)
            session=ExternalSession(Path(d)/"run","1-1",task=tasks["1"])
            session.closed_contest=True
            def run(src,stdin,**kwargs):
                return {"status":"OK","stdout":"1\n" if src["code"]=="reference" else "INVALID"}
            with patch("evaluation.external.execute",side_effect=run):
                result=session._install({"validator":"print('INVALID')","comparison":"tokens"})
            self.assertEqual(result["status"],"judge_installed")
            self.assertEqual(result["installed"],["comparison"])
            self.assertEqual(result["rejected"],["validator"])

    def test_shared_setup_has_budget_after_free_pass_and_keeps_validator(self):
        with TemporaryDirectory() as d:
            path,tasks=manifest(d)
            task=tasks["1"]
            root=Path(d)/"run"
            cfg=bench.config_for(tasks,["1"],path,True,closed_contest=True,rag=False,
                                 auto_seconds=1,random_tests=0)
            deadline=time.monotonic()+30
            auto=bench.session_for(root,task,"1-1",cfg,"manual",deadline)
            auto.state["active_s"]=1.5
            auto.save()
            content=json.dumps({"comparison":"invalid-enum","validator":"print('VALID')"})
            choice=SimpleNamespace(finish_reason="stop",message=SimpleNamespace(content=content))
            response=SimpleNamespace(usage=None,choices=[choice])
            with patch("evaluation.external.execute",return_value={"status":"OK","stdout":"VALID"}):
                status=bench.setup(root,task,cfg,bench.read_state(root,"1"),Quota(Path(d)/"quota.json"),
                                  lambda *args,**kwargs:response,deadline,lambda _:None)
            self.assertEqual(status,"ok")
            session=bench.session_for(root,task,"1-1",cfg,"manual",deadline)
            self.assertIn("validator",session.generated)
            self.assertNotIn("comparison",session.generated)

    def test_identical_job_does_not_block_main(self):
        with TemporaryDirectory() as d:
            _,tasks=manifest(d)
            task=tasks["1"]
            store=RunStore(Path(d)/"run")
            session=ExternalSession(store.root,"1-1",task=task,store=store)
            session.closed_contest=True
            entered,release=Event(),Event()
            def hold():
                with store.input_guard(task,"0\n\n"):
                    entered.set()
                    release.wait(4)
            thread=Thread(target=hold)
            thread.start()
            try:
                self.assertTrue(entered.wait(2))
                result=session._check("0\n\n","try_test")
                self.assertTrue(result["in_flight"])
                self.assertFalse(release.is_set())
                self.assertEqual(len(store.records),0)
            finally:
                release.set()
                thread.join()

    def test_judge_only_setup_accepts_real_response_with_boolean_generator(self):
        from agent.setup_protocol import parse_setup
        reply=json.dumps({"generator":False,"validator":"print('VALID')","comparison":"tokens"})
        self.assertEqual(parse_setup(reply,judge_fields={"validator","comparison"}),
                         {"validator":"print('VALID')","comparison":"tokens"})
        self.assertEqual(parse_setup('{"validator":"valid code","checker":false}',
                                     judge_fields={"validator","checker"}), {"validator":"valid code"})
        with self.assertRaises(ValueError):
            parse_setup(reply)

    def test_shared_triage_defers_to_targeted_when_input_reservation_cannot_fit(self):
        from agent.triage import run
        with TemporaryDirectory() as directory:
            path, _ = manifest(directory)
            data=json.loads(path.read_text())
            solutions=data["problems"][0]["solutions"]
            solutions.append(dict(solutions[0],id="1-2"))
            path.write_text(json.dumps(data))
            tasks=load_manifest(path,True)
            root=Path(directory)/"run"
            cfg=bench.config_for(tasks,list(tasks),path,True,closed_contest=True,
                                 rag=False,run_input_budget=1,run_output_budget=1000)
            quota=Quota(Path(directory)/"quota.json",
                        run_budget=(bench.scope_root(root),1,1000))
            state=bench.read_state(root,"1")
            result=run(root,tasks["1"],cfg,state,quota,
                       lambda *a,**k: self.fail("unexpected API call"),
                       time.monotonic()+60,lambda _:None)
            self.assertEqual(result,"ok")
            self.assertEqual(state["triage"]["reason"],"shared_prompt_budget")

    def test_scheduler_resumes_after_provider_429(self):
        with TemporaryDirectory() as directory:
            path,tasks=manifest(directory)
            root=Path(directory)/"run"
            cfg=bench.config_for(tasks,list(tasks),path,True,closed_contest=True,
                                 rag=False,first_rounds=1,max_rounds=1)
            calls=[]
            class Limited(Exception):
                status_code=429
                response=SimpleNamespace(headers={"Retry-After":"0.05"})
            def chat(*args,**kwargs):
                calls.append(time.monotonic())
                if len(calls)==1:
                    raise Limited()
                return "ok"
            def process(root,task,cfg,quota,request,deadline,notify,**options):
                if options.get("auto_prepass"):
                    return "prepass_complete"
                try:
                    request([])
                except Limited:
                    return "api_error"
                return "complete"
            with patch.object(bench,"process_task",process),patch.object(
                    bench,"make_report",side_effect=lambda root,tasks,cfg,q,stop:stop):
                result=bench.execute(root,tasks,cfg,Quota(Path(directory)/"quota.json"),
                                     chat=chat,wall_seconds=10,notify=lambda _:None)
            self.assertEqual(result,"complete")
            self.assertEqual(len(calls),2)
            self.assertGreaterEqual(calls[1]-calls[0],0.05)

    def test_main_starts_next_task_with_cpu_and_model_in_flight(self):
        with TemporaryDirectory() as d:
            path,tasks=manifest(d,count=2)
            root=Path(d)/"run"
            cfg=bench.config_for(tasks,list(tasks),path,True,closed_contest=True,
                                 rag=False,checker_workers=2,background_llm_percent=25,
                                 first_rounds=1,max_rounds=1,finalize_seconds=1)
            cpu_ready,model_ready,release,next_task=Event(),Event(),Event(),Event()
            calls=[]
            def step(ctx):
                if ctx.task.id=="1":
                    cpu_ready.set()
                    release.wait(5)
                return False
            def chat(*args,**kw):
                model_ready.set()
                release.wait(5)
                raise RuntimeError("simulated network error")
            def process(root,task,cfg,quota,request,deadline,notify,**options):
                phase="free" if options.get("auto_prepass") else "paid"
                calls.append((phase,task.id))
                if phase=="free":
                    return "prepass_complete"
                if task.id=="1":
                    self.assertTrue(cpu_ready.wait(3))
                    self.assertTrue(model_ready.wait(3))
                else:
                    self.assertFalse(release.is_set())
                    next_task.set()
                    release.set()
                state=bench.read_state(root,task.id)
                state.update(stage="done",finished=True)
                bench.save_state(root,task.id,state)
                return "complete"
            try:
                with patch.object(ParallelTask,"safe_step",step),patch.object(bench,"process_task",process),patch.object(
                        bench,"make_report",side_effect=lambda root,tasks,cfg,q,stop:stop):
                    q=Quota(Path(d)/"quota.json")
                    result=bench.execute(root,tasks,cfg,q,wall_seconds=65,chat=chat,notify=lambda _:None)
                self.assertEqual(result,"complete")
                self.assertTrue(next_task.is_set())
                self.assertEqual(calls,[("free","1"),("free","2"),("paid","1"),("paid","2")])
                self.assertGreaterEqual(q.scoped_summary(bench.scope_root(root)+":background")["requests"],1)
            finally:
                release.set()

    def test_closed_worker_can_test_without_a_validator_and_record_evidence(self):
        with TemporaryDirectory() as d:
            path,tasks=manifest(d,comparison="tokens")
            task=tasks["1"]
            root=Path(d)/"run"
            cfg=bench.config_for(tasks,list(tasks),path,True,closed_contest=True,rag=False,
                                 checker_workers=2,background_tests=4)
            cfg.update(parallel_search=True,structural_search=True)
            ctx=ParallelTask(root,task,cfg,Quota(Path(d)/"quota.json"),lambda _:None)
            ctx.deadline=time.monotonic()+90
            ctx.cancel=Event()
            ctx._stress_owner=True
            def run(src,stdin,**kwargs):
                return {"status":"OK","stdout":"0\n" if src["code"]=="solution" else ""}
            with patch("evaluation.external.execute",side_effect=run):
                self.assertIsNotNone(background.runner_for(ctx))
                self.assertTrue(ctx.step())
            self.assertEqual(ctx.state["attempted"],1)
            pending=review_rows(ctx.store,task,task.solutions[0])
            self.assertEqual(pending[0]["verdict"],"WA")
            self.assertEqual(ctx.store.read_input("1",pending[0]["input_hash"]),"0\n\n")
            self.assertFalse(bench.solved_or_candidate(ctx.store,task,task.solutions[0],cfg))

    def test_unknown_input_yield_is_distinct_from_rejection(self):
        p={}
        for _ in range(4):
            record(p,{"unknown":4},4,.1)
        self.assertIsNone(contest_stop(p))
        for _ in range(3):
            record(p,{"duplicate":4},4,.05)
        self.assertEqual(contest_stop(p),"duplicate_only")
