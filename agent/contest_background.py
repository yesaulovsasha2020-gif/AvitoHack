"""Run-wide adaptive stress worker for external contest tasks."""
from itertools import cycle
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Thread
import time

from evaluation.storage import RunStore
from sandbox.runner import Sandbox, local_worker
from . import background
from .parallel import ParallelTask
from .session import trace_append


class ContestBackground:
    def __init__(self, root, tasks, cfg, quota, request, deadline, notify):
        self.root = Path(root)
        self.store = RunStore(root)
        self.request = request
        self.deadline = deadline
        self.notify = notify
        self.stop = Event()
        self.main_done = Event()
        self.finished = Event()
        self.proposals = Queue(maxsize=32)
        self.error = None
        self.closed = False
        options = dict(cfg, parallel_search=True, structural_search=True, smart_controller=False)
        self.tasks = [ParallelTask(root,tasks[pid],options,quota,notify,store=self.store)
                      for pid in cfg["targets"]]
        self.by_id = {ctx.task.id:ctx for ctx in self.tasks}
        for ctx in self.tasks:
            ctx.deadline = deadline
            ctx.cancel = self.stop
            ctx._stress_owner = True
        self.thread = Thread(target=self.run,name="contest-stress",daemon=True)
        self.thread.start()

    def submit(self, pid, sid, proposal):
        try:
            self.proposals.put_nowait((pid,sid,proposal))
        except Full:
            self.notify(f"[{pid}] background generator queue is full")

    def register_proposals(self):
        while True:
            try:
                pid,sid,proposal = self.proposals.get_nowait()
            except Empty:
                return
            author = {"role":"main","solution":sid}
            if proposal.get("rag_source_id"):
                author["rag_source_id"] = proposal["rag_source_id"]
            self.by_id[pid].register(proposal["source"],proposal["templates"],
                                     proposal["schedule"],author=author,seed=proposal["seed"])

    def run(self):
        started = time.monotonic()
        cpu_started = time.thread_time()
        idle = 0.0
        cpu_steps = 0
        owner = None
        try:
            with Sandbox() as pool:
                for ctx in cycle(self.tasks):
                    now = time.monotonic()
                    if self.stop.is_set() or now >= self.deadline:
                        break
                    self.register_proposals()
                    if owner is not None and background.collect(owner):
                        owner = None
                    if owner is None and not self.main_done.is_set() and background.start(ctx,self.request):
                        owner = ctx
                    step_started = time.monotonic()
                    with local_worker(pool,self.stop,self.deadline):
                        worked = ctx.safe_step()
                    if worked:
                        cpu_steps += 1
                        ctx.state["background_active_s"] = ctx.state.get("background_active_s",0.0) + (
                            time.monotonic()-step_started)
                    else:
                        wait_started = time.monotonic()
                        self.stop.wait(.02)
                        idle += time.monotonic() - wait_started
                    if self.main_done.is_set() and owner is None and all(
                        c.state["attempted"]>=c.cfg["background_tests"] or not c.remaining()
                        or (c.state.get("finite_complete") and not c.state.get("pending") and
                            not any(not p.get("stopped") for p in c.state["profiles"].values()))
                        for c in self.tasks
                    ):
                        break
        except Exception as exc:
            self.error = type(exc).__name__
            trace_append(self.root/"events.jsonl",{"at":time.time(),"task":"-","event":"contest_background_error",
                                                   "type":self.error,"reason":str(exc)[:220]})
        finally:
            try:
                if owner is not None:
                    background.end_contest_request(owner)
                for ctx in self.tasks:
                    ctx.save()
                from .launch import write_json
                target_cpu = sum(
                    row.get(field,{}).get("cpu_s") or 0
                    for row in self.store.records if row.get("strategy","").startswith("auto:background:")
                    for field in ("execution","repeat_execution"))
                write_json(self.root/"contest-background.json",{
                    "target_cpu_s":round(target_cpu,3),
                    "elapsed_s":round(time.monotonic()-started,3),
                    "idle_s":round(idle,3),
                    "scheduler_cpu_s":round(time.thread_time()-cpu_started,3),
                    "batches":cpu_steps,"error":self.error,
                    "tasks":{c.task.id:{"attempted":c.state["attempted"],"counts":c.state["counts"],
                                        "active_s":round(c.state.get("background_active_s",0.0),3),
                                        "observations":c.state.get("first_observations",{}),
                                        "factory_requests":c.state.get("factory_requests",0)}
                             for c in self.tasks}})
            finally:
                self.finished.set()

    def finish(self, seconds):
        """Allow a short CPU tail only once the entire Main schedule has ended."""
        self.main_done.set()
        self.finished.wait(max(0,min(seconds,self.deadline-time.monotonic())))

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.stop.set()
        if not self.finished.wait(14):
            self.notify("Contest background cleanup exceeded 14 seconds")
            trace_append(self.root/"events.jsonl",{"at":time.time(),"task":"-","event":"contest_background_cleanup_timeout"})
