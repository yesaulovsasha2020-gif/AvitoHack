"""Offline deterministic mock comparison. No provider, no untrusted host exec.
The fixtures stand in for sandbox responses, not for actual Qwen quality.
"""
from pathlib import Path
import collections
import json
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

from evaluation.dataset import Task, load_task, digest
from evaluation.external import load_manifest, check_external
from evaluation.storage import RunStore
from evaluation.benchmark import export
from agent.session import Session
from agent.loop import run_loop
from agent.quota import Quota, QuotaExceeded
import agent.model as model

root=Path(sys.argv[1])
root.mkdir(parents=True,exist_ok=False)
revision=sys.argv[2]
def write(name,obj):
    (root/name).write_text(json.dumps(obj,ensure_ascii=True,indent=2,sort_keys=True)+"\n")

# Independently constructed synthetic tasks. No production task inputs or answers.
def valid(text):
    p=text.split()
    try:
        n=int(p[0])
        return 1<=n<=12 and len(p)==n+1 and all(x=="1" for x in p[1:])
    except (ValueError,IndexError):
        return False

def case(n):
    return str(n)+"\n"+" ".join(["1"]*n)+"\n"

def fixture_task(pid,threshold):
    return Task(pid,"Read n (1..12) then n ones. Output n. Synthetic audit.",
                [{"id":pid+"-1","language":"python","code":"# fixture marker "+pid}],
                {"validator":valid,"oracle":lambda text:text.split()[0]+"\n",
                 "time_limit_s":1,"memory_limit_mb":256,"comparison":"tokens"},"fixture-v1-"+pid)

tasks=[fixture_task("981",9),fixture_task("982",11)]
# Identical mock protocol and limits for both versions; no adaptive use of archive data.
# Separate mock ledger per version, never a provider ledger.
quota=Quota(root/"mock-quota.json")
requests=[]
responses=[]
thresholds={"981":9,"982":11}
all_records=[]
stats=collections.Counter()
tools=collections.Counter()
valid_unique=set()
invalid_unique=set()
verified_pairs=set()
durations={}
requested_inputs=collections.defaultdict(set)
actual_duplicates=0
for task in tasks:
    started=time.monotonic()
    pid=task.id
    run=root/("task-"+pid)
    s=Session(run,pid+"-1",task=task,mode="qwen",share=False,max_tests=12,max_calls=10,max_time=60)
    s.benchmark_context={}
    s.state["auto_neighbors"]=True
    s.state["auto_rag"]=True
    rounds=[]
    def chat(req,**kw):
        payload=json.loads(req[1]["content"])
        i=len(rounds)
        rounds.append(i)
        requests.append({"task":pid,"round":i+1,"messages":req,"max_tokens":kw["max_tokens"]})
        if i==0:
            action={"hypothesis":"Test fixed storage boundary","calls":[{"tool":"try_tests","args":{
                "inputs":[{"stdin":x} for x in ("2\n",case(2),case(2),case(3))],"stop_on_hit":False}}]}
            reason="stop"
        elif i==1:
            action={"hypothesis":"Check near maximum","calls":[{"tool":"try_tests","args":{
                "inputs":[{"stdin":x} for x in (case(3),case(8),case(thresholds[pid]))],"stop_on_hit":False}}]}
            reason="stop"
        else:
            action={"finish":True}
            reason="stop"
        raw=json.dumps(action)
        responses.append({"task":pid,"round":i+1,"content":raw,"finish_reason":reason,
                          "usage":{"prompt_tokens":50,"completion_tokens":30},"mock":True})
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=raw),finish_reason=reason)],
                               usage=SimpleNamespace(prompt_tokens=50,completion_tokens=30))
    def runner(code,language,stdin,**kw):
        assert valid(stdin),"invalid input reached execution"
        n=int(stdin.split()[0])
        return {"status":"OK","stdout":str(n if n<thresholds[pid] else 0)+"\n","stderr":""}
    with patch("agent.model.chat",side_effect=AssertionError("real API forbidden")),patch("sandbox.checker.run",side_effect=runner):
        res=run_loop(s,quota=quota,chat=chat,max_rounds=3,max_tokens=256,
                     allow_rag=False,allow_coverage=False,allow_diagnostics=False)
        # Recheck via actual export path but explicitly mock execution.
        exp=export([task],s.store,run/"MOCK-ONLY.zip")
    for row in s.store.records:
        if row.get("strategy")=="export_recheck":
            continue
        all_records.append(row)
        key=(pid,row["input_hash"])
        if row["status"]=="invalid":
            invalid_unique.add(key)
        elif row["status"] in ("passed","verified"):
            valid_unique.add(key)
        if row["status"]=="verified":
            verified_pairs.add((row["solution_id"],row["input_hash"]))
    for trace in s.trace(100):
        tools[trace["tool"]]+=1
        stats["duplicates_reported"]+=trace["result"].get("counts",{}).get("duplicate",0)
        if trace["tool"]=="try_tests":
            # Both versions deduplicate same-batch input. Record exact duplicate
            # requests independently of the change to feedback counters.
            inputs=[x["stdin"] for x in trace["args"].get("inputs",[]) if "stdin" in x]
            stats["within_batch_duplicates"]+=len(inputs)-len(set(inputs))
            for inp in inputs:
                actual_duplicates += inp in requested_inputs[pid]
                requested_inputs[pid].add(inp)
    durations[pid]=round(time.monotonic()-started,6)
    assert res["status"]=="verified",res

# Verify unchanged fingerprints of production tasks, without running any source.
fingerprints={s["id"]:t.fingerprint(s) for i in range(1,11) for t in [load_task(str(i))] for s in t.solutions}
# External trust matrix with supplied fixture reference; only sandbox responses mocked.
v="synthetic validator"
o="synthetic reference"
b="synthetic target"
manifest=root/"synthetic-manifest.json"
manifest.write_text(json.dumps({"problems":[{"id":"983","statement":"Read n.","comparison":"tokens","time_limit_s":1,"memory_limit_mb":512,
    "validator":{"language":"python","code":v},"oracle":{"language":"python","code":o},
    "solutions":[{"id":"983-1","language":"python","code":b}]}]}))
trust_matrix=[]
for trusted in (True,False):
    t=load_manifest(manifest,trust_judge=trusted)["983"]
    def sandbox_fixture(code,language,stdin,**kw):
        if code==v:
            return {"status":"OK","stdout":"INVALID\n" if stdin=="bad\n" else "VALID\n","stderr":"VALIDATOR_REASON: fixture reject"}
        if code==o:
            assert kw["memory_mb"]==512
            return {"status":"OK","stdout":"1\n","stderr":""}
        assert code==b
        return {"status":"OK","stdout":"0\n","stderr":""}
    with patch("sandbox.run",side_effect=sandbox_fixture):
        for inp in ("bad\n","1\n"):
            r=check_external(t,t.solutions[0],inp,{})
            trust_matrix.append({"trusted":trusted,"input":inp,"status":r["status"],"verdict":r.get("verdict"),"evidence":r.get("evidence"),"fingerprint":t.fingerprint(t.solutions[0])})
# Check uncertain reservation remains, using same mock ledger only.
before=quota.summary()
key,cap=quota.reserve([{"role":"user","content":"synthetic uncertain fixture"}],20)
quota.settle(key,None)
after=quota.summary()
assert after["uncertain"]==before["uncertain"]+1
assert after["output"]==before["output"]+cap
write("requests.mock.json",requests)
write("responses.mock.json",responses)
write("fingerprints.json",fingerprints)
write("trust-matrix.json",trust_matrix)
write("metrics.json",{"revision":revision,"mode":"injected mock only; no provider and no real judge execution",
    "mock_verified_pairs":len(verified_pairs),"mock_new_solutions":len({x[0] for x in verified_pairs}),
    "valid_unique_inputs":len(valid_unique),"invalid_unique_inputs":len(invalid_unique),
    "duplicate_requests":actual_duplicates,
    "duplicate_feedback_count":stats["duplicates_reported"],
    "completion_truncations":sum(x["finish_reason"]=="length" for x in responses),
    "provider_input":0,"provider_output":0,"provider_requests":0,"provider_uncertain_reservations":0,
    "mock_input":before["input"],"mock_output":before["output"],"mock_uncertain_fixture":after["uncertain"],
    "tools":dict(tools),"seconds":durations})
print(json.dumps(json.loads((root/"metrics.json").read_text()),indent=2))
