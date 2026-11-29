import json
from agent.protocol import parse_action, action_schema


def test_repair_explicit_calls():
    a=parse_action(json.dumps({"finish":True,"hypothesis":"h","calls":[{"tool":"try_tests","inputs":["1\n"]}]}),recover=True)
    assert a["calls"]==[{"tool":"try_tests","args":{"inputs":["1\n"]}}]
    assert not a.get("finish")


def test_schema_constrains_tools():
    s=action_schema(["try_tests"])
    assert s["properties"]["calls"]["items"]["properties"]["tool"]["enum"]==["try_tests"]
