"""Shared, persistent tool session for manual and Qwen agents.

Only trusted evaluation code runs on the host. Candidate code and generated
Python run through the existing Docker sandbox, never through exec/eval here.
"""
import json
import os
import re
import time
from pathlib import Path

import sandbox
import anti_hash
from coverage_engine import CoverageTracker, collect
import retrieval
from .feedback import (ARTIFACT_TOOLS, ARTIFACT_MAX, PAGE_MAX, HISTORY_MAX,
                       compact_result, compact_attempt, serialized, size)
from .check_feedback import annotate, summarize
from evaluation.dataset import load_task, digest
from evaluation.benchmark import check_group
from evaluation.storage import RunStore, atomic_bytes, short, SCORING

MAX_BATCH = 64
MAX_INPUT = 4_000_000
MAX_GENERATOR = 24_000
MAX_FEEDBACK = 9000
MAX_AUTO_REPLAYS = 2
MAX_AUTO_REPLAY_CASES = 8
REUSE_TOOL = ('Run the latest accepted generator (or initial installed generator if none); optionally select either by generator_id. '
              'in Docker: {"seed":1,"count":8,"size":16,"generator_id":"sha256","stop_on_hit":false}. '
              'size is optional and requires an explicit generate(seed,count,size=None) parameter. '
              'Optional mode selects a declared generator profile; choose legal task sizes. All new inputs go through validator/judge.')

TOOLS = {
    "try_test": 'Check one input, {"stdin":"..."} or {"input_id":"sha256"}.',
    "try_tests": 'Check a batch, {"inputs":[{"stdin":"..."},{"input_id":"..."}], "stop_on_hit":true}. Max 64.',
    "generate_and_test": 'Run isolated Python generate(seed,count) returning 1..count complete stdin strings, one entire input per element (not separate header/lines). Legacy stdout JSON supported. {"code":"...","seed":0,"count":32,"stop_on_hit":true,"templates":true}. Max 64. Optional size/mode for generate(seed,count,size=None,mode="random"); profiles is a list of at most 8 objects with mode (exhaustive/random/boundary/structured/stress) and/or legal integer size for background search. replay_sizes (at most two legal sizes, null for seed-only replay) requests bounded free reuse after a fully accepted batch. stress is preloaded by default (templates=false disables it); use stress_help for exact signatures. Serialize task constraints; no files/network.',
    "stress_help": 'Compact stress library reference: {"category":"arrays"}; categories arrays, graphs, strings, grids, numbers, queries, geometry, exhaustive, all. No execution or judge tests.',
    "run_solution": 'Run target without comparison, {"stdin":"..."} or {"input_id":"..."}.',
    "get_coverage": 'Collect target coverage on up to 8 valid inputs, {"inputs":[{"input_id":"..."}]}. Advisory, not judge.',
    "rag_replay": 'Replay genuine retrieved historical countertests with the current judge. {"limit":12,"method":"adapted"}; methods direct/adapted/mutated. External tasks need an installed/supplied validator and examples. No model calls.',
    "search_examples": 'Retrieve historical similar tasks, {}. Only suggestions; adapt inputs.',
    "neighbor_search": 'Search nearby valid numeric and structured inputs based on previous passed tests; {"limit":24}. Trusted local validator only.',
    "history": 'Recent structured tool results, {"limit":6,"offset":0}. Pages exclude history/artifact reads; use next_offset for older entries.',
    "get_artifact": 'Read a bounded JSON text page of a prior tool result in this session, {"artifact_id":"sha256","offset":0}. Follow next_offset until null; concatenate content before parsing JSON.',
    "budget": 'Remaining calls, tests and active time, {}.',
    "diagnose": 'Advisory isolated runtime diagnostics on 1..3 valid inputs: {"inputs":[{"stdin":"..."} or {"input_id":"..."}],"profile":"auto"}. C++ profiles auto/ubsan/asan; Python auto/python_dev. Reports suspicious lines, never a judge verdict. Recheck with try_test.',
    "analyze_source": 'Python only: isolated AST analysis of the target, {}. Static hints are hypotheses, never proof of a bug.',
}

class ToolInputError(ValueError):
    pass


def dump(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"))


def trace_append(path, value):
    with path.open("a",encoding="utf-8") as file:
        file.write(dump({"at":time.time(),**value})+"\n")
        file.flush()
        import os
        os.fsync(file.fileno())


def bounded(value,limit=MAX_FEEDBACK):
    if len(dump(value)) <= limit:
        return value
    return {"status":value.get("status","ok"),"truncated":True,
            "preview":dump(value)[:limit-400]}


class Session:
    def __init__(self,run_dir,solution_id,*,mode="manual",max_tests=96,max_calls=32,
                 max_time=240,share=True,task=None,store=None,role=None):
        if not re.fullmatch(r"[1-9][0-9]{0,5}-[1-9][0-9]{0,5}",solution_id):
            raise ValueError("invalid solution ID")
        if mode not in ("manual","qwen"):
            raise ValueError("invalid mode")
        if not (1<=max_tests<=10000 and 1<=max_calls<=1000 and 1<=max_time<=3600):
            raise ValueError("bad session limits")
        self.task = task if task is not None else load_task(solution_id.split("-")[0])
        self.tools = dict(TOOLS)
        if self.task.agent_problem(solution_id)["language"] not in ("python", "py", "python3"):
            self.tools.pop("analyze_source", None)
        if not callable(self.task.judge.get("validator")):
            self.tools.pop("neighbor_search",None)
        self.problem = self.task.agent_problem(solution_id)
        detected=anti_hash.detect(self.problem["code"],self.problem.get("statement",""))
        self.math_hints=[{k:h[k] for k in ("id","hint","tool")} for h in detected[:4]]
        relevant={h["tool"] for h in self.math_hints if h["tool"]}
        # Do not silently drop relevant new tools when several old signals match.
        extensions={"math_operation","hashmap_attack","hash_preimage"}
        relevant.update(h["tool"] for h in detected if h["tool"] in extensions)
        if "find_hash_collision" in relevant:
            relevant.add("find_double_hash_collision")
        self.tools.update({name:anti_hash.TOOLS[name] for name in sorted(relevant)})
        self.solution = next(s for s in self.task.solutions if s["id"]==solution_id)
        self.id = solution_id
        self.mode = mode
        if role not in (None,"quick","stress","setup"):
            raise ValueError("invalid session role")
        self.role=role
        self.store = store if store is not None else RunStore(run_dir)
        if self.store.root.resolve()!=Path(run_dir).resolve():
            raise ValueError("shared store directory mismatch")
        folder = self.store.root/"sessions"/mode/solution_id
        if role:
            folder=folder/"roles"/role
        folder.mkdir(parents=True,exist_ok=True)
        self.state_path = folder/"state.json"
        self.trace_path = folder/"trace.jsonl"
        config = dict(fingerprint=self.task.fingerprint(self.solution),mode=mode,
                      share=share,max_tests=max_tests,max_calls=max_calls,max_time=max_time)
        if role:
            config["role"]=role
        if self.state_path.exists():
            self.state = json.loads(self.state_path.read_text(encoding="utf-8"))
            if self.state["config"] != config:
                raise ValueError("session config/source changed; choose new run directory")
        else:
            self.state = dict(config=config,calls=0,tests=0,active_s=0.0,rounds=0,
                              coverage=[],finished=False)
            self.save()
        # The same stress_test adapter can reuse the most recent accepted source
        # on this task, with no tool/path access to other tasks.
        if self._saved_generator():
            self.tools["stress_test"]=REUSE_TOOL

    def _generator_slot(self):
        if self.state["config"]["share"]:
            return self.store.root/"tasks"/self.task.id/"reusable-generator"
        return self.state_path.parent/"reusable-generator"

    def _saved_generator(self):
        try:
            slot=self._generator_slot()
            meta=json.loads(slot.with_suffix(".json").read_text(encoding="utf-8"))
            source=slot.with_suffix(".py").read_text(encoding="utf-8")
            if (meta["task_hash"]!=self.task.judge_hash or
                meta["sha256"]!=digest(source) or not 1<=len(source)<=MAX_GENERATOR or
                type(meta["templates"]) is not bool or
                type(meta["seed"]) is not int or not 0<=meta["seed"]<2**31 or
                (meta["size"] is not None and (type(meta["size"]) is not int or not 1<=meta["size"]<=1000000)) or
                type(meta["checked_valid"]) is not int or not 1<=meta["checked_valid"]<=MAX_BATCH):
                return None
            return meta,source
        except (OSError,ValueError,TypeError,KeyError):
            return None

    def _remember_generator(self,code,info,result,templates,seed,size,replay_sizes,profiles=None,mode=None):
        counts=result["counts"]
        # Retain only a fully processed unique batch with established validity.
        # Duplicates in emitted output are harmless, cached checks aren't fresh
        # validation. Reject partial/unknown/invalid batches.
        if (not counts["valid"] or counts["invalid"] or counts["unknown"] or
            result["unprocessed_unique"] or counts["valid"]!=result["checked"]):
            return
        source=info.get("normalized_source",code)
        if not isinstance(source,str) or not 1<=len(source)<=MAX_GENERATOR:
            return
        meta={"sha256":digest(source),"task_hash":self.task.judge_hash,
              "templates":templates,"seed":seed,"size":size,
              "judge_revision":self.state.get("judge_revision"),
              "checked_valid":counts["valid"],"supported_profiles":info.get("supported_profiles")}
        supported=info.get("supported_profiles")
        if supported is not None:
            profiles=[p for p in (profiles or []) if not (set(p)-set(supported))]
            replay_sizes=[x for x in replay_sizes if x is None or "size" in supported]
        if getattr(self,"_rag_source",None):
            meta["rag_source_id"]=self._rag_source["source_id"]
        if getattr(self,"adaptive_enabled",False):
            plan=self.state.get("last_test_plan",{})
            meta["author"]={"role":getattr(self,"role",None) or "main","solution":self.id,
                            "round":self.state.get("rounds",0),
                            "family":str(plan.get("test_family") or self.state.get("last_hypothesis",""))[:160]}
        if profiles:
            meta["profiles"]=profiles
        if mode is not None:
            meta["mode"]=mode
        slot=self._generator_slot()
        atomic_bytes(slot.with_suffix(".py"),source.encode("utf-8"))
        atomic_bytes(slot.with_suffix(".json"),dump(meta).encode("utf-8"))
        self.tools["stress_test"]=REUSE_TOOL
        result["reusable_generator"]={k:meta[k] for k in ("sha256","seed","size","checked_valid","supported_profiles")}
        if replay_sizes and not getattr(self,"adaptive_enabled",False):
            self.state["generator_replay"]={"sha256":meta["sha256"],"seed":seed,
                "sizes":list(replay_sizes),"size":size,"count":min(MAX_AUTO_REPLAY_CASES,result["checked"]),
                "judge_revision":meta["judge_revision"]}
        else:
            self.state.pop("generator_replay",None)
        self.save()

    def replay_generator(self,runner=None):
        """One bounded, opt-in replay via the normal tool, before another API call."""
        if getattr(self,"adaptive_enabled",False):
            return None
        runner=self if runner is None else runner
        if runner is not self and (not self.state["config"]["share"] or
                runner.store.root!=self.store.root or runner.task.id!=self.task.id or
                runner.task.judge_hash!=self.task.judge_hash):
            return None
        queue=self.state.get("generator_replay")
        if not queue or not queue["sizes"] or self.state.get("generator_auto_replays",0)>=MAX_AUTO_REPLAYS:
            return None
        if not runner.available() or runner.solved or (getattr(runner,"skip_candidates",False) and
                getattr(runner,"has_candidate",False)):
            return None
        if (runner.budget()["active_seconds_left"]<8 or
            getattr(runner,"hard_deadline",float("inf"))-time.monotonic()<8):
            return None
        saved=runner._saved_generator()
        if (not saved or saved[0]["sha256"]!=queue["sha256"] or
                queue["judge_revision"]!=runner.state.get("judge_revision")):
            self.state.pop("generator_replay",None)
            self.save()
            return None
        size=queue["sizes"].pop(0)
        if size is not None:
            queue["size"]=size
        size=queue.get("size")
        queue["seed"]=(queue["seed"]+1)%(2**31)
        self.state["generator_auto_replays"]=self.state.get("generator_auto_replays",0)+1
        self.save()
        args={"generator_id":queue["sha256"],"seed":queue["seed"],
              "count":min(queue["count"],runner.budget()["tests_left"]),"stop_on_hit":False}
        if size is not None:
            args["size"]=size
        result=runner.call("stress_test",args,origin="auto")
        counts=result.get("counts",{})
        if result["status"]!="checked" or counts.get("invalid") or counts.get("unknown") or not counts.get("valid"):
            # Don't repeatedly run a broken, stale, or duplicate-only generator.
            self.state.pop("generator_replay",None)
            self.save()
        return result

    def save(self):
        atomic_bytes(self.state_path,(dump(self.state)+"\n").encode("utf-8"))

    @property
    def solved(self):
        return bool(self.store.verified(self.task,self.solution))

    def budget(self):
        cfg=self.state["config"]
        return {"calls_left":max(0,cfg["max_calls"]-self.state["calls"]),
                "tests_left":max(0,cfg["max_tests"]-self.state["tests"]),
                "active_seconds_left":round(max(0,cfg["max_time"]-self.state["active_s"]),3),
                "rounds":self.state["rounds"],"target_solved":self.solved}

    def available(self):
        b=self.budget()
        return b["calls_left"]>0 and b["tests_left"]>0 and b["active_seconds_left"]>0

    def trace(self,limit=6,*,exclude=()):
        if not self.trace_path.exists():
            return []
        from collections import deque
        with self.trace_path.open(encoding="utf-8") as file:
            if not exclude:
                return [json.loads(line) for line in deque(file,maxlen=limit) if line.strip()]
            return list(deque((r for r in (json.loads(line) for line in file if line.strip())
                               if r["tool"] not in exclude), maxlen=limit))

    def _artifact(self, tool, result):
        # Only already model-visible tool outputs; no judge/source files or paths.
        if tool not in ARTIFACT_TOOLS:
            return None
        raw=serialized(result).encode("ascii")
        if len(raw)>ARTIFACT_MAX:
            return None
        key=digest(raw)
        path=self.state_path.parent/"feedback-artifacts"/(key+".json")
        if not path.exists():
            atomic_bytes(path,raw)
        return {"artifact_id":key,"total_chars":len(raw)}

    def _get_artifact(self,args):
        if set(args)-{"artifact_id","offset"}:
            raise ToolInputError("unknown artifact arguments")
        key=args.get("artifact_id")
        offset=args.get("offset",0)
        if not isinstance(key,str) or not re.fullmatch(r"[a-f0-9]{64}",key):
            raise ToolInputError("invalid artifact ID")
        if type(offset) is not int or not 0<=offset<=ARTIFACT_MAX:
            raise ToolInputError("invalid artifact offset")
        path=self.state_path.parent/"feedback-artifacts"/(key+".json")
        try:
            with path.open("rb") as f:
                raw=f.read(ARTIFACT_MAX+1)
            if len(raw)>ARTIFACT_MAX or digest(raw)!=key:
                raise ValueError("invalid artifact")
            content=raw.decode("ascii")
        except (OSError,ValueError):
            return {"status":"unavailable","reason":"unknown or corrupted session artifact"}
        if offset>len(content):
            raise ToolInputError("offset exceeds artifact size")
        # Bound encoded JSON size too (quotes/backslashes can expand).
        end=min(len(content),offset+PAGE_MAX)
        return {"status":"ok","artifact_id":key,"offset":offset,
                "next_offset":end if end<len(content) else None,"total_chars":len(content),
                "content":content[offset:end]}

    def _input(self,item):
        if not isinstance(item,dict) or set(item) not in ({"stdin"},{"input_id"}):
            raise ToolInputError("provide exactly one stdin or input_id")
        if "input_id" in item:
            if not isinstance(item["input_id"],str):
                raise ToolInputError("invalid input ID")
            try:
                return self.store.read_input(self.task.id,item["input_id"])
            except (OSError,ValueError):
                raise ToolInputError("unknown or corrupted input ID") from None
        value=item["stdin"]
        if not isinstance(value,str):
            raise ToolInputError("stdin must be a string")
        try:
            if len(value.encode("utf-8"))>MAX_INPUT:
                raise ToolInputError("input too large")
        except UnicodeError:
            raise ToolInputError("invalid UTF-8 input") from None
        return value

    def _consume_test(self):
        if self.budget()["tests_left"]<=0:
            raise ToolInputError("test budget exhausted")
        self.state["tests"]+=1
        self.save()

    def check_strategy(self,strategy):
        suffix=":rag_llm" if getattr(self,"_rag_source",None) else ""
        if hasattr(self,"benchmark_stage"):
            return getattr(self,"call_origin","auto")+":"+self.benchmark_stage+":"+strategy+suffix
        return self.mode+":"+strategy+suffix

    def _check(self,stdin,strategy):
        with self.store.input_guard(self.task,stdin):
            return self._check_locked(stdin,strategy)

    def _check_locked(self,stdin,strategy):
        previous=self.store.lookup(self.task,self.solution,stdin)
        if previous is not None and previous["status"] in ("passed","invalid"):
            return annotate({"status":"duplicate","previous_status":previous["status"],
                    "input_id":digest(stdin),"input_preview":short(stdin,350),
                    "reason":"already checked; generate a different input",
                    "verified_solutions":{}},previous,stdin,local=True,
                    validator_present=callable(self.task.judge.get("validator")))
        self._consume_test()
        rows=check_group(self.task,stdin,self.store,
                         solution_id=None if self.state["config"]["share"] else self.id,
                         strategy=self.check_strategy(strategy),
                         unsolved_only=getattr(self,"skip_solved",False))
        target=rows[self.id]
        verdicts={sid:r.get("verdict") for sid,r in rows.items()
                  if r["status"]=="verified"}
        return annotate({"status":target["status"],"verdict":target.get("verdict"),
                "input_id":target.get("input_hash") or digest(stdin),
                "input_preview":short(stdin,350),
                "actual":short(target.get("actual"),700),
                "expected":short(target.get("expected"),700),
                "cpu_s":target.get("execution",{}).get("cpu_s"),
                "memory_mb":target.get("execution",{}).get("memory_mb"),
                "group_cpu_s":max((r.get("execution",{}).get("cpu_s") or 0 for r in rows.values()),default=0),
                "group_memory_mb":max((r.get("execution",{}).get("memory_mb") or 0 for r in rows.values()),default=0),
                "stderr":short(target.get("execution",{}).get("stderr"),400),
                "reason":target.get("reason"),
                "verified_solutions":verdicts},target,stdin,local=True,
                    validator_present=callable(self.task.judge.get("validator")))

    def _batch(self,inputs,stop,strategy,start,*,generation=None):
        if not isinstance(inputs,list) or not 1<=len(inputs)<=MAX_BATCH:
            raise ToolInputError("expected 1..64 inputs")
        if type(stop) is not bool:
            raise ToolInputError("stop_on_hit must be boolean")
        # Validate shapes before running a partial batch.
        texts=[self._input(i) for i in inputs]
        results=[]
        seen=set()
        cfg=self.state["config"]
        for stdin in texts:
            if self.budget()["tests_left"]<=0 or time.monotonic()>=getattr(self,"hard_deadline",float("inf")) or (
                self.state["active_s"]+time.monotonic()-start>=cfg["max_time"]):
                break
            key=digest(stdin)
            if key in seen:
                continue
            seen.add(key)
            if getattr(self,"_rag_source",None):
                from .rag_guidance import provenance
                provenance(self,stdin,strategy)
            result=self._check(stdin,strategy)
            if result["status"]=="deferred":
                break
            results.append(result)
            # A background batch is resumable. If its runner is now solved,
            # leave the suffix for a fresh unsolved runner rather than recording
            # already_solved/unknown results against the closed target.
            background=getattr(self,"benchmark_stage","").startswith("background:")
            if (stop or background) and result["status"]=="verified" and result["verdict"] in SCORING:
                break
        hits=[r for r in results if r["verified_solutions"]]
        candidates=[r for r in results if r["status"]=="candidate" and r.get("verdict") in SCORING]
        # Always show a target failure before sibling-only hits, even if it
        # occurred at the end of a long batch.
        hits.sort(key=lambda r: (r["status"]!="verified" or r["verdict"] not in SCORING,
                                 -len(r["verified_solutions"])))
        # Do not let numerous invalid samples crowd out hits or duplicate the
        # single dedicated rejection example.
        disagreements=[r for r in results if (r.get("evidence") or {}).get("output_disagreement")]
        visible=hits[:3]+[r for r in candidates if "invalid_example" not in r][:2]+disagreements[:1]+[
            r for r in results if not r["verified_solutions"] and r not in candidates and r not in disagreements
            and "invalid_example" not in r][:2]
        unique=len(set(texts))
        requested=produced=len(texts)
        if generation is not None:
            def number(key,default):
                value=generation.get(key)
                return value if type(value) is int and 0<=value<=MAX_BATCH else default
            requested=number("requested",requested)
            unique=max(unique,number("unique",unique))
            produced=max(unique,number("produced",produced))
        timed=[r for r in results if r["status"] in ("passed","verified")
               and type(r.get("cpu_s")) in (int,float) and 0<=r["cpu_s"]<float("inf")]
        timing={}
        if timed:
            slowest=max(timed,key=lambda r:r["cpu_s"])
            timing={"timing":{"max_cpu_s":slowest["cpu_s"],"input_id":slowest["input_id"],
                              "time_limit_s":self.problem["time_limit_s"],"advisory":True,
                              "group_max_cpu_s":max((r.get("group_cpu_s",0) for r in timed),default=0),
                              "max_memory_mb":max((r.get("group_memory_mb",0) or r.get("memory_mb",0) or 0 for r in timed),default=0),
                              "memory_limit_mb":self.problem.get("memory_limit_mb",256)}}
        observations=[item for row in results for item in row.get("contest_observations",())]
        return {"status":"verified" if any(r["status"]=="verified" and
                    r["verdict"] in SCORING for r in results) else "checked",
                "checked":len(results),
                **summarize(results,requested=requested,produced=produced,unique=unique),
                **timing,**({"contest_observations":observations[:16]} if observations else {}),
                "hit_count":len(hits),"candidate_count":len(candidates),
                "all_verified_solutions":sorted({sid for r in hits for sid in r["verified_solutions"]}),
                "hits":[{"input_id":r["input_id"],"solutions":r["verified_solutions"]} for r in hits[:12]],
                "samples":visible}

    def _run_solution(self,stdin):
        self._consume_test()
        key=self.store.save_input(self.task.id,stdin)
        value=self.task.judge["validator"](stdin)
        if not value:
            from evaluation.validation_feedback import explicit_reason
            record={"status":"invalid","input_id":key,"validator_reason":explicit_reason(value)}
            return annotate(dict(record),record,stdin,local=True)
        r=sandbox.run(self.problem["code"],self.problem["language"],stdin,
                      timeout_s=self.problem["time_limit_s"],memory_mb=self.problem["memory_limit_mb"])
        return {"input_id":key,"status":r["status"],"stdout":short(r.get("stdout"),800),
                "stderr":short(r.get("stderr"),600),"cpu_s":r.get("cpu_s"),
                "exit_code":r.get("exit_code"),"timeout_kind":r.get("timeout_kind")}

    def _coverage(self,args):
        items=args.get("inputs")
        if not isinstance(items,list) or not 1<=len(items)<=8:
            raise ToolInputError("coverage requires 1..8 inputs")
        texts=[self._input(i) for i in items]
        if any(not self.task.judge["validator"](s) for s in texts):
            return {"status":"invalid","reason":"coverage requires valid inputs"}
        if any(len(s.encode("utf-8"))>1024*1024 for s in texts):
            return {"status":"unavailable","reason":"coverage input exceeds 1 MiB"}
        if len(texts)>self.budget()["tests_left"]:
            raise ToolInputError("test budget exhausted")
        if getattr(self,"smart_controller",False) and getattr(self,"hard_deadline",float("inf"))-time.monotonic()<min(120,35+9*len(texts))+2:
            return {"status":"unavailable","reason":"insufficient remaining time for coverage"}
        for _ in texts:
            self._consume_test()
        report=collect(self.problem["code"],self.problem["language"],texts)
        if report["status"]!="ok":
            return {"status":"unavailable","reason":report.get("reason")}
        tracker=CoverageTracker(self.problem["code"],self.problem["language"])
        for r in self.state["coverage"]:
            tracker.update(r)
        novel=[]
        for stdin,r in zip(texts,report["runs"]):
            key=self.store.save_input(self.task.id,stdin)
            new=tracker.update(r)
            novel.append(dict(input_id=key,**new))
            if r.get("status")=="observed":
                self.state["coverage"].append(r)
        self.save()
        return {"status":"ok","novelty":novel,"feedback":tracker.feedback(max_items=12)}

    def _neighbors(self,args,start):
        from .structured import mixed_neighbors
        validator=self.task.judge.get("validator")
        if not callable(validator):
            return {"status":"unavailable","reason":"trusted local validator required"}
        limit=args.get("limit",24)
        if type(limit) is not int or not 1<=limit<=64:
            raise ToolInputError("limit must be 1..64")
        fp=self.task.fingerprint(self.solution)
        seeds=[]
        for r in reversed(self.store.records):
            if r["solution_id"]!=self.id or r["fingerprint"]!=fp or r["status"]!="passed" or r["input_bytes"]>4096:
                continue
            text=self.store.read_input(self.task.id,r["input_hash"])
            if text not in seeds:
                seeds.append(text)
            if len(seeds)>=4:
                break
        result=[]
        for seed in seeds:
            remaining=min(limit-len(result),self.budget()["tests_left"]-len(result))
            if remaining<=0:
                break
            def accept(text):
                return text not in result and self.store.lookup(self.task,self.solution,text) is None and validator(text)
            result.extend(mixed_neighbors(seed,accept,remaining))
        if not result:
            return {"status":"unavailable","reason":"no new valid neighboring inputs"}
        return self._batch([{"stdin":s} for s in result],True,"neighbor_search",start)

    def _diagnose(self,args,start):
        from sandbox.diagnostics import diagnose
        if set(args)-{"inputs","profile"}:
            raise ToolInputError("unknown diagnostic arguments")
        inputs=args.get("inputs")
        if not isinstance(inputs,list) or not 1<=len(inputs)<=3:
            raise ToolInputError("diagnose requires 1..3 inputs")
        profile=args.get("profile","auto")
        language=self.problem["language"]
        allowed=("auto","python_dev") if language=="python" else ("auto","ubsan","asan")
        if profile not in allowed:
            raise ToolInputError("profile does not match the target language")
        texts=[self._input(item) for item in inputs]
        if any(len(text.encode("utf-8"))>65536 for text in texts):
            raise ToolInputError("diagnostic inputs must not exceed 64 KiB")
        reports=[]
        for text in texts:
            if not self.available() or time.monotonic()>=getattr(self,"hard_deadline",float("inf")):
                break
            if self.problem.get("judge_mode")=="external":
                valid=self._valid(text) in ("official_sample","trusted_validator","provisional_validator")
            else:
                valid=self.task.judge["validator"](text)
            if not valid:
                reports.append({"status":"unavailable","reason":"diagnostics require accepted valid input"})
                continue
            self._consume_test()
            key=self.store.save_input(self.task.id,text)
            report=diagnose(self.problem["code"],language,text,profile)
            reports.append(dict(report,input_id=key))
        return {"status":"ok","advisory":True,"reports":reports}

    def _dispatch(self,name,args,start):
        if name=="stress_help":
            from .stress_catalog import help_for
            if set(args)-{"category"}:
                raise ToolInputError("unknown stress_help arguments")
            try:
                return help_for(args.get("category","all"))
            except ValueError as exc:
                raise ToolInputError(str(exc)) from exc
        if name in anti_hash.TOOLS:
            if name not in self.tools:
                raise ToolInputError("math tool unavailable without a relevant source hint")
            return dict(anti_hash.tool_call(name,args),advisory=True,
                        next_action="Serialize these fragments into valid stdin and verify with try_test/try_tests.")
        if name=="diagnose":
            return self._diagnose(args,start)
        if name=="analyze_source":
            if args or self.problem["language"]!="python":
                raise ToolInputError("analyze_source expects Python and no arguments")
            from sandbox.diagnostics import inspect_python
            return inspect_python(self.problem["code"])
        if name=="stress_test" and ("stress_test" in self.tools or hasattr(self,"benchmark_generator")):
            from .generator import generate
            if set(args)-{"seed","count","stop_on_hit","size","mode","generator_id"}:
                raise ToolInputError("invalid stress_test arguments")
            count=args.get("count",32)
            if type(count) is not int or not 1<=count<=64:
                raise ToolInputError("count must be 1..64")
            saved=self._saved_generator()
            key=args.get("generator_id")
            templates=True
            installed=getattr(self,"benchmark_generator",None)
            installed_key=digest(installed) if installed is not None else None
            if saved and (key is None or key==saved[0]["sha256"]):
                meta,source=saved
                templates=meta["templates"]
                key=meta["sha256"]
            elif installed is not None and (key is None or key==installed_key):
                source=installed
                key=installed_key
            else:
                raise ToolInputError("unknown saved generator ID; omit generator_id to use the current generator")
            if time.monotonic()>=getattr(self,"hard_deadline",float("inf")):
                return {"status":"budget_exceeded","reason":"deadline reached before generation"}
            requested_size=args.get("size",saved[0]["size"] if saved and key==saved[0]["sha256"] else None)
            options={"size":requested_size} if requested_size is not None else {}
            requested_mode=args.get("mode",saved[0].get("mode") if saved and key==saved[0]["sha256"] else None)
            if requested_mode is not None:
                options["mode"]=requested_mode
            if (saved and key==saved[0]["sha256"] and saved[0].get("rag_source_id")
                    and getattr(self,"rag_guidance_enabled",False) and not getattr(self,"_rag_source",None)):
                from .rag_guidance import resolve
                self._rag_source=resolve(self,saved[0]["rag_source_id"])
            supported=(saved[0].get("supported_profiles") if saved and key==saved[0]["sha256"]
                       else getattr(self,"benchmark_generator_profiles",None))
            if supported is not None and set(options)-set(supported):
                raise ToolInputError("generator does not support requested size/mode; omit unsupported options or install a compatible generator")
            cases,info=generate(source,args.get("seed",0),count,templates=templates,**options)
            if cases is None:
                return info
            info=dict(info,requested=count)
            result=self._batch([{"stdin":s} for s in cases],args.get("stop_on_hit",True),"stress_test",start,generation=info)
            result["generation"]={k:v for k,v in info.items() if k!="normalized_source"}
            result["generator_id"]=key
            return result
        if name=="rag_replay":
            from .rag_replay import session_replay
            return session_replay(self,args,start)
        if name=="neighbor_search":
            return self._neighbors(args,start)
        if name=="try_test":
            result=self._check(self._input(args),name)
            result.update(summarize([result],requested=1,produced=1,unique=1))
            return result
        if name=="try_tests":
            if set(args)-{"inputs","stop_on_hit"}:
                raise ToolInputError("unknown arguments")
            if getattr(self,"local_gpu",False) and isinstance(args.get("inputs"),list) and len(args["inputs"])>3:
                raise ToolInputError("local GPU mode: at most three direct tests; submit a reusable generator for larger batches")
            return self._batch(args.get("inputs"),args.get("stop_on_hit",True),name,start)
        if name=="generate_and_test":
            from .generator import generate
            if set(args)-{"code","stop_on_hit","templates","seed","count","size","mode","profiles","replay_sizes"}:
                raise ToolInputError("unknown arguments")
            code=args.get("code")
            if not isinstance(code,str) or not code.strip():
                raise ToolInputError("generate_and_test requires actual Python code; to reuse a saved generator call stress_test instead")
            if len(code)>MAX_GENERATOR:
                raise ToolInputError("invalid generator source length")
            templates=args.get("templates",True)
            from .generator import profiles
            try:
                schedule=profiles(args.get("profiles"))
            except ValueError as exc:
                raise ToolInputError(str(exc)) from exc
            if type(templates) is not bool:
                raise ToolInputError("templates must be boolean")
            replay_sizes=args.get("replay_sizes",[])
            if (not isinstance(replay_sizes,list) or len(replay_sizes)>MAX_AUTO_REPLAYS or
                any(x is not None and (type(x) is not int or not 1<=x<=1000000) for x in replay_sizes)):
                raise ToolInputError("replay_sizes must contain at most two legal sizes or null")
            if time.monotonic()>=getattr(self,"hard_deadline",float("inf")):
                return {"status":"budget_exceeded","reason":"deadline reached before generation"}
            options={"size":args["size"]} if "size" in args else {}
            if "mode" in args:
                options["mode"]=args["mode"]
            if getattr(self,"defer_generation",False):
                seed=args.get("seed",0); count=args.get("count",64)
                if type(seed) is not int or not 0<=seed<=2**31-1 or type(count) is not int or not 1<=count<=64:
                    raise ToolInputError("invalid generator seed or count")
                try:
                    schedule=profiles((([options] if options else [])+schedule+
                                      [{"size":x} for x in replay_sizes if x is not None])[:8])
                except ValueError as exc:
                    raise ToolInputError(str(exc)) from exc
                proposal={"source":code,"templates":templates,"schedule":schedule,"seed":seed}
                callback=getattr(self,"background_submit",None)
                if callback is None or callback(proposal) is False:
                    return {"status":"generator_error","reason":"CPU generator queue unavailable or full"}
                return {"status":"queued","generator_id":digest(code),"checked":0,
                        "reason":"CPU workers will generate and independently validate inputs"}
            generated,info=generate(code,args.get("seed",0),args.get("count",64),templates=templates,**options)
            if generated is None:
                return info
            info=dict(info,requested=args.get("count",64))
            result=self._batch([{"stdin":s} for s in generated],args.get("stop_on_hit",True),name,start,generation=info)
            result["generation"]={k:v for k,v in info.items() if k!="normalized_source"}
            background_submit=getattr(self,"background_submit",None)
            if getattr(self,"adaptive_enabled",False) or background_submit:
                # Translate legacy explicit size requests into the same pool.
                # Preserve current profile and every distinct requested size,
                # ahead of optional profiles, under the existing eight cap.
                base={k:args[k] for k in ("mode","size") if k in args}
                specs=[base]
                replay_size=base.get("size")
                for requested in replay_sizes:
                    if requested is not None:replay_size=requested
                    spec={k:v for k,v in dict(base,size=replay_size).items() if v is not None}
                    if spec not in specs:specs.append(spec)
                for spec in schedule:
                    if spec not in specs:specs.append(spec)
                supported=info.get("supported_profiles")
                if supported is not None:
                    specs=[p for p in specs if not (set(p)-set(supported))]
                schedule=specs[:8] or [{}]
                replay_sizes=[]
            self._remember_generator(code,info,result,templates,args.get("seed",0),args.get("size"),replay_sizes,schedule,args.get("mode"))
            counts=result.get("counts",{})
            if ((getattr(self,"adaptive_enabled",False) and counts.get("valid"))
                    or (background_submit and (counts.get("valid") or counts.get("unknown")))):
                source=info.get("normalized_source",code)
                proposal={"source":source,"templates":templates,"schedule":schedule,
                          "seed":(args.get("seed",0)+max(1,args.get("count",64)))%(2**31)}
                if getattr(self,"_rag_source",None):
                    proposal["rag_source_id"]=self._rag_source["source_id"]
                # A partially valid batch may still be a promising new
                # family. Only the adaptive pool sees it; reusable-generator
                # trust and the ordinary judge remain unchanged.
                if background_submit:
                    background_submit(proposal)
                else:
                    pending=getattr(self,"background_proposals",[])
                    self.background_proposals=(pending+[proposal])[-3:]
            return result
        if name=="run_solution":
            return self._run_solution(self._input(args))
        if name=="get_coverage":
            return self._coverage(args)
        if name=="search_examples":
            if args:
                raise ToolInputError("no arguments expected")
            try:
                context=retrieval.search_examples(self.problem,max_result_chars=2500)
                return {"status":"ok" if context else "unavailable","context":context}
            except Exception as exc:
                return {"status":"unavailable","reason":type(exc).__name__}
        if name=="get_artifact":
            return self._get_artifact(args)
        if name=="history":
            if set(args)-{"limit","offset"}:
                raise ToolInputError("unknown history arguments")
            limit=args.get("limit",6)
            offset=args.get("offset",0)
            if type(limit) is not int or not 1<=limit<=10 or type(offset) is not int or not 0<=offset<=1000:
                raise ToolInputError("history limit 1..10, offset 0..1000")
            rows=list(reversed(self.trace(limit+offset+1,exclude=("history","get_artifact"))))[offset:]
            out={"status":"ok","history":[]}
            for row in rows[:limit]:
                entry=compact_attempt(row)
                if size(dict(out,history=out["history"]+[entry]))>HISTORY_MAX-100:
                    break
                out["history"].append(entry)
            n=len(out["history"])
            out["next_offset"]=offset+n if n and len(rows)>n else None
            return out
        if name=="budget":
            return {"status":"ok",**self.budget()}
        raise ToolInputError("unknown tool")

    def call(self,name,args,*,origin="manual"):
        if time.monotonic()>=getattr(self,"hard_deadline",float("inf")):
            return {"status":"budget_exceeded","reason":"deadline reached before tool execution",**self.budget()}
        if not self.available():
            return {"status":"budget_exceeded",**self.budget()}
        start=time.monotonic()
        self.state["calls"]+=1
        self.call_origin=origin
        self.save()
        quiet_background=origin=="auto" and getattr(self,"benchmark_stage","").startswith("background:")
        log=hasattr(self,"live_log") and not quiet_background
        if log:
            self.live_log(f"[{self.id}] {origin}:{name} starting")
        self._rag_source=None
        try:
            if not isinstance(name,str) or not isinstance(args,dict):
                raise ToolInputError("expected tool name and JSON object")
            dispatch_args=args
            if "rag_source_id" in args:
                if name not in ("try_tests","generate_and_test","stress_test"):
                    raise ToolInputError("rag_source_id is only supported for test batches and generators")
                from .rag_guidance import resolve
                self._rag_source=resolve(self,args["rag_source_id"])
                dispatch_args={k:v for k,v in args.items() if k!="rag_source_id"}
            result=self._dispatch(name,dispatch_args,start)
            if self._rag_source:
                result["rag_source_id"]=self._rag_source["source_id"]
        except (ToolInputError,UnicodeError) as exc:
            result={"status":"invalid_tool_call","reason":str(exc)}
        except Exception as exc:
            result={"status":"tool_error","reason":type(exc).__name__}
        finally:
            self._rag_source=None
            elapsed=time.monotonic()-start
            self.state["active_s"]+=elapsed
            self.save()
        # Model calls are bounded by the response protocol. Preserve the
        # exact argument object and complete tool result separately from
        # the compact history used by the next prompt.
        if origin=="model":
            trace_append(self.state_path.parent/"raw-tools.jsonl",{
                "tool":name,"origin":origin,"round":self.state["rounds"],
                "elapsed_s":round(elapsed,3),"args":args,"result":result})
        # Persist before any legacy transport truncation. Preserve the existing
        # direct-call contract for normal-size results.
        if name in ARTIFACT_TOOLS:
            projected=compact_result(name,result)
            if projected!=result:
                try:
                    artifact=self._artifact(name,result)
                except (OSError,ValueError):
                    artifact=None
                if artifact:
                    result=dict(result,artifact=artifact)
            if size(result)>MAX_FEEDBACK:
                result=compact_result(name,result)
        else:
            result=bounded(result)
        result["budget"]=self.budget()
        if log:
            detail={k:result[k] for k in ("status","verdict","checked","counts","reason","input_preview","all_verified_solutions","verified_solutions") if k in result}
            self.live_log(f"[{self.id}] {origin}:{name} -> {dump(detail)[:900]}")
        # Tool args are limited by the caller; only store previews for large
        # literals, exact inputs are already persisted in the corpus.
        trace_append(self.trace_path,{"tool":name,"origin":origin,
                                      "round":self.state["rounds"],"elapsed_s":round(time.monotonic()-start,3),
                                      "args":bounded(args,18000) if isinstance(args,dict) else None,
                                      "result":result})
        return result

    def context(self):
        return {"problem":self.problem,"tools":self.tools,"budget":self.budget(),"math_hints":self.math_hints,
                "recent":[{"tool":r["tool"],"result":r["result"]} for r in self.trace(3)]}
