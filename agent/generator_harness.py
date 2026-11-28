"""Trusted generator adapter, executed only inside the existing Docker sandbox."""
import ast
import contextlib
import inspect
import io
import json
import sys
import traceback
import types

MAX_BYTES = 8_000_000


def source_text(code):
    """Accept valid source first; decode one observable transport layer only."""
    try:
        ast.parse(code)
        return code, None
    except SyntaxError as original:
        candidates = []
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
    if request.get("mode") == "inspect":
        return {"status": "source_ok", "source": code, "normalization": normalization}
    seed, count = request["seed"], request["count"]
    scope = {"__name__": "__main__", "seed": seed, "count": count}
    if request.get("library") is not None:
        stress = types.ModuleType("stress")
        exec(compile(request["library"], "stress_templates.py", "exec"), stress.__dict__)
        scope["stress"] = stress
        sys.modules["stress"] = stress
    initial = Capture()
    with contextlib.redirect_stdout(initial):
        exec(compile(code, "generator.py", "exec"), scope)
    names = [name for name in ("generate", "generate_input", "generate_cases") if callable(scope.get(name))]
    if "generate" in names:
        names = ["generate"]
    if len(names) > 1:
        raise ValueError("ambiguous generator functions; define only generate(seed, count)")
    mode = "script_stdout"
    if names:
        name = names[0]
        function = scope[name]
        signature = inspect.signature(function)
        kwargs = {}
        if "profile_mode" in request:
            if "mode" not in signature.parameters:
                raise ValueError("explicit mode requires generate(seed,count,size=None,mode='random')")
            kwargs["mode"]=request["profile_mode"]
        if "size" in request:
            # Explicit size is opt-in. Never silently drop it on a legacy function.
            if "size" not in signature.parameters:
                raise ValueError("explicit size requires generate(seed,count,size=None)")
            args = (seed, count)
            kwargs["size"] = request["size"]
            signature.bind(*args, **kwargs)
        elif kwargs:
            args=(seed,count)
            signature.bind(*args,**kwargs)
        else:
            try:
                signature.bind(seed, count)
                args = (seed, count)
            except TypeError:
                signature.bind()
                args = ()
        printed = Capture()
        with contextlib.redirect_stdout(printed):
            cases = function(*args, **kwargs)
        mode = "function_return"
        if cases is None:
            cases = json.loads(printed.getvalue() or initial.getvalue())
            mode = "function_stdout"
        function_info = {"function": name, "seed_parameters": bool(args)}
    else:
        if "profile_mode" in request:
            raise ValueError("explicit mode requires a generate function with mode parameter")
        if "size" in request:
            raise ValueError("explicit size requires generate(seed,count,size=None)")
        try:
            cases = json.loads(initial.getvalue())
        except ValueError:
            raise ValueError("no generate(seed,count) return value or JSON printed to stdout") from None
        function_info = {}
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
