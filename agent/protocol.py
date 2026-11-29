"""Bounded JSON protocol; normalize known wire formats without inventing code."""
import json
import re


# Optional advisory metadata, never tool arguments or a judge verdict.
PLAN_FIELDS = {"fault_line": 100, "failure_type": 16, "trigger": 180, "test_family": 180}
FAILURE_TYPES = {"logic", "runtime", "complexity"}


def test_plan(action):
    """Bound the four optional fields without rejecting legacy tool actions."""
    result = {}
    for key, limit in PLAN_FIELDS.items():
        value = action.get(key)
        if key == "fault_line" and type(value) is int and 0 < value <= 1000000:
            value = str(value)
        if not isinstance(value, str):
            continue
        value = " ".join(value.split())
        if key == "failure_type" and value not in FAILURE_TYPES:
            continue
        if value:
            result[key] = value[:limit]
    return result


def completion_content(response):
    """Extract optional completion fields without indexing absent choices."""
    choices=getattr(response,"choices",None)
    choice=choices[0] if isinstance(choices,(list,tuple)) and choices else None
    content=getattr(getattr(choice,"message",None),"content",None)
    finish=getattr(choice,"finish_reason",None)
    return (content if isinstance(content,str) else None,
            finish if isinstance(finish,str) else None)


def check_depth(value, limit=64):
    stack=[(value,0)]
    while stack:
        item,depth=stack.pop()
        if depth>limit:
            raise ValueError("JSON nesting exceeds parser limit")
        if isinstance(item,dict):
            stack.extend((v,depth+1) for v in item.values())
        elif isinstance(item,list):
            stack.extend((v,depth+1) for v in item)


def decode_object(content, limit=40000):
    if not isinstance(content, str) or len(content) > limit:
        raise ValueError("response must be bounded text")
    text = content.strip()
    fence = chr(96) * 3
    block = re.search(r"(?:^|\n)" + fence + r"(?:json)?[ \t]*\n(.*?)\n" + fence + r"\s*$", text, re.S | re.I)
    if block:
        text = block.group(1).strip()
    start = text.find("{")
    if start < 0:
        raise ValueError("expected a JSON object")
    text = text[start:]
    repairs = []
    try:
        value, end = json.JSONDecoder().raw_decode(text)
        if text[end:].strip():
            raise ValueError("unexpected text after JSON object")
    except RecursionError:
        raise ValueError("JSON nesting exceeds parser limit") from None
    except json.JSONDecodeError:
        # Only a missing ROOT closing brace is recoverable. This cannot repair
        # an unfinished string, array, inner object or Python program.
        try:
            value = json.loads(text + "}")
        except (ValueError,RecursionError):
            raise ValueError("incomplete or invalid JSON; close strings, arrays and objects") from None
        repairs.append("closed_root_object")
    check_depth(value)
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value, repairs


def parse_action(content, *, recover=False):
    action, repairs = decode_object(content)
    if "hypothesis" in action and not isinstance(action["hypothesis"], str):
        raise ValueError("hypothesis must be a string")
    if "finish" in action and type(action["finish"]) is not bool:
        raise ValueError("finish must be boolean")
    # Qwen copied the old schema heading into an object in real responses.
    # Flatten advisory metadata only; never interpret nested executable calls.
    for alias in ("optional_test_plan", "opt_test_plan", "test_plan"):
        if alias not in action:
            continue
        nested = action.pop(alias)
        if not isinstance(nested, dict) or set(nested) - PLAN_FIELDS.keys():
            raise ValueError("nested test plan may contain only advisory plan fields")
        if any(k in action and action[k] != v for k,v in nested.items()):
            raise ValueError("conflicting root and nested test plan fields")
        action.update(nested)
        repairs.append("flattened_test_plan")
    plan = test_plan(action)
    action = {k:v for k,v in action.items() if k not in PLAN_FIELDS}
    action.update(plan)
    if recover and action.get("finish") is True and isinstance(action.get("calls"), list) and action["calls"]:
        action.pop("finish")
        repairs.append("prefer_explicit_calls_over_finish")
    if recover and isinstance(action.get("calls"), dict):
        action["calls"] = [action["calls"]]
        repairs.append("wrapped_single_call")
    if action.get("finish") is True:
        if set(action) - ({"finish", "hypothesis"} | PLAN_FIELDS.keys()):
            raise ValueError("finish cannot be combined with tool calls")
        return dict(action, _protocol_repairs=repairs)
    calls = action.get("calls")
    if not isinstance(calls, list) or not 1 <= len(calls) <= 3:
        raise ValueError("calls must be an array of 1..3 objects")
    if calls == ["generate_and_test"] and isinstance(action.get("code"), str):
        if set(action) - ({"hypothesis", "calls", "code"} | PLAN_FIELDS.keys()):
            raise ValueError("ambiguous generator arguments")
        calls = [{"tool": "generate_and_test", "args": {"code": action["code"]}}]
        action = {k: v for k, v in action.items() if k != "code"}
        repairs.append("normalized_generator_call")
    if set(action) - ({"hypothesis", "calls", "finish"} | PLAN_FIELDS.keys()):
        raise ValueError("unexpected root fields; put tool arguments inside args")
    normalized = []
    for i, call in enumerate(calls):
        if not isinstance(call, dict):
            raise ValueError(f"calls[{i}] must be an object with tool and args")
        if set(call) == {"tool", "args"}:
            name, args = call["tool"], call["args"]
        elif recover and isinstance(call.get("tool"), str) and "args" not in call:
            name = call["tool"]
            args = {k:v for k,v in call.items() if k != "tool"}
            repairs.append("wrapped_flat_args")
        elif len(call) == 1:
            name, args = next(iter(call.items()))
            repairs.append("normalized_shorthand")
        else:
            raise ValueError(f"calls[{i}] requires exactly tool and args")
        if not isinstance(name, str) or not name or not isinstance(args, dict):
            raise ValueError(f"calls[{i}].tool must be a string and args an object")
        normalized.append({"tool": name, "args": args})
    return dict(action, calls=normalized, _protocol_repairs=repairs)


def contract(tool_names):
    return {"required": ["hypothesis", "calls"],
            "hypothesis": "specific suspected line/invariant and predicted failure",
            "optional_root_fields": {
                "fault_line": "line or short code region",
                "failure_type": "logic|runtime|complexity",
                "trigger": "concrete condition, including numeric boundary if relevant",
                "test_family": "input structure and size range that reach the trigger"},
            "calls": {"min": 1, "max": 3, "item": {"tool": sorted(tool_names), "args": "object"}},
            "finish_alternative": {"finish": True, "hypothesis": "reason"},
            "example_shape": {"hypothesis": "Inspect the remaining search budget",
                "fault_line":"source line or region","failure_type":"logic",
                "trigger":"specific condition","test_family":"valid input family", "calls": [
                {"tool": "budget", "args": {}}]},
            "rules": "Plan fields go directly at the root, not inside optional_root_fields/test_plan. No root code field, string calls, markdown or unfinished JSON. Close the object."}


def action_schema(tool_names):
    """Grammar for local backends; validate actual arguments again in Session."""
    props = {k:{"type":"string"} for k in ("hypothesis", *PLAN_FIELDS)}
    props["finish"]={"type":"boolean"}
    props["calls"]={"type":"array","minItems":1,"maxItems":3,"items":{
        "type":"object","properties":{"tool":{"type":"string","enum":sorted(tool_names)},
        "args":{"type":"object","additionalProperties":True}},"required":["tool","args"],"additionalProperties":False}}
    return {"type":"object","properties":props,"required":["hypothesis","calls"],"additionalProperties":False}
