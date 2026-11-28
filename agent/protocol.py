"""Bounded JSON protocol; normalize known wire formats without inventing code."""
import json
import re


def completion_content(response):
    """Extract optional completion fields without indexing absent choices."""
    choices=getattr(response,"choices",None)
    choice=choices[0] if isinstance(choices,(list,tuple)) and choices else None
    content=getattr(getattr(choice,"message",None),"content",None)
    finish=getattr(choice,"finish_reason",None)
    return (content if isinstance(content,str) else None,
            finish if isinstance(finish,str) else None)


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
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value, repairs


def parse_action(content):
    action, repairs = decode_object(content)
    if "hypothesis" in action and not isinstance(action["hypothesis"], str):
        raise ValueError("hypothesis must be a string")
    if "finish" in action and type(action["finish"]) is not bool:
        raise ValueError("finish must be boolean")
    if action.get("finish") is True:
        if set(action) - {"finish", "hypothesis"}:
            raise ValueError("finish cannot be combined with tool calls")
        return dict(action, _protocol_repairs=repairs)
    calls = action.get("calls")
    if not isinstance(calls, list) or not 1 <= len(calls) <= 3:
        raise ValueError("calls must be an array of 1..3 objects")
    if calls == ["generate_and_test"] and isinstance(action.get("code"), str):
        if set(action) - {"hypothesis", "calls", "code"}:
            raise ValueError("ambiguous generator arguments")
        calls = [{"tool": "generate_and_test", "args": {"code": action["code"]}}]
        action = {k: v for k, v in action.items() if k != "code"}
        repairs.append("normalized_generator_call")
    if set(action) - {"hypothesis", "calls", "finish"}:
        raise ValueError("unexpected root fields; put tool arguments inside args")
    normalized = []
    for i, call in enumerate(calls):
        if not isinstance(call, dict):
            raise ValueError(f"calls[{i}] must be an object with tool and args")
        if set(call) == {"tool", "args"}:
            name, args = call["tool"], call["args"]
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
            "calls": {"min": 1, "max": 3, "item": {"tool": sorted(tool_names), "args": "object"}},
            "finish_alternative": {"finish": True, "hypothesis": "reason"},
            "example_shape": {"hypothesis": "Inspect the remaining search budget", "calls": [
                {"tool": "budget", "args": {}}]},
            "rules": "No root code field, string calls, markdown or unfinished JSON. Close the object."}
