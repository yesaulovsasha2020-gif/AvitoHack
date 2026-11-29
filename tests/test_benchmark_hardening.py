import json
from agent.protocol import parse_action, action_schema


def test_repair_explicit_calls():
    a=parse_action(json.dumps({"finish":True,"hypothesis":"h","calls":[{"tool":"try_tests","inputs":["1\n"]}]}),recover=True)
    assert a["calls"]==[{"tool":"try_tests","args":{"inputs":["1\n"]}}]
    assert not a.get("finish")


def test_schema_constrains_tools():
    s=action_schema(["try_tests"])
    assert s["properties"]["calls"]["items"]["properties"]["tool"]["enum"]==["try_tests"]


def test_graph_proposals_preserve_tail():
    from agent.structural_search import bounded_families
    rows=bounded_families("connected graph",["3 2\n1 2\n2 3\n1 3\n"])
    assert rows
    for name,size,stdin in rows:
        ls=stdin.splitlines(); n,m=map(int,ls[0].split()); assert n==size and len(ls)==m+2
        a,b=map(int,ls[-1].split()); assert 1<=a<=n and 1<=b<=n and a!=b


def test_performance_checks_largest_first_and_obeys_limit():
    from agent.performance import search
    seen=[]
    def check(f,s,x):
        seen.append((f,s));return {"status":"checked","timing":{"max_cpu_s":s/10}}
    assert search([("a",1,"1"),("a",9,"9"),("b",3,"3")],check,limit=2)==2
    assert set(seen)=={("a",9),("b",3)}


def test_context_keeps_source_and_evidence():
    from agent.controller_policy import compact_context
    p={"problem":{"code":"x"*5000},"pending_evidence":{"id":"a"},"task_progress":{"sibling_search":["x"*2000]*5}}
    out=compact_context(p)
    assert out["problem"]==p["problem"] and out["pending_evidence"]==p["pending_evidence"]
    assert "sibling_search" not in out["task_progress"] or len(str(out["task_progress"]["sibling_search"]))<800
