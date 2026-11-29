"""Trusted generator adapter, executed only inside the existing Docker sandbox."""
import ast
import contextlib
import inspect
import io
import json
import random
import sys
import traceback
import types

MAX_BYTES = 8_000_000


def source_text(code):
    """Accept valid source first; decode one observable transport layer only."""
    try:
        tree=ast.parse(code)
        if (len(tree.body)==1 and isinstance(tree.body[0],ast.Expr)
                and isinstance(tree.body[0].value,ast.Constant)
                and isinstance(tree.body[0].value.value,str)):
            inner=tree.body[0].value.value
            try:
                inner_tree=ast.parse(inner)
                if any(isinstance(n,(ast.FunctionDef,ast.Import,ast.ImportFrom,ast.Assign,ast.For))
                       for n in inner_tree.body):
                    return inner,"quoted_source"
            except SyntaxError:
                pass
        return code, None
    except SyntaxError as original:
        candidates = []
        lines=code.strip().splitlines()
        if len(lines)>=2 and lines[0].strip().casefold()=="python source":
            candidates.append(("\n".join(lines[1:]),"source_label"))
        if len(lines)>=3 and lines[0].strip() in ("```", "```python", "```py") and lines[-1].strip()=="```":
            candidates.append(("\n".join(lines[1:-1]),"complete_python_fence"))
        try:
            decoded=json.loads(code)
            if isinstance(decoded,str):
                candidates.append((decoded,"quoted_source"))
        except ValueError:
            pass
        try:
            candidates.append((json.loads('"' + code + '"'), "json_string_layer"))
        except ValueError:
            pass
        if "\n" not in code and "\\n" in code:
            candidates.append((code.replace("\\n", "\n"), "escaped_source_lines"))
        for candidate, kind in candidates:
            if not isinstance(candidate, str) or candidate == code:
                continue
            try:
                ast.parse(candidate)
                return candidate, kind
            except SyntaxError:
                pass
        raise original


class Capture(io.StringIO):
    def write(self, value):
        if self.tell() + len(value) > MAX_BYTES:
            raise ValueError("generator printed more than 8 million characters")
        return super().write(value)


def main(request):
    code, normalization = source_text(request["code"])
    # A standalone solver often reads input at module scope. Generator stdin
    # is intentionally empty. Detect this specific misuse before execution.
    tree=ast.parse(code)
    def top_reads(node):
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Lambda)):
            return False
        if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id=="input":
            return True
        return any(top_reads(ch) for ch in ast.iter_child_nodes(node))
    if top_reads(tree):
        raise ValueError("generator reads stdin at module scope; return a list of complete stdin strings from generate(seed,count), not the solution")
    if request.get("mode") == "inspect":
        return {"status": "source_ok", "source": code, "normalization": normalization}
    seed, count = request["seed"], request["count"]
    scope = {"__name__": "__main__", "seed": seed, "count": count}
    if request.get("library") is not None:
        stress = types.ModuleType("stress")
        exec(compile(request["library"], "stress_templates.py", "exec"), stress.__dict__)
        scope["stress"] = stress
        sys.modules["stress"] = stress
    random.seed(seed)
    initial = Capture()
    with contextlib.redirect_stdout(initial):
        exec(compile(code, "generator.py", "exec"), scope)
    names = [name for name in ("generate", "generate_input", "generate_cases",
                               "gen", "gen_case", "generate_case", "gen_input")
             if callable(scope.get(name))]
    canonical=[name for name in names if name in ("generate","generate_input","generate_cases")]
    if "generate" in names:
        names=["generate"]
    elif canonical:
        names=canonical
    if len(names) > 1:
        raise ValueError("ambiguous generator functions; define only generate(seed, count)")
    mode = "script_stdout"
    if names:
        name = names[0]
        function = scope[name]
        signature = inspect.signature(function)
        kwargs = {}
        supported=[k for k in ("size","mode") if k in signature.parameters]
        if "profile_mode" in request:
            if "mode" not in supported:
                raise ValueError("explicit mode requires generate(seed,count,size=None,mode='random'); omit mode for this generator")
            kwargs["mode"]=request["profile_mode"]
        if "size" in request:
            if "size" not in supported:
                raise ValueError("explicit size requires generate(seed,count,size=None); omit size for this generator")
            kwargs["size"]=request["size"]
        # The canonical contract remains generate(seed,count). Common
        # single-case aliases may take a seed or no arguments. Never split
        # arbitrary multiline stdout into independent tests.
        single_arity=False
        for args in ((seed,count),(seed,),()):
            try:
                signature.bind(*args,**kwargs)
                single_arity=len(args)<2
                break
            except TypeError:
                continue
        else:
            raise ValueError("define generate(seed,count,size=None,mode='random') or a single-case gen(seed)")
        if kwargs and single_arity:
            raise ValueError("explicit size/mode requires generate(seed,count,size=None,mode='random')")
        printed = Capture()
        with contextlib.redirect_stdout(printed):
            cases = function(*args, **kwargs)
            if isinstance(cases,str):
                if single_arity:
                    values=[cases]
                    for i in range(1,count):
                        random.seed((seed+i)%(2**31))
                        next_args=((seed+i)%(2**31),) if args else ()
                        item=function(*next_args,**kwargs)
                        if not isinstance(item,str):
                            raise ValueError("single-case generator must return one complete stdin string on every call")
                        values.append(item)
                        if sum(len(x) for x in values)>MAX_BYTES:
                            raise ValueError("generated inputs exceed 8 million characters")
                    cases=values
                else:
                    cases=[cases]
        mode = "function_return"
        if cases is None:
            output=printed.getvalue() or initial.getvalue()
            try:
                cases=json.loads(output)
            except ValueError:
                cases=None
            if not isinstance(cases,list):
                if not output.strip():
                    raise ValueError("generator returned None; return [complete_stdin, ...] or print a JSON list")
                cases=[output]
                mode="raw_stdout_single"
            else:
                mode="function_stdout"
        function_info = {"function": name, "seed_parameters": bool(args),
                         "supported_profiles":supported}
    else:
        if "profile_mode" in request:
            raise ValueError("explicit mode requires a generate function with mode parameter")
        if "size" in request:
            raise ValueError("explicit size requires generate(seed,count,size=None)")
        output=initial.getvalue()
        try:
            cases=json.loads(output)
        except ValueError:
            cases=None
        if not isinstance(cases,list):
            # Explicit list variables are unambiguous. Never split arbitrary
            # multiline stdout: it may be one complete multi-line input.
            lists=[scope[k] for k in ("cases","inputs","tests","results","res")
                   if isinstance(scope.get(k),list) and scope[k]
                   and all(isinstance(x,str) for x in scope[k])]
            unique_lists={id(x):x for x in lists}
            if len(unique_lists)==1:
                cases=next(iter(unique_lists.values()))
                mode="script_list"
            elif output.strip():
                cases=[output]
                mode="raw_stdout_single"
            else:
                raise ValueError("define generate(seed,count) returning a list of complete stdin strings")
        function_info = {"supported_profiles":[]}
    if not isinstance(cases, list) or not cases or len(cases) > 64:
        raise ValueError("generator must return/print a nonempty list of at most 64 stdin strings")
    if any(not isinstance(x, str) for x in cases):
        raise ValueError("generator cases must be strings, not objects or numbers")
    if any(len(x.encode("utf-8")) > 4_000_000 for x in cases):
        raise ValueError("one generated input exceeds 4 million bytes")
    if sum(len(x.encode("utf-8")) for x in cases) > MAX_BYTES:
        raise ValueError("generated inputs exceed 8 million bytes in total")
    unique = list(dict.fromkeys(cases))
    kept = unique[:count]
    info = {"status": "generated", "requested": count, "produced": len(cases),
            "unique": len(unique), "returned": len(kept), "mode": mode,
            "truncated": len(unique) > count, "normalization": normalization, **function_info}
    if "size" in request:
        info["size"] = request["size"]
    if "profile_mode" in request:
        info["requested_mode"] = request["profile_mode"]
    if normalization:
        info["normalized_source"] = code
    return {"cases": kept, "info": info}


if __name__ == "__main__":
    try:
        result = main(json.load(sys.stdin))
    except Exception as exc:
        result = {"status": "generator_error", "error_type": type(exc).__name__,
                  "reason": str(exc)[-1000:]}
        frames = [f for f in traceback.extract_tb(exc.__traceback__) if f.filename == "generator.py"]
        if frames:
            result["line"] = frames[-1].lineno
        elif isinstance(exc, SyntaxError):
            result["line"] = exc.lineno
    print(json.dumps(result, ensure_ascii=True))
