"""Trusted coverage harness. Run inside sandbox.run_script, never on host inputs."""
import dis
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types

MAX_REPORT = 4 * 1024 * 1024


def python_trace(source, report):
    """Trace conditional bytecode jumps and source lines (CPython)."""
    text = Path(source).read_text(encoding="utf-8")
    root = compile(text, source, "exec")
    inventory = {}
    all_lines = set()
    branches = {}
    hit_lines = set()
    hit_branches = set()
    pending = {}

    def visit(code, path):
        instructions = list(dis.get_instructions(code))
        jumps = {}
        line = code.co_firstlineno
        for i, ins in enumerate(instructions):
            if ins.starts_line is not None:
                line = ins.starts_line
                if line > 0 and ins.opname not in ("RESUME", "RETURN_GENERATOR"):
                    all_lines.add(line)
            if (("JUMP" in ins.opname and "IF" in ins.opname)
                    or ins.opname == "FOR_ITER") and i + 1 < len(instructions):
                position = getattr(ins, "positions", None)
                loc = getattr(position, "lineno", None) or line
                if loc <= 0:
                    continue
                key = f"py:{path}:{ins.offset}"
                jumps[ins.offset] = (key, instructions[i+1].offset)
                for direction in ("jump", "fallthrough"):
                    branches[key+":"+direction] = loc
        inventory[id(code)] = jumps
        for i, value in enumerate(code.co_consts):
            if isinstance(value, types.CodeType):
                visit(value, f"{path}.{i}")

    visit(root, "0")

    def trace(frame, event, arg):
        code_id = id(frame.f_code)
        if code_id not in inventory:
            return None
        fid = id(frame)
        if event == "call":
            frame.f_trace_opcodes = True
        elif event == "line" and frame.f_lineno > 0:
            hit_lines.add(frame.f_lineno)
        elif event == "opcode":
            prior = pending.pop(fid, None)
            if prior:
                key, fallthrough = prior
                direction = "fallthrough" if frame.f_lasti == fallthrough else "jump"
                hit_branches.add(key+":"+direction)
            current = inventory[code_id].get(frame.f_lasti)
            if current:
                pending[fid] = current
        elif event in ("return", "exception"):
            pending.pop(fid, None)
        return trace

    sys.argv = [source]
    sys.path.insert(0, str(Path(source).parent))
    try:
        # CPython 3.12 requires at least one frame to request opcode events first.
        sys._getframe().f_trace_opcodes = True
        sys.settrace(trace)
        exec(root, {"__name__":"__main__", "__file__":source, "__package__":None})
    finally:
        sys.settrace(None)
        data = {"lines":sorted(all_lines | hit_lines), "hit_lines":sorted(hit_lines),
                "branches":[{"id":k,"line":v,"hit":k in hit_branches} for k,v in sorted(branches.items())]}
        Path(report).write_text(json.dumps(data),encoding="utf-8")


def read_json(path, compressed=False):
    # Reports are produced in the isolated container, and still untrusted.
    if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_REPORT:
        raise ValueError("missing or oversized report")
    opener = gzip.open if compressed else open
    with opener(path, "rb") as f:
        data = f.read(MAX_REPORT+1)
    if len(data)>MAX_REPORT:
        raise ValueError("oversized report")
    return json.loads(data)


def parse_gcov(data):
    lines = set()
    hits = set()
    branches = []
    row_ids = {}
    for file in data.get("files", []):
        if Path(file.get("file","")).name != "main.cpp":
            continue
        for row in file.get("lines", []):
            line = int(row["line_number"])
            lines.add(line)
            if row["count"] > 0:
                hits.add(line)
            ordinal = row_ids.get(line, 0)
            row_ids[line] = ordinal + 1
            for i, branch in enumerate(row.get("branches", [])):
                if branch.get("throw", False):
                    continue
                branches.append({"id":f"cpp:{line}:{ordinal}:{i}", "line":line, "hit":branch["count"]>0})
    return {"lines":sorted(lines),"hit_lines":sorted(hits),"branches":branches}


def run_child(cmd, cwd, stdin, timeout):
    try:
        result = subprocess.run(cmd, input=stdin.encode("utf-8"), cwd=cwd,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout)
        return "ok" if result.returncode == 0 else "nonzero_exit"
    except subprocess.TimeoutExpired:
        return "timeout"


def batch(req):
    lang = req["language"]
    results = []
    with tempfile.TemporaryDirectory() as name:
        work = Path(name)
        source = work / ("main.py" if lang == "python" else "main.cpp")
        source.write_text(req["code"],encoding="utf-8")
        if lang == "cpp":
            for cmd in (["g++","-std=c++17","-O0","--coverage","-c","main.cpp","-o","target.o"],
                        ["g++","--coverage","target.o","-o","target"]):
                if run_child(cmd,work,"",30) != "ok":
                    return {"status":"compile_error","runs":[]}
        for stdin in req["inputs"]:
            try:
                if lang == "python":
                    report = work / "python.json"
                    report.unlink(missing_ok=True)
                    status = run_child([sys.executable,"-I","-B",str(Path(__file__).resolve()),
                                        "--trace",str(source),str(report)],work,stdin,req["per_test_timeout"])
                    data = read_json(report)
                else:
                    for old in (work/"target.gcda",work/"target.gcov.json.gz"):
                        old.unlink(missing_ok=True)
                    status = run_child([str(work/"target")],work,stdin,req["per_test_timeout"])
                    if not (work/"target.gcda").is_file():
                        raise ValueError("no gcda data")
                    if run_child(["gcov","-b","-j","target.gcno"],work,"",5) != "ok":
                        raise ValueError("gcov failed")
                    data = parse_gcov(read_json(work/"target.gcov.json.gz",compressed=True))
                if not data["lines"]:
                    raise ValueError("empty coverage report")
                results.append(dict(data,status="observed",execution=status))
            except (OSError,ValueError,TypeError,KeyError) as exc:
                results.append({"status":"unavailable","reason":str(exc)[:200]})
    return {"status":"ok","runs":results}


if __name__ == "__main__":
    if len(sys.argv)>1 and sys.argv[1]=="--trace":
        python_trace(sys.argv[2],sys.argv[3])
    else:
        try:
            print(json.dumps(batch(json.load(sys.stdin)),ensure_ascii=True))
        except Exception as exc:
            print(json.dumps({"status":"error","reason":str(exc)[:200],"runs":[]}))
