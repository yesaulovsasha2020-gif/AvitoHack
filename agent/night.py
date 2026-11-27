"""CLI for the shared manual/API agent tools. No API calls without qwen command."""
import argparse
from contextlib import contextmanager
import fcntl
import json
from pathlib import Path
import sys
import time

from .session import Session, TOOLS
from .loop import run_loop, SYSTEM
from .quota import Quota
from evaluation.dataset import load_task
from evaluation.storage import RunStore
from evaluation.benchmark import summary


@contextmanager
def run_lock(path):
    path=Path(path)
    path.mkdir(parents=True,exist_ok=True)
    with (path/".writer.lock").open("a") as file:
        try:
            fcntl.flock(file,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("another agent is using this run directory")
        yield


def emit(value):
    print(json.dumps(value,ensure_ascii=False,indent=2),flush=True)


def selectors(values):
    out=[]
    for value in values:
        if "-" in value:
            task=load_task(value.split("-")[0])
            if not any(s["id"]==value for s in task.solutions):
                raise ValueError("unknown solution: "+value)
            ids=[value]
        else:
            ids=[s["id"] for s in load_task(value).solutions]
        for sid in ids:
            if sid not in out:
                out.append(sid)
    return out


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run",help="separate result directory")
    p.add_argument("--max-tests",type=int,default=96)
    p.add_argument("--max-calls",type=int,default=32)
    p.add_argument("--max-time",type=int,default=240,help="active tool seconds per solution")
    p.add_argument("--no-share",action="store_true",help="test target only")
    sub=p.add_subparsers(dest="cmd",required=True)
    a=sub.add_parser("context"); a.add_argument("solution")
    a=sub.add_parser("call"); a.add_argument("solution"); a.add_argument("tool",choices=TOOLS)
    a.add_argument("--json",help="arguments as JSON; default read stdin")
    sub.add_parser("quota")
    a=sub.add_parser("qwen",help="explicitly spend Qwen API quota")
    a.add_argument("targets",nargs="*",help="problem IDs or solution IDs")
    a.add_argument("--all",action="store_true")
    a.add_argument("--max-rounds",type=int,default=10)
    a.add_argument("--max-tokens",type=int,default=1200)
    a.add_argument("--output-budget",type=int,default=200000,help="cumulative cap, max 200k")
    a.add_argument("--wall-seconds",type=int,default=1800)
    a.add_argument("--no-rag",action="store_true")
    a.add_argument("--no-coverage",action="store_true")
    args=p.parse_args(argv)
    if args.cmd=="quota":
        emit(Quota().summary())
        return
    root=Path(args.run or ("results/qwen" if args.cmd=="qwen" else "results/manual"))
    if args.cmd=="qwen" and not args.targets and not args.all:
        p.error("specify targets or --all explicitly")
    if args.cmd=="qwen" and args.all and args.targets:
        p.error("--all and targets are mutually exclusive")
    def open_session(sid,mode):
        return Session(root,sid,mode=mode,max_tests=args.max_tests,max_calls=args.max_calls,
                       max_time=args.max_time,share=not args.no_share)
    with run_lock(root):
        if args.cmd=="context":
            session=open_session(args.solution,"manual")
            emit(dict(system_prompt=SYSTEM,**session.context()))
        elif args.cmd=="call":
            raw=args.json if args.json is not None else sys.stdin.read(4_100_000)
            emit(open_session(args.solution,"manual").call(args.tool,json.loads(raw)))
        else:
            if not 1<=args.max_rounds<=100 or not 1<=args.max_tokens<=4096 or args.wall_seconds<1:
                p.error("invalid Qwen limits")
            ids=selectors([str(i) for i in range(1,11)] if args.all else args.targets)
            quota=Quota(output_limit=args.output_budget)
            deadline=time.monotonic()+args.wall_seconds
            for sid in ids:
                if time.monotonic()>=deadline:
                    break
                session=open_session(sid,"qwen")
                result=run_loop(session,quota=quota,max_rounds=args.max_rounds,
                                max_tokens=args.max_tokens,deadline=deadline,
                                allow_rag=not args.no_rag,allow_coverage=not args.no_coverage)
                emit(result)
                if result["status"] in ("quota_exceeded","api_error","deadline"):
                    break
            emit(summary([load_task(i) for i in range(1,11)],RunStore(root)))


if __name__=="__main__":
    main()
