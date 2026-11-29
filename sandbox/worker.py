"""Trusted container supervisor. Untrusted programs run as UID/GID 65534."""
import base64
from collections import OrderedDict
import hashlib
import shutil
import json
import math
import os
import resource
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

UID = 65534
MAX_OUTPUT = 16 * 1024 * 1024
MAX_BINARY = 8 * 1024 * 1024
CACHE = OrderedDict()
CACHE_BYTES = 64 * 1024 * 1024
WORKSPACE = None


def cleanup_children():
    # PID 1 adopts orphaned descendants, including children that call setsid().
    deadline = time.monotonic() + 2
    while True:
        try:
            os.kill(-1, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass
        except ChildProcessError:
            return
        if time.monotonic() >= deadline:
            raise RuntimeError("descendant cleanup failed")
        time.sleep(0.005)


def cached_execute(req):
    diagnostic = req.get("diagnostic")
    if diagnostic and (req["mode"], diagnostic) not in (
        ("cpp", "ubsan"), ("cpp", "asan"), ("python", "python_dev")
    ):
        raise ValueError("invalid diagnostic request")
    if req["mode"] != "cpp":
        return dict(execute(req), stage="run")
    key = hashlib.sha256((req["code"] + "\0" + str(diagnostic)).encode()).hexdigest()
    hit = key in CACHE
    if not hit:
        compiled = execute(dict(mode="compile", code=req["code"], timeout_s=30, memory_mb=768,
                                diagnostic=diagnostic))
        if compiled["status"] != "OK":
            return dict(compiled, stage="compile")
        CACHE[key] = {"binary": compiled["binary"], "warnings": compiled.get("stderr", "")}
        while len(CACHE) > 32 or sum(len(v["binary"]) for v in CACHE.values()) > CACHE_BYTES:
            CACHE.popitem(last=False)
    CACHE.move_to_end(key)
    result = dict(execute(dict(req, binary=CACHE[key]["binary"])), stage="run", compile_cache_hit=hit)
    if diagnostic:
        result["compiler_stderr"] = CACHE[key]["warnings"]
    return result


def oom_events():
    try:
        return int(dict(line.split() for line in
                        Path("/sys/fs/cgroup/memory.events").read_text().splitlines())["oom_kill"])
    except (OSError, ValueError, KeyError):
        return 0


def execute(req):
    mode = req["mode"]
    limit = req["timeout_s"]
    memory = req["memory_mb"]
    diagnostic = req.get("diagnostic")
    name = tempfile.mkdtemp(dir="/tmp")
    try:
        root = Path(name)
        root.chmod(0o755)
        work = root / "work"
        work.mkdir()
        os.chown(work, UID, UID)
        if mode == "compile":
            source = root / "solution.cpp"
            source.write_text(req["code"], encoding="utf-8")
            cmd = ["g++", "-std=c++17", "-O2", "-pipe", "-fmax-errors=3", str(source), "-o", str(work / "program")]
            if diagnostic:
                sanitizers = "address,undefined" if diagnostic == "asan" else "undefined"
                cmd += ["-O1", "-g", "-Wall", "-Wextra", "-fno-omit-frame-pointer",
                        "-fsanitize=" + sanitizers, "-fno-sanitize-recover=all"]
        elif mode == "cpp":
            program = root / "program"
            program.write_bytes(base64.b64decode(req["binary"], validate=True))
            program.chmod(0o555)
            cmd = [str(program)]
        elif mode == "python":
            source = root / "solution.py"
            source.write_text(req["code"], encoding="utf-8")
            cmd = ["/usr/bin/python3", "-B", str(source)]
            if diagnostic == "python_dev":
                cmd = ["/usr/bin/python3", "-I", "-B", "-X", "int_max_str_digits=0", "-X", "dev", "-X", "faulthandler",
                       "/opt/sandbox/python_diagnostic.py", str(source), str(limit)]
        else:
            raise ValueError("unknown mode")

        def limits():
            cpu = max(1, math.ceil(limit))
            resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 1))
            if not (diagnostic == "asan" and mode == "cpp"):
                resource.setrlimit(resource.RLIMIT_AS, (memory * 1024**2,) * 2)
            resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_OUTPUT,) * 2)
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

        before = oom_events()
        start = time.monotonic()
        wall_timeout = False
        with tempfile.TemporaryFile() as inp, tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            inp.write(req.get("stdin", "").encode("utf-8"))
            inp.seek(0)
            env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(work),
                   "LANG": "C.UTF-8", "PYTHONINTMAXSTRDIGITS": "0", "TMPDIR": str(work)}
            if diagnostic:
                env.update(UBSAN_OPTIONS="halt_on_error=1:print_stacktrace=1",
                           ASAN_OPTIONS="detect_leaks=0:halt_on_error=1:allocator_may_return_null=1")
            proc = subprocess.Popen(
                cmd, stdin=inp, stdout=out, stderr=err, cwd=WORKSPACE if WORKSPACE is not None else work,
                env=env,
                user=UID, group=UID, extra_groups=[], start_new_session=True,
                preexec_fn=limits,
            )
            deadline = start + max(3 * limit + 2, 5)
            while True:
                pid, wait_status, usage = os.wait4(proc.pid, os.WNOHANG)
                if pid:
                    break
                if time.monotonic() >= deadline:
                    wall_timeout = True
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    _, wait_status, usage = os.wait4(proc.pid, 0)
                    break
                time.sleep(0.005)
            proc.returncode = os.waitstatus_to_exitcode(wait_status)
            cleanup_children()
            elapsed = time.monotonic() - start
            cpu_s = usage.ru_utime + usage.ru_stime
            peak_mb = usage.ru_maxrss / 1024
            output_limit = any(os.fstat(f.fileno()).st_size >= MAX_OUTPUT for f in (out, err))
            out.seek(0)
            err.seek(0)
            stdout = out.read(MAX_OUTPUT).decode("utf-8", errors="replace")
            stderr = err.read(MAX_OUTPUT).decode("utf-8", errors="replace")

        rc = proc.returncode
        if oom_events() > before or peak_mb > memory:
            status = "MLE"
        elif wall_timeout or cpu_s > limit or rc == -signal.SIGXCPU:
            status = "TLE"
        elif output_limit or rc == -signal.SIGXFSZ:
            status = "OLE"
        elif rc:
            status = "CE" if mode == "compile" else "RE"
        else:
            status = "OK"
        result = dict(status=status, stdout=stdout, stderr=stderr, exit_code=rc,
                      elapsed_s=elapsed, cpu_s=cpu_s, memory_mb=peak_mb,
                      timed_out=status == "TLE", timeout_kind="wall" if wall_timeout else
                      ("cpu" if status == "TLE" else None))
        if mode == "compile" and status == "OK":
            # Never follow compiler-produced symlinks.
            fd = os.open(work / "program", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as binary:
                info = os.fstat(binary.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BINARY:
                    raise ValueError("invalid or oversized executable")
                result["binary"] = base64.b64encode(binary.read(MAX_BINARY + 1)).decode("ascii")
        return result
    finally:
        shutil.rmtree(name)


if __name__ == "__main__":
    if "--workspace" in sys.argv:
        WORKSPACE = Path("/tmp/workspace")
        WORKSPACE.mkdir(mode=0o700)
        os.chown(WORKSPACE, UID, UID)
    for line in sys.stdin:
        try:
            req = json.loads(line)
            if WORKSPACE is not None and req["mode"] != "python":
                raise ValueError("workspace is for Python generators only")
            print(json.dumps(cached_execute(req), ensure_ascii=True), flush=True)
        except Exception as exc:
            print(json.dumps({"status": "ERROR", "stderr": str(exc), "fatal": True}), flush=True)
            break
