"""One task-local stress thread and the existing shared two-slot sandbox.

The main agent and this lane share a RunStore, not Session or scheduler state.
Only the lane mutates its own generator registry. Main proposals are immutable
messages; the primary reads a published summary rather than live dictionaries.
"""
from copy import deepcopy
from queue import Empty, Queue
import threading
import time

from sandbox.runner import resize_default
from . import background


class StressLane:
    def __init__(self,parent,request):
        from .parallel import ParallelTask
        self.parent=parent
        self.worker=ParallelTask(parent.root,parent.task,parent.cfg,parent.quota,
                                 parent.notify,store=parent.store)
        self.worker.state=deepcopy(parent.state)
        self.worker.deadline=parent.deadline
        self.worker._stress_owner=True
        self.request=request
        self.inbox=Queue()
        self.stop=threading.Event()
        self.primary_done=threading.Event()
        self.wake=threading.Event()
        self.allow_requests=True
        self.snapshot=deepcopy(self.worker.summary())
        self.previous_workers=resize_default(parent.cfg["checker_workers"])
        self.thread=threading.Thread(target=self.run,name="stress-"+parent.task.id)
        try:
            self.thread.start()
        except BaseException:
            resize_default(self.previous_workers)
            raise

    def submit(self,source,templates,schedule,author,seed):
        self.inbox.put((source,templates,deepcopy(schedule),deepcopy(author),seed))
        self.wake.set()

    def drain(self):
        while True:
            try:
                source,templates,schedule,author,seed=self.inbox.get_nowait()
            except Empty:
                return
            self.worker.register(source,templates,schedule,author=author,seed=seed)

    def publish(self):
        self.snapshot=deepcopy(self.worker.summary())

    def run(self):
        ctx=self.worker
        try:
            while not self.stop.is_set() and time.monotonic()<ctx.deadline and ctx.remaining():
                self.drain()
                background.pump(ctx,self.request if self.allow_requests else None)
                if self.stop.is_set():
                    break
                worked=ctx.safe_step()
                self.publish()
                if worked:
                    continue
                pending=getattr(ctx,"_factory_job",None) is not None
                if self.primary_done.is_set() and not pending and self.inbox.empty():
                    if not self.allow_requests or not background.allowed(ctx) or background.runner_for(ctx) is None:
                        break
                # Idle only when no runnable generator; wake for new proposals
                # or a completed model request. No busy spin.
                self.wake.wait(.02 if pending else .1)
                self.wake.clear()
        except Exception as exc:
            ctx._record_event("stress_lane_error",reason=type(exc).__name__)
        finally:
            try:
                background.close(ctx)
            finally:
                ctx.save()
                self.publish()

    def finish(self,*,allow_requests=True,abort=False):
        self.allow_requests=allow_requests
        self.primary_done.set()
        if abort:
            self.stop.set()
            # Prevent an already running batch from starting further tests.
            self.worker.deadline=min(self.worker.deadline,time.monotonic())
        self.wake.set()
        self.thread.join()
        resize_default(self.previous_workers)
        return self.worker.state
