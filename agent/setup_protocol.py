"""Separate ready inputs from reusable source; no host execution of model code."""
import json
from .protocol import decode_object, check_depth
from .generator import inspect_source, MAX_INPUT


def input_list(value):
    if not isinstance(value,list) or not 1<=len(value)<=64:
        raise ValueError("inputs must be an array of 1..64 stdin strings")
    strings=[]
    for item in value:
        if isinstance(item,dict) and set(item)=={"stdin"}:
            item=item["stdin"]
        if not isinstance(item,str) or len(item.encode("utf-8"))>MAX_INPUT:
            raise ValueError("every input must be a bounded UTF-8 string")
        strings.append(item)
    if sum(len(x.encode("utf-8")) for x in strings)>8_000_000:
        raise ValueError("ready inputs exceed 8 million bytes")
    return list(dict.fromkeys(strings))


def judge_response_schema(*, validator=False, comparison=False):
    """Constrain judge-only responses to the requested phase.

    JSON grammar constrains transport, not Python correctness or trust.
    """
    props={}
    required=[]
    if validator:
        props["validator"]={"type":"string"}
        required.append("validator")
    if comparison:
        props["comparison"]={"type":"string","enum":["tokens","unknown"]}
        props["checker"]={"type":"string"}
        required.append("comparison")
    if not props:
        raise ValueError("empty judge request")
    return {"type":"object","properties":props,"required":required,
            "additionalProperties":False}


def unwrap_python_source(text):
    """Remove only complete, unambiguous transport wrappers."""
    lines=text.strip().splitlines()
    if len(lines)>=3 and lines[0].strip() in ("```", "```python", "```py") and lines[-1].strip()=="```":
        return "\n".join(lines[1:-1])
    if len(lines)>=2 and lines[0].strip().casefold() in ("python source","python code"):
        return "\n".join(lines[1:])
    return text


def parse_setup(content,*,generator_only=False,judge_fields=None):
    if not isinstance(content,str) or len(content)>80000:
        raise ValueError("invalid setup response size")
    content=content.strip()
    if content.startswith(chr(96)*3):
        lines=content.splitlines()
        if len(lines)<3 or lines[-1].strip()!=chr(96)*3:
            raise ValueError("incomplete code fence")
        content="\n".join(lines[1:-1])
    try:
        value=json.loads(content)
    except RecursionError:
        raise ValueError("setup JSON nesting exceeds parser limit") from None
    except ValueError:
        try:
            value,_=decode_object(content,limit=80000)
        except ValueError:
            if not generator_only:
                raise
            report=inspect_source(content)
            if report.get("status")!="source_ok":
                if report.get("error_type")=="SyntaxError":
                    raise SyntaxError(report.get("reason"))
                raise ValueError(report.get("reason","isolated source inspection failed"))
            return {"generator":report["source"]}
    check_depth(value)
    if judge_fields is not None and isinstance(value,dict):
        # Judge-only preparation has no consumer for generator source or inputs.
        accepted={}
        errors=[]
        for key,item in value.items():
            if key not in judge_fields or item is None:
                continue
            try:
                accepted.update(parse_setup(json.dumps({key:item})))
            except ValueError as exc:
                errors.append(str(exc))
        if errors and not accepted:
            raise ValueError(errors[0])
        return accepted
    if isinstance(value,list):
        return {"inputs":input_list(value)}
    if not isinstance(value,dict):
        raise ValueError("return a setup object or an array of ready stdin strings")
    value={k:v for k,v in value.items() if v is not None}
    if generator_only and set(value)<={"code","language"} and "code" in value:
        value={"generator":value}
    for alias in ("tests","input"):
        if alias in value:
            if "inputs" in value:
                raise ValueError("ambiguous ready-input fields")
            item=value.pop(alias)
            value["inputs"]=[item] if alias=="input" else item
    for key in ("generator","validator","checker"):
        item=value.get(key)
        if key=="generator" and isinstance(item,str) and item.lstrip().startswith("["):
            try:
                decoded=json.loads(item)
            except (ValueError,RecursionError):
                decoded=None
            if isinstance(decoded,list):
                item=decoded
        if isinstance(item,dict) and set(item)<={"code","language"} and "code" in item:
            if item.get("language","python")!="python":
                raise ValueError(key+" must contain Python source")
            item=item["code"]
        if key=="generator" and isinstance(item,list):
            if "inputs" in value:
                raise ValueError("ambiguous generator/ready inputs")
            value["inputs"]=item
            value.pop(key,None)
            continue
        if item is not None:
            if not isinstance(item,str):
                raise ValueError(key+" must be a source string")
            if item.strip().casefold() in {"python source","python code","...","<python source>"}:
                raise ValueError(key+" contains a placeholder; provide actual executable Python, not the label")
            value[key]=unwrap_python_source(item) if key in ("validator","checker") else item
    if "validator_spec" in value:
        if not isinstance(value["validator_spec"],dict):
            raise ValueError("validator_spec must be a JSON object")
    if "profiles" in value:
        from .generator import profiles
        value["profiles"]=profiles(value["profiles"])
        if "generator" not in value:
            raise ValueError("profiles require generator source")
    if set(value)-{"generator","profiles","inputs","validator","validator_spec","checker","comparison"}:
        raise ValueError("unexpected setup fields; use generator for code or inputs for ready tests")
    if "inputs" in value:
        value["inputs"]=input_list(value["inputs"])
    return value
