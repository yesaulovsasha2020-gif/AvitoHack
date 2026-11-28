"""Trusted diagnostic entry point, executed only inside the sandbox container."""
import ast
import faulthandler
import json
import runpy
import sys


def analyze(code):
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [{"kind": "syntax_error", "line": exc.lineno, "message": exc.msg}]
    findings = []
    roots={alias.asname or alias.name for node in ast.walk(tree) if isinstance(node,ast.ImportFrom)
           and node.module=="math" for alias in node.names if alias.name=="sqrt"}
    modules={alias.asname or alias.name for node in ast.walk(tree) if isinstance(node,ast.Import)
             for alias in node.names if alias.name=="math"}
    for node in ast.walk(tree):
        kind = message = None
        if isinstance(node,ast.Call) and (
            isinstance(node.func,ast.Name) and node.func.id in roots or
            isinstance(node.func,ast.Attribute) and node.func.attr=="sqrt" and
            isinstance(node.func.value,ast.Name) and node.func.value.id in modules):
            kind,message="float_precision","Floating sqrt may round or overflow for large integers. Test legal large values AND near-misses; construct/check roots using exact integer arithmetic. This call alone is not a bug."
        elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)):
            kind, message = "division", "Check whether the denominator can be zero on a valid input."
        elif isinstance(node, ast.Subscript):
            kind, message = "index", "Check index bounds, empty collections and negative indexing."
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
            isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == node.name
            for n in ast.walk(node)
        ):
            kind, message = "recursion", "Check recursion depth on a valid worst-case structure."
        if kind:
            findings.append({"kind": kind, "line": node.lineno, "message": message,
                             "confidence": "static_hint"})
    # Diversity prevents one indexing-heavy line family from hiding recursion.
    chosen = []
    counts = {}
    for finding in sorted(findings, key=lambda x: x["line"]):
        kind = finding["kind"]
        if counts.get(kind, 0) < 3 and len(chosen) < 8:
            chosen.append(finding)
            counts[kind] = counts.get(kind, 0) + 1
    return chosen


if __name__ == "__main__":
    if len(sys.argv) == 1:
        print(json.dumps({"findings": analyze(json.load(sys.stdin)["code"])}))
    else:
        # -X dev enables allocator checks and faulthandler. The timed stack
        # dump is evidence for a suspected loop, never an official TLE verdict.
        faulthandler.dump_traceback_later(max(0.05, float(sys.argv[2]) * 0.75))
        try:
            runpy.run_path(sys.argv[1], run_name="__main__")
        finally:
            faulthandler.cancel_dump_traceback_later()
