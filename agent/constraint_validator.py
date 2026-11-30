"""Declarative validator compiler from ValidatorLab commit 26ea4e0.
Only compiles trusted runtime + validated literal data. Candidate execution
belongs to the existing Docker judge; never execute model-supplied Python here.
"""
import ast
import copy
import json
import hashlib
import re
import sys
from pathlib import Path

DEPS = Path(__file__).resolve().parent / "_validator_vendor"

def normalize(s):
    s = re.sub(r"\\(?:leq|le)\b", "<=", s)
    s = re.sub(r"\\(?:geq|ge)\b", ">=", s)
    s = re.sub(r"\\(?:cdot|times)\b", "*", s)
    s = re.sub(r"\^\{(\d+)\}", r"**\1", s)
    s = re.sub(r"\^(\d+)", r"**\1", s)
    s = re.sub(r"_\{(\w+)\}", r"_\1", s)
    s = re.sub(r"\\(?:neq|ne)\b", "!=", s)
    return s.replace("≤","<=").replace("≥",">=").replace("≠","!=").strip()

def maths(s):
    return [normalize(x) for x in re.findall(r"(?<!\$)\$([^$\n]+)\$(?!\$)",s)]

def constraints(text):
    rules=[]
    for f in maths(text):
        # Remove declaration wrapper, e.g. N (0 <= N <= 10**5).
        if "(" in f and "<" in f: f=f.split("(",1)[1].rstrip(")")
        if not re.search(r"[<>]",f): continue
        parts=re.split(r"\s*(<=|>=|<|>)\s*",f)
        if len(parts)<3: continue
        for i in range(0,len(parts)-2,2):
            for a in parts[i].split(","):
                for b in parts[i+2].split(","):
                    a,b=a.strip(),b.strip()
                    if not a or not b: continue
                    rules.append([a,parts[i+1],b])
    return rules



def static_evidence(statement, inp):
    """Extract evidence, not unverified semantic conclusions."""
    sample_heading = re.search(r"(?im)^#{1,6}\s*(?:примеры?|пример\s+\d+|examples?|example\s+\d+)\s*$", statement)
    prose = statement[:sample_heading.start()] if sample_heading else statement
    facts = []
    for line in inp.splitlines():
        if line.strip():
            facts.append(line.strip())
    guarantees = []
    for line in prose.splitlines():
        if re.search(r"гарантир|обязательн|известно, что|guarantee|it is known|must satisfy|always", line, re.I):
            guarantees.append(line.strip())
    return {
        "input_declarations": facts,
        "normalized_math": maths(inp),
        "explicit_inequalities": constraints(inp),
        "guarantee_evidence_any_section": guarantees,
        "note": "Evidence and parser hints may be incomplete. Read the full statement; a guarantee can appear in the output section. Do not equate output feasibility with input validity unless the statement explicitly guarantees feasibility.",
    }


def read_document(statement, samples=None, *, infer_template=True):
    heading = re.compile(r"(?im)^#{1,6}\s*(?:формат ввода|входные данные|input(?: format)?)\s*$")
    m = heading.search(statement)
    tail = statement[m.end():] if m else statement
    end = re.search(r"(?im)^#{1,6}\s*(?:формат вывода|выходные данные|output(?: format)?|примеры?|examples?)\s*$", tail)
    inp = tail[:end.start()].strip() if end else tail.strip()
    examples = re.findall(r"(?ims)^\s*(?:\*\*)?(?:ввод|input)(?:\*\*)?\s*:?\s*\n\s*`{3}[^\n]*\n(.*?)\n`{3}", statement)
    samples = list(samples) if samples is not None else [s + "\n" for s in examples]
    small = [s for s in samples[:4] if len(s.encode("utf-8")) <= 8192]
    hints = {"sample_line_widths": [[len(line.split()) for line in s.splitlines()] for s in small]}
    if infer_template and small:
        try:
            if DEPS.is_dir() and str(DEPS) not in sys.path:
                sys.path.insert(0, str(DEPS))
            from onlinejudge_template.analyzer.minimum_tree import construct_minimum_input_format_tree
            tree = construct_minimum_input_format_tree(instances=small)
            hints["template_generator"] = repr(tree)[:1800] if tree else None
        except Exception as exc:
            hints["template_generator_error"] = f"{type(exc).__name__}: {exc}"
    hints["static_evidence"] = static_evidence(statement, inp)
    return {"input": inp, "samples": samples, "hints": hints}


SPEC_PROMPT = """Describe a competitive-programming INPUT validator as JSON, not Python.
Return {"blocks":[...],"rules":[...],"unsupported":[]}.
A block is ONE line: {"repeat":1,"fields":[{"name":"n","kind":"int","min":1,"max":100}]}.
repeat defaults to 1; it can be a previous scalar name (e.g. "m").
A field has name, kind ("int", "word" or "decimal"), and count (default 1; previous scalar or integer).
Integer min/max are inclusive and can be null or arithmetic expressions in earlier scalar names.
Word fields optionally use enum (list of strings), alphabet, min_length, max_length.
Use decimal for signed integer tokens with an explicit digit-count limit, not a word or int. Decimal fields have max_digits (positive integer or earlier scalar expression). They are not arithmetic scalars.
Use {"op":"input_bytes_max","value":1048576} only for an explicitly specified input byte-size limit.
Preserve the exact capitalization of original variable names; arrays can use their base name, e.g. A for A_i. Use one block per line pattern; never duplicate a block to express a semantic rule. Put ordering and other semantic operations ONLY in rules.
A field repeated by count or repeat becomes a flat array; a single field is a scalar.
Only one occurrence of each field name in the specification. No nested repeat or conditional blocks.
Arithmetic: integer constants, names, + - * // % **, parentheses. Write 2*(n-1), not 2(n-1).
Use these semantic rules when explicitly required:
{"op":"different","a":"u","b":"v"} checks distinct scalars or corresponding array entries.
{"op":"unique","field":"a"} checks all elements are distinct.
{"op":"nonincreasing","field":"a"} or "nondecreasing" checks ordering.
{"op":"sum_eq","field":"a","value":"n*(n-1)"} checks total.
{"op":"connected_undirected","n":"n","u":"u","v":"v"} checks connectivity of vertices 1..n; parallel edges allowed.
{"op":"tournament2","field":"scores"} checks exact feasibility of a complete round-robin score sequence with outcomes 2:0,1:1,0:2, one match per pair. It does NOT enforce ordering by itself.
Example: {"blocks":[{"fields":[{"name":"n","kind":"int","min":1,"max":50}]},{"fields":[{"name":"a","kind":"int","count":"n","min":0,"max":100}]}],"rules":[{"op":"unique","field":"a"}],"unsupported":[]}
Read the ENTIRE statement, especially guarantees appearing in descriptions and output sections.
Represent all required bounds, exact line/token counts, and semantic guarantees. Do not solve the original problem or require output feasibility unless explicitly guaranteed. Contradictions explicitly allowed by the problem are legal. Do not add assumptions from sample values.
If any INPUT requirement cannot be represented, put its short description (maximum 120 characters) in unsupported. Do not list problem-solving operations or explain the solution there. If all input requirements are representable, unsupported must be empty.
For repeated rows, e.g. first n,m then m pairs u_i,v_i, use one block with repeat:"m" and two scalar fields u,v, NOT two arrays on separate lines. For a line containing n integers use one field count:"n". For distinct endpoints use different on the two fields, not unique on each array.
Return only the JSON object. Keep it compact."""

SPEC_EXPR_SCHEMA = {"anyOf": [{"type": "integer"}, {"type": "string"}]}
SPEC_NULL_EXPR_SCHEMA = {"anyOf": [{"type": "integer"}, {"type": "string"}, {"type": "null"}]}
def _field_schema(kind, properties):
    return {"type":"object","properties":{
        "name":{"type":"string"},
        "kind":{"type":"string","enum":[kind]},
        "count":SPEC_EXPR_SCHEMA, **properties},
        "required":["name","kind"],"additionalProperties":False}

SPEC_FIELD_SCHEMA = {"anyOf":[
    _field_schema("int", {"min":SPEC_NULL_EXPR_SCHEMA,"max":SPEC_NULL_EXPR_SCHEMA}),
    _field_schema("decimal", {"max_digits":SPEC_EXPR_SCHEMA}),
    _field_schema("word", {"min_length":SPEC_NULL_EXPR_SCHEMA,"max_length":SPEC_NULL_EXPR_SCHEMA,
                           "enum":{"type":"array","items":{"type":"string"}},"alphabet":{"type":"string"}})
]}
SPEC_SCHEMA = {
    "type": "object",
    "properties": {
        "blocks": {"type": "array", "items": {
            "type": "object", "properties": {
                "repeat": SPEC_EXPR_SCHEMA,
                "fields": {"type": "array", "items": SPEC_FIELD_SCHEMA}
            }, "required": ["fields"], "additionalProperties": False
        }},
        "rules": {"type": "array", "items": {
            "type": "object", "properties": {
                "op": {"type": "string", "enum": ["different", "unique", "nonincreasing",
                        "nondecreasing", "sum_eq", "connected_undirected", "tournament2", "input_bytes_max"]},
                "a": {"type": "string"}, "b": {"type": "string"},
                "n": {"type": "string"}, "u": {"type": "string"}, "v": {"type": "string"},
                "field": {"type": "string"}, "value": SPEC_EXPR_SCHEMA
            }, "required": ["op"], "additionalProperties": False
        }},
        "unsupported": {"type": "array", "maxItems": 8, "items": {"type": "string", "maxLength": 160}}
    },
    "required": ["blocks", "rules", "unsupported"],
    "additionalProperties": False
}

# Trusted runtime, included verbatim in every standalone validator.
ENGINE_RUNTIME = r'''
import ast
import re
from functools import lru_cache

@lru_cache(maxsize=256)
def _expression_tree(text):
    return ast.parse(text, mode="eval").body

def _value(expr, env):
    if type(expr) is int:
        return expr
    def walk(node):
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return node.value
        if isinstance(node, ast.Name):
            v = env[node.id]
            if type(v) is not int:
                raise ValueError("non-scalar expression")
            return v
        if isinstance(node, ast.UnaryOp):
            x = walk(node.operand)
            if isinstance(node.op, ast.UAdd): return x
            if isinstance(node.op, ast.USub): return -x
        if isinstance(node, ast.BinOp):
            a, b = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Add): v = a+b
            elif isinstance(node.op, ast.Sub): v = a-b
            elif isinstance(node.op, ast.Mult): v = a*b
            elif isinstance(node.op, ast.FloorDiv): v = a//b
            elif isinstance(node.op, ast.Mod): v = a%b
            elif isinstance(node.op, ast.Pow) and 0 <= b <= 64: v = a**b
            else: raise ValueError("unsupported operation")
            if abs(v).bit_length() > 4096: raise ValueError("oversized expression")
            return v
        raise ValueError("unsupported expression")
    return walk(_expression_tree(str(expr)))

def _connected(n, u, v):
    if n < 1 or len(u) != len(v) or len(u) < n-1:
        return False
    parent = list(range(n+1))
    size = [1]*(n+1)
    components = n
    def root(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for a,b in zip(u,v):
        if not (1 <= a <= n and 1 <= b <= n):
            return False
        x,y = root(a),root(b)
        if x != y:
            if size[x] < size[y]: x,y = y,x
            parent[y] = x
            size[x] += size[y]
            components -= 1
    return components == 1

def _tournament2(scores):
    n = len(scores)
    total = 0
    for k,s in enumerate(sorted(scores),1):
        if not 0 <= s <= 2*(n-1):
            return False
        total += s
        if total < k*(k-1):
            return False
    return total == n*(n-1)

def _rule(rule, env):
    op = rule["op"]
    if op == "input_bytes_max": return True  # checked against original bytes before parsing
    if op == "different":
        a,b = env[rule["a"]],env[rule["b"]]
        if isinstance(a,list) and isinstance(b,list):
            return len(a)==len(b) and all(x!=y for x,y in zip(a,b))
        return not isinstance(a,list) and not isinstance(b,list) and a!=b
    if op == "connected_undirected":
        return _connected(env[rule["n"]],env[rule["u"]],env[rule["v"]])
    a = env[rule["field"]]
    if op == "unique": return len(a)==len(set(a))
    if op == "nonincreasing": return all(x>=y for x,y in zip(a,a[1:]))
    if op == "nondecreasing": return all(x<=y for x,y in zip(a,a[1:]))
    if op == "sum_eq": return sum(a)==_value(rule["value"],env)
    if op == "tournament2": return _tournament2(a)
    return False

def _validate_spec(data, spec):
    if not isinstance(data,str): return False
    for r in spec["rules"]:
        if r["op"] == "input_bytes_max" and len(data.encode("utf-8")) > r["value"]:
            return False
    # Explicit lines: permit CRLF and an optional final newline, but not extra
    # records, other line separators, or Python-specific integer spellings.
    data = data.replace("\r\n","\n")
    if "\r" in data: return False
    lines = data.split("\n")
    if lines and lines[-1]=="": lines.pop()
    line_index = 0
    env = {}
    for block in spec["blocks"]:
        repeat_expr = block.get("repeat",1)
        repeat = _value(repeat_expr,env)
        if repeat < 0 or repeat > len(lines)-line_index: return False
        for f in block["fields"]:
            if repeat_expr != 1 or f.get("count",1) != 1:
                env[f["name"]] = []
        for _ in range(repeat):
            line = lines[line_index]
            line_index += 1
            if re.search(r"[^\S \t]",line): return False
            tokens = line.split()
            pos = 0
            for f in block["fields"]:
                name = f["name"]
                count_expr = f.get("count",1)
                count = _value(count_expr,env)
                if count < 0 or count > len(tokens)-pos: return False
                values = tokens[pos:pos+count]
                pos += count
                if f["kind"] == "int":
                    lo = _value(f["min"],env) if f.get("min") is not None else None
                    hi = _value(f["max"],env) if f.get("max") is not None else None
                    parsed = []
                    for x in values:
                        if not re.fullmatch(r"[+-]?[0-9]+",x): return False
                        z = int(x)
                        if (lo is not None and z<lo) or (hi is not None and z>hi): return False
                        parsed.append(z)
                    values = parsed
                elif f["kind"] == "decimal":
                    max_digits = _value(f["max_digits"],env)
                    for x in values:
                        if not re.fullmatch(r"[+-]?[0-9]+",x): return False
                        if len(x.lstrip("+-")) > max_digits: return False
                    # Keep arbitrarily large decimals as strings; do not use int().
                else:
                    lo = _value(f["min_length"],env) if f.get("min_length") is not None else None
                    hi = _value(f["max_length"],env) if f.get("max_length") is not None else None
                    enum = f.get("enum")
                    alphabet = set(f["alphabet"]) if "alphabet" in f else None
                    for x in values:
                        if (lo is not None and len(x)<lo) or (hi is not None and len(x)>hi): return False
                        if enum is not None and x not in enum: return False
                        if alphabet is not None and any(c not in alphabet for c in x): return False
                if repeat_expr == 1 and count_expr == 1:
                    env[name] = values[0]
                else:
                    env[name].extend(values)
            if pos != len(tokens): return False
    if line_index != len(lines): return False
    return all(_rule(r,env) for r in spec["rules"])

def validate(data: str) -> bool:
    try:
        return _validate_spec(data, SPEC)
    except (ValueError,TypeError,KeyError,IndexError,ArithmeticError,OverflowError):
        return False
'''

def _check_expr(expr, scalars):
    if type(expr) is int:
        if abs(expr).bit_length() > 4096: raise ValueError("oversized literal")
        return
    if not isinstance(expr,str) or len(expr)>120: raise ValueError("invalid expression")
    tree = ast.parse(expr,mode="eval")
    allowed = (ast.Expression,ast.Constant,ast.Name,ast.Load,ast.BinOp,ast.UnaryOp,
               ast.Add,ast.Sub,ast.Mult,ast.FloorDiv,ast.Mod,ast.Pow,ast.UAdd,ast.USub)
    for n in ast.walk(tree):
        if not isinstance(n,allowed): raise ValueError("unsupported expression: "+expr)
        if isinstance(n,ast.Constant) and type(n.value) is not int: raise ValueError("noninteger expression")
        if isinstance(n,ast.Name) and n.id not in scalars: raise ValueError("undefined scalar: "+n.id)

def validate_schema(spec):
    """Reject malformed/unsupported DSL instead of guessing or silently dropping checks."""
    if set(spec) != {"blocks","rules","unsupported"}:
        raise ValueError("expected blocks, rules, unsupported")
    if not isinstance(spec["unsupported"],list) or not all(isinstance(x,str) and x.strip() for x in spec["unsupported"]):
        raise ValueError("unsupported must be a list of descriptions")
    if not isinstance(spec["blocks"],list) or not 1<=len(spec["blocks"])<=100:
        raise ValueError("invalid blocks")
    if not isinstance(spec["rules"],list) or len(spec["rules"])>100:
        raise ValueError("invalid rules")
    fields, scalars = {},set()
    for block in spec["blocks"]:
        if not isinstance(block,dict) or set(block)-{"repeat","fields"} or not isinstance(block.get("fields"),list) or not block["fields"]:
            raise ValueError("invalid block")
        repeat = block.get("repeat",1)
        _check_expr(repeat,scalars)
        if type(repeat) is int and repeat<0: raise ValueError("negative repeat")
        for f in block["fields"]:
            if not isinstance(f,dict): raise ValueError("invalid field")
            name = f.get("name")
            if not isinstance(name,str) or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*",name) or name in fields:
                raise ValueError("invalid or duplicate field")
            kind = f.get("kind")
            allowed = {"name","kind","count"}
            if kind=="int": allowed |= {"min","max"}
            elif kind=="word": allowed |= {"min_length","max_length","enum","alphabet"}
            elif kind=="decimal":
                allowed |= {"max_digits"}
                if "max_digits" not in f: raise ValueError("decimal requires max_digits")
                _check_expr(f["max_digits"],scalars)
                if type(f["max_digits"]) is int and f["max_digits"]<1: raise ValueError("invalid max_digits")
            else: raise ValueError("unsupported field kind")
            if set(f)-allowed: raise ValueError("unknown field properties")
            count = f.get("count",1)
            _check_expr(count,scalars)
            if type(count) is int and count<0: raise ValueError("negative count")
            for key in ("min","max","min_length","max_length"):
                if f.get(key) is not None: _check_expr(f[key],scalars)
            for a,b in (("min","max"),("min_length","max_length")):
                if type(f.get(a)) is int and type(f.get(b)) is int and f[a]>f[b]:
                    raise ValueError("reversed bounds")
            if "enum" in f and (not isinstance(f["enum"],list) or not f["enum"] or not all(isinstance(x,str) and x and not any(c.isspace() for c in x) for x in f["enum"])):
                raise ValueError("invalid enum")
            if "alphabet" in f and not isinstance(f["alphabet"],str): raise ValueError("invalid alphabet")
            scalar = repeat==1 and count==1
            fields[name]=(kind,scalar)
            if scalar and kind=="int": scalars.add(name)
    for r in spec["rules"]:
        if not isinstance(r,dict): raise ValueError("invalid rule")
        op = r.get("op")
        if op=="input_bytes_max":
            if set(r)!={"op","value"} or type(r["value"]) is not int or r["value"]<1:
                raise ValueError("invalid input byte limit")
        elif op=="different":
            if set(r)!={"op","a","b"} or r["a"] not in fields or r["b"] not in fields or fields[r["a"]]!=fields[r["b"]] or fields[r["a"]][0]=="decimal":
                raise ValueError("invalid different rule")
        elif op=="connected_undirected":
            if set(r)!={"op","n","u","v"} or fields.get(r["n"])!=("int",True) or fields.get(r["u"])!=("int",False) or fields.get(r["v"])!=("int",False):
                raise ValueError("invalid connectivity rule")
        elif op in {"unique","nonincreasing","nondecreasing","sum_eq","tournament2"}:
            keys={"op","field"} | ({"value"} if op=="sum_eq" else set())
            if set(r)!=keys or r["field"] not in fields or fields[r["field"]][1]:
                raise ValueError("invalid array rule")
            if fields[r["field"]][0]=="decimal" or (op!="unique" and fields[r["field"]][0]!="int"): raise ValueError("integer array required")
            if op=="sum_eq": _check_expr(r["value"],scalars)
        else: raise ValueError("unsupported rule: "+str(op))
    return spec

def compile_spec(spec):
    validate_schema(spec)
    return ENGINE_RUNTIME + "\nSPEC = " + repr(spec) + "\n"

def _expr_key(s):
    try:
        tree=ast.parse(str(s).strip(),mode="eval")
        # Fold integer-only expressions using the same restricted syntax;
        # do not execute model-generated code.
        def fold(node):
            if isinstance(node,ast.Constant) and type(node.value) is int: return node.value
            if isinstance(node,ast.UnaryOp) and isinstance(node.op,(ast.USub,ast.UAdd)):
                x=fold(node.operand); return -x if isinstance(node.op,ast.USub) else x
            if isinstance(node,ast.BinOp):
                a,b=fold(node.left),fold(node.right)
                if isinstance(node.op,ast.Add): return a+b
                if isinstance(node.op,ast.Sub): return a-b
                if isinstance(node.op,ast.Mult): return a*b
                if isinstance(node.op,ast.Pow) and 0<=b<=64 and abs(a).bit_length()<=128: return a**b
            raise ValueError
        try: return ("int",fold(tree.body))
        except (ValueError,TypeError): return ("ast",ast.dump(tree,include_attributes=False))
    except (SyntaxError,ValueError): return ("text",str(s).strip())

def _source_resolver(spec, doc):
    """Match identifiers without merging distinct source variables."""
    fields = {f["name"]: (f, b) for b in spec["blocks"] for f in b["fields"]}
    def base(x):
        return re.sub(r"_[ij]$", "", x)
    source = {}
    for formula in doc["hints"]["static_evidence"]["normalized_math"]:
        for token in re.findall(r"(?<![A-Za-z_0-9])[A-Za-z_][A-Za-z_0-9]*", formula):
            root = base(token)
            source.setdefault(root.casefold(), set()).add(root)
    def is_array(key):
        f, b = fields[key]
        return b.get("repeat", 1) != 1 or f.get("count", 1) != 1
    def resolve(x):
        x = x.strip()
        if x in fields:
            return x
        root = base(x)
        indexed = root != x
        # A base-name match is only valid for an array.
        if indexed and root in fields and is_array(root):
            return root
        # If both N and n occur in the statement, do not alias one to the other.
        if len(source.get(root.casefold(), ())) > 1:
            return None
        matches = [key for key in fields if key.casefold() == x.casefold()]
        if indexed:
            matches += [key for key in fields if key.casefold() == root.casefold() and is_array(key)]
        matches = list(set(matches))
        return matches[0] if len(matches) == 1 else None
    def expression(text):
        # Rewrite identifiers in the source expression only, not the candidate.
        try:
            tree = ast.parse(str(text).strip(), mode="eval")
        except (ValueError, SyntaxError):
            return text
        class Remap(ast.NodeTransformer):
            def visit_Name(self, node):
                key = resolve(node.id)
                if key is not None:
                    return ast.copy_location(ast.Name(id=key, ctx=node.ctx), node)
                return node
        return ast.unparse(Remap().visit(tree))
    return resolve, expression


def _explicit_format_facts(doc):
    """Recognize only narrow, explicit statement forms; no inference from samples."""
    text = doc["input"]
    facts = {}
    last = re.findall(r"(?i)последняя строка(?: входных данных)? содержит\s+\$([A-Za-z_][A-Za-z_0-9]*)\$\s+целых чисел", text)
    if len(last) == 1:
        facts["last_line_count"] = last[0]
    length = re.findall(r"(?i)длина каждого (?:имени|слова) не превосходит\s+(\d+)\s+символов", text)
    if len(length) == 1:
        facts["word_max_length"] = int(length[0])
    rows = re.findall(r"(?i)следующие\s+\$([A-Za-z_][A-Za-z_0-9]*)\$\s+строк(?:ах|и|а)?\s+содержат\s+по одному целому числу", text)
    digits = re.findall(r"(?i)размер каждого числа не превосходит\s+(\d+)\s+цифр в десятичном представлении", text)
    if len(rows) == len(digits) == 1:
        facts["decimal_rows"] = (rows[0], int(digits[0]))
    sizes = re.findall(r"(?i)размер входа не превышает\s+(\d+)\s*(Мб|МиБ|Кб|КиБ|байт(?:а|ов)?)\b", text)
    if len(sizes) == 1:
        amount, unit = sizes[0]
        unit = unit.lower()
        # Legacy Russian contest statements use Мб/Кб for binary file sizes.
        # This is an explicit convention, not a claim that the source defines it.
        factor = 1048576 if unit in ("мб", "миб") else 1024 if unit in ("кб", "киб") else 1
        facts["byte_limit"] = int(amount) * factor
        if unit in ("мб", "кб"):
            facts["byte_unit_convention"] = "Legacy Мб/Кб interpreted as binary bytes (MiB/KiB)"
    return facts


def normalize_spec(raw, doc):
    """Apply narrowly source-supported corrections; retain every ambiguous requirement."""
    spec = copy.deepcopy(validate_schema(raw))
    changes = []
    facts = _explicit_format_facts(doc)
    resolve, expression = _source_resolver(spec, doc)
    blocks = spec["blocks"]
    if "last_line_count" in facts:
        count = resolve(facts["last_line_count"])
        block = blocks[-1]
        if count and block.get("repeat", 1) == count and len(block["fields"]) == 1:
            f = block["fields"][0]
            if f["kind"] == "int" and f.get("count", 1) == 1:
                # The statement explicitly says the final line contains all k integers.
                block.pop("repeat", None)
                f["count"] = count
                changes.append({"kind":"last_line_layout","field":f["name"],"count":count})
    words = [f for b in blocks for f in b["fields"] if f["kind"] == "word"]
    if "word_max_length" in facts and len(words) == 1:
        f = words[0]
        cap = facts["word_max_length"]
        if f.get("max_length") is None:
            f["max_length"] = cap
            changes.append({"kind":"word_max_length","field":f["name"],"value":cap})
    if "decimal_rows" in facts:
        name, cap = facts["decimal_rows"]
        count = resolve(name)
        matches = [b for b in blocks if count and b.get("repeat",1)==count and len(b["fields"])==1
                   and b["fields"][0].get("count",1)==1]
        if len(matches)==1:
            f = matches[0]["fields"][0]
            compatible_word = (f["kind"]=="word" and "alphabet" not in f and "enum" not in f
                               and f.get("min_length") in (None,1)
                               and (f.get("max_length") is None or _expr_key(f["max_length"])==("int",cap)))
            compatible_int = f["kind"]=="int" and f.get("min") is None and f.get("max") is None
            if (compatible_word or compatible_int) and not any(
                f["name"] in (r.get("field"),r.get("a"),r.get("b"),r.get("n"),r.get("u"),r.get("v"))
                for r in spec["rules"]):
                key = f["name"]
                f.clear()
                f.update(name=key,kind="decimal",max_digits=cap)
                changes.append({"kind":"decimal_digits","field":key,"value":cap})
    if "byte_limit" in facts:
        cap = facts["byte_limit"]
        existing = [r for r in spec["rules"] if r["op"]=="input_bytes_max"]
        if not existing:
            spec["rules"].append({"op":"input_bytes_max","value":cap})
            changes.append({"kind":"input_bytes_max","value":cap,
                            "convention":facts.get("byte_unit_convention")})
        if any(r["op"]=="input_bytes_max" and r["value"]==cap for r in spec["rules"]):
            # Remove only the specific unsupported requirement now implemented.
            remaining = []
            for item in spec["unsupported"]:
                m = re.fullmatch(r"(?i)(?:total )?input size\s*<=\s*(\d+)\s*(MB|MiB|KB|KiB|bytes?)\.?\s*",item.strip())
                if m:
                    value, unit = m.groups()
                    factor = 1048576 if unit.lower() in ("mb","mib") else 1024 if unit.lower() in ("kb","kib") else 1
                    if int(value)*factor==cap:
                        changes.append({"kind":"resolved_unsupported","requirement":item})
                        continue
                remaining.append(item)
            spec["unsupported"] = remaining
    return validate_schema(spec), changes


def static_audit(spec, doc, statement):
    """Independent source-evidence checks. A clean audit is not proof of completeness."""
    fields={f["name"]:f for b in spec["blocks"] for f in b["fields"]}
    rules=spec["rules"]
    name, source_expression = _source_resolver(spec, doc)
    issues=[]
    checked=[]
    for a,op,b in doc["hints"]["static_evidence"]["explicit_inequalities"]:
        na,nb=name(a),name(b)
        # One field versus a constant or scalar expression. For dynamic
        # bounds prefer array field as the bounded operand if identifiable.
        possibilities=[]
        if nb and op in ("<","<="): possibilities.append((nb,"min",a,op=="<"))
        if na and op in ("<","<="): possibilities.append((na,"max",b,op=="<"))
        if na and op in (">",">="): possibilities.append((na,"min",b,op==">"))
        if nb and op in (">",">="): possibilities.append((nb,"max",a,op==">"))
        if not possibilities:
            issues.append(f"Unmapped explicit source inequality: {a} {op} {b}")
            continue
        def matches(p):
            n,k,v,strict=p
            if fields[n].get(k) is None: return False
            want=_expr_key(source_expression(v))
            if strict:
                if want[0]!="int": return False
                want=("int",want[1]+(1 if k=="min" else -1))
            return _expr_key(fields[n][k])==want
        if any(matches(p) for p in possibilities):
            checked.append(f"{a} {op} {b}")
        else:
            issues.append(f"Explicit source inequality not represented exactly: {a} {op} {b}")
    for formula in doc["hints"]["static_evidence"]["normalized_math"]:
        m=re.fullmatch(r"\s*([A-Za-z_][A-Za-z_0-9]*)\s*!=\s*([A-Za-z_][A-Za-z_0-9]*)\s*",formula)
        if m:
            a,b=map(name,m.groups())
            if a and b and any(r["op"]=="different" and {r["a"],r["b"]}=={a,b} for r in rules):
                checked.append(formula)
            else: issues.append("Explicit distinctness missing: "+formula)
    for match in re.finditer(r"(?i)(?:все|оба)\s+(?:эти\s+)?числа\s+не\s+превышают\s+\$([^$]+)\$",doc["input"]):
        bound=normalize(match.group(1))
        for n,f in fields.items():
            if f["kind"]=="int":
                if f.get("max") is None or _expr_key(f["max"])!=_expr_key(bound):
                    issues.append(f"Universal explicit upper bound missing for {n}: {bound}")
                else: checked.append(f"{n} <= {bound} (universal bound)")
    if re.search(r"(?i)в единственной строке|in the only line|in a single line",doc["input"]):
        if len(spec["blocks"])!=1 or spec["blocks"][0].get("repeat",1)!=1:
            issues.append("Explicit single-line input format is not represented")
        else: checked.append("explicit single-line format")
    text=doc["input"].lower()
    guarantees="\n".join(doc["hints"]["static_evidence"]["guarantee_evidence_any_section"]).lower()
    requirements=[
        (bool(re.search(r"граф\s+связен|graph\s+is\s+connected",guarantees)),"connected_undirected","explicit undirected graph connectivity"),
        (bool(re.search(r"каждое следующее число не больше предыдущего|non[- ]?increasing",text)),"nonincreasing","explicit nonincreasing order"),
        (bool(re.search(r"каждое следующее число не меньше предыдущего|non[- ]?decreasing",text)),"nondecreasing","explicit nondecreasing order"),
        (bool(re.search(r"реальному турниру|valid tournament|possible tournament",guarantees) and re.search(r"за победу[^.\n]*2[^.\n]*ничью[^.\n]*1[^.\n]*поражение[^.\n]*0",statement.lower())),"tournament2","explicit two-point round-robin feasibility"),
    ]
    for present,op,description in requirements:
        if present:
            if any(r["op"]==op for r in rules): checked.append(description)
            else: issues.append("Required semantic operation missing: "+description)
    facts = _explicit_format_facts(doc)
    if "last_line_count" in facts:
        count = name(facts["last_line_count"])
        last = spec["blocks"][-1]
        good = count and last.get("repeat",1)==1 and len(last["fields"])==1 and last["fields"][0]["kind"]=="int" and last["fields"][0].get("count",1)==count
        if good: checked.append("explicit final-line integer count")
        else: issues.append("Explicit final-line integer count not represented")
    if "word_max_length" in facts:
        words = [f for f in fields.values() if f["kind"]=="word"]
        if len(words)==1 and _expr_key(words[0].get("max_length"))==("int",facts["word_max_length"]):
            checked.append("explicit word length maximum")
        else: issues.append("Explicit word length maximum not represented")
    if "decimal_rows" in facts:
        source_name, cap = facts["decimal_rows"]
        count = name(source_name)
        matches = [b for b in spec["blocks"] if count and b.get("repeat",1)==count and len(b["fields"])==1]
        if len(matches)==1 and matches[0]["fields"][0]["kind"]=="decimal" and _expr_key(matches[0]["fields"][0]["max_digits"])==("int",cap) and matches[0]["fields"][0].get("count",1)==1:
            checked.append("explicit decimal digit limit and row format")
        else: issues.append("Explicit decimal digit limit and row format not represented")
    if "byte_limit" in facts:
        limits = [r["value"] for r in rules if r["op"]=="input_bytes_max"]
        if limits and all(v==facts["byte_limit"] for v in limits):
            checked.append("explicit total input byte limit")
        else: issues.append("Explicit input byte limit not represented")
    return {"checked":checked,"issues":issues,"coverage_is_partial":True}

def stress_contract(spec, audit, ready):
    # Reusable declarative data, not a second generator. The existing generator
    # can consume bounds, dimensions and semantic requirements independently.
    return {"version":1,"status":"compiled_checked" if ready else "unverified",
            "blocks":spec.get("blocks",[]),"rules":spec.get("rules",[]),
            "requires_independent_validation":True,
            "unsupported":spec.get("unsupported",[]),"audit_issues":audit.get("issues",[]),
            "notes":["Generate full stdin using declared line blocks and bounds.",
                     "Use appropriate existing templates for semantic rules.",
                     "All inputs must pass the standalone validator. The contract is not an independent oracle."]}


def build_validator(raw, statement, samples=()):
    """Compile and statically audit; installation must still use Docker smoke."""
    doc = read_document(statement, samples, infer_template=False)
    spec, changes = normalize_spec(raw, doc)
    audit = static_audit(spec, doc, statement)
    if spec["unsupported"] or audit["issues"]:
        raise ValueError("unresolved validator specification: " +
                         "; ".join(spec["unsupported"] + audit["issues"])[:800])
    source = compile_spec(spec) + '\nif __name__ == "__main__":\n    import sys\n    print("VALID" if validate(sys.stdin.read()) else "INVALID")\n'
    contract = stress_contract(spec, audit, False)
    contract["status"] = "provisional"
    contract["normalizations"] = changes
    return source, contract


def setup_spec_instructions():
    """Adapt the standalone prompt to the existing combined setup response."""
    return ("For the requested validator, return validator_spec as a JSON OBJECT, "
            "not a Python string. Other requested fields stay at the top level. "
            "The following instructions describe the value of validator_spec only. "
            + SPEC_PROMPT.replace("Return only the JSON object. Keep it compact.",
                                  "Keep the specification compact.") +
            " If a constraint is unsupported, report it honestly; never weaken the specification. "
            "Keep the outer setup response a single JSON object.")


def compact_evidence(statement, samples):
    doc = read_document(statement, samples)
    hints = doc["hints"]
    static = hints["static_evidence"]
    return {"sample_line_widths": hints["sample_line_widths"][:4],
            "template_generator": hints.get("template_generator"),
            "inequalities": static["explicit_inequalities"],
            "guarantees": static["guarantee_evidence_any_section"]}


def _digest_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def contract_path(judge_folder, code):
    return Path(judge_folder) / ("constraint-" + _digest_text(code) + ".json")


def load_contract(run_root, task):
    """Only provide the contract belonging to the current shared validator.
    Replaced/legacy/supplied validators must never receive stale constraints.
    """
    if not hasattr(task, "supplied") or "validator" in task.supplied:
        return None
    try:
        folder = Path(run_root) / "judges" / task.id
        shared = json.loads((folder / ("shared-" + task.judge_hash + ".json")).read_text())
        revision = shared["judge_revision"]
        if not isinstance(revision, str) or not re.fullmatch(r"[a-f0-9]{64}", revision):
            return None
        raw = (folder / (revision + ".json")).read_bytes()
        if hashlib.sha256(raw).hexdigest() != revision:
            return None
        code = json.loads(raw)["validator"]["code"]
        contract = json.loads(contract_path(folder, code).read_text())
        if contract.get("validator_sha256") != _digest_text(code):
            return None
        # Avoid injecting unbounded metadata into a generator request.
        data = {k: contract[k] for k in ("status", "blocks", "rules", "unsupported")
                if k in contract}
        if len(json.dumps(data, ensure_ascii=False)) > 10000:
            return None
        data["note"] = "Advisory input constraints; original statement is authoritative."
        return data
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
