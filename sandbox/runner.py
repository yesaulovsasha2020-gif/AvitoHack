"""Persistent Docker workers; public run() keeps the original contract."""
import atexit
import hashlib
import json
import math
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar

MAX_INPUT = 32 * 1024 * 1024
MAX_REPLY = 210 * 1024 * 1024
_IMAGE_LOCK = threading.Lock()
_worker_scope = ContextVar("sandbox_worker_scope", default=None)


@contextmanager
def local_worker(pool, stop, deadline):
    """Use a dedicated cancellable worker for operations in this thread."""
    token = _worker_scope.set((pool, stop, deadline))
    try:
        yield
    finally:
        _worker_scope.reset(token)


def _error(message, **extra):
    return dict(status="ERROR", stdout="", stderr=message, exit_code=None,
                elapsed_s=0.0, cpu_s=0.0, memory_mb=None, timed_out=False, **extra)


def _image_id():
    """Content-addressed image: rebuild only when Dockerfile/worker changes."""
    override = os.environ.get("AVITOHACK_SANDBOX_IMAGE")
    root = Path(__file__).resolve().parent
    sources = {n: (root / n).read_bytes() for n in ("Dockerfile", "worker.py", "python_diagnostic.py")}
    digest = hashlib.sha256(b"".join(n.encode() + b"\0" + s for n, s in sources.items())).hexdigest()[:20]
    tag = override or f"avitohack-sandbox:{digest}"
    with _IMAGE_LOCK:
        inspect = ["docker", "image", "inspect", "--format", "{{.Id}}", tag]
        p = subprocess.run(inspect, capture_output=True, text=True, timeout=15)
        if p.returncode and not override:
            print(f"Building sandbox image {tag} (first use or source change)...", file=sys.stderr, flush=True)
            with tempfile.TemporaryDirectory() as d:
                for name, content in sources.items():
                    (Path(d) / name).write_bytes(content)
                subprocess.run(["docker", "build", "-t", tag, d], stdout=sys.stderr,
                               check=True, timeout=600)
            p = subprocess.run(inspect, capture_output=True, text=True, timeout=15)
        if p.returncode:
            raise RuntimeError(p.stderr.strip() or f"Image unavailable: {tag}")
        return p.stdout.strip()


class _Worker:
    def __init__(self, image, workspace=False):
        self.name = "avitohack-" + uuid.uuid4().hex
        self.workspace = workspace
        self.err = tempfile.TemporaryFile()
        self.process = None
        command = [
            "docker", "run", "--rm", "-i", "--name", self.name, "--pull=never",
            "--network=none", "--ipc=none", "--read-only",
            "--tmpfs", "/tmp:rw,exec,nosuid,nodev,size=128m,mode=0755",
            "--cap-drop=ALL", "--cap-add=CHOWN", "--cap-add=DAC_OVERRIDE",
            "--cap-add=SETUID", "--cap-add=SETGID", "--cap-add=KILL",
            "--security-opt=no-new-privileges", "--pids-limit=64", "--cpus=1",
            "--memory", "2112m", "--memory-swap", "2112m",
            "--ulimit", "nofile=256:256", "--log-driver=none", image,
        ]
        if workspace:
            command.append("--workspace")
        try:
            self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=self.err, bufsize=0)
            os.set_blocking(self.process.stdin.fileno(), False)
            os.set_blocking(self.process.stdout.fileno(), False)
        except Exception:
            self.close()
            raise

    def request(self, request):
        p = self.process
        if p is None or p.poll() is not None:
            raise RuntimeError("Docker worker exited")
        payload = memoryview((json.dumps(request, ensure_ascii=True) + "\n").encode())
        deadline = time.monotonic() + 120 + 3 * request["timeout_s"]
        scope = _worker_scope.get()
        if scope is not None:
            _, stop, end = scope
            deadline = min(deadline, end)
        infd, outfd = p.stdin.fileno(), p.stdout.fileno()

        def remaining():
            left = deadline - time.monotonic()
            if scope is not None and stop.is_set():
                raise TimeoutError("Background sandbox operation cancelled")
            if left <= 0:
                raise TimeoutError("Worker protocol timed out")
            return min(left, .1) if scope is not None else left

        while payload:
            if not select.select([], [infd], [], remaining())[1]:
                continue
            try:
                payload = payload[os.write(infd, payload[:65536]):]
            except BlockingIOError:
                continue
        chunks = bytearray()
        while True:
            if not select.select([outfd], [], [], remaining())[0]:
                continue
            try:
                part = os.read(outfd, 65536)
            except BlockingIOError:
                continue
            if not part:
                raise RuntimeError("Worker closed its output")
            chunks.extend(part)
            if len(chunks) > MAX_REPLY:
                raise RuntimeError("Oversized worker reply")
            if chunks.endswith(b"\n"):
                break
        result = json.loads(chunks)
        if not isinstance(result, dict) or "status" not in result:
            raise RuntimeError("Invalid worker reply")
        if result.get("fatal"):
            raise RuntimeError(result.get("stderr", "Worker cleanup failed"))
        return result

    def close(self):
        p, self.process = self.process, None
        if p is not None:
            try:
                if p.stdin:
                    p.stdin.close()
                p.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    subprocess.run(["docker", "rm", "-f", self.name], capture_output=True, timeout=8)
                except (OSError, subprocess.TimeoutExpired):
                    pass
                p.kill()
                try:
                    p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
            finally:
                if p.stdout:
                    p.stdout.close()
        self.err.close()


class Sandbox:
    """Lazy pool. Each concurrent request leases one worker; sequential calls reuse one."""
    def __init__(self, workers=1, *, _workspace=False):
        if not isinstance(workers, int) or not 1 <= workers <= 32:
            raise ValueError("workers must be between 1 and 32")
        self.workers = workers
        self._workspace = _workspace
        self._condition = threading.Condition()
        self._idle = []
        self._active = 0
        self._closed = False
        self._image = None
        self._startup_lock = threading.Lock()
        self._lost = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        with self._condition:
            self._closed = True
            self._condition.notify_all()
            while self._active:
                self._condition.wait()
            idle, self._idle = self._idle, []
        for worker in idle:
            worker.close()

    def _request(self, request):
        scope = _worker_scope.get()
        if scope is not None and (scope[1].is_set() or time.monotonic() >= scope[2]):
            return _error("Background sandbox operation cancelled")
        with self._condition:
            while self._active >= self.workers and not self._closed:
                self._condition.wait()
            if self._closed or self._lost:
                return _error("Sandbox closed or workspace lost")
            self._active += 1
            worker = self._idle.pop() if self._idle else None
        try:
            if worker is None:
                with self._startup_lock:
                    if self._image is None:
                        self._image = _image_id()
                worker = _Worker(self._image, self._workspace)
            return worker.request(request)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            if worker is not None:
                worker.close()
                worker = None
            if self._workspace:
                self._lost = True
            return _error(str(exc))
        finally:
            with self._condition:
                if worker is not None:
                    self._idle.append(worker)
                self._active -= 1
                self._condition.notify_all()

    def run(self, code: str, language: str, stdin: str = "", *, timeout_s: float = 1.0,
            memory_mb: int = 256) -> dict:
        if self._workspace:
            return _error("Workspace accepts run_script only")
        return self._run(code, language, stdin, timeout_s, memory_mb)

    def run_diagnostic(self, code, language, stdin="", *, profile="ubsan", timeout_s=4, memory_mb=768):
        if self._workspace:
            return _error("Diagnostics cannot use a persistent generator workspace")
        if (language, profile) not in (("cpp", "ubsan"), ("cpp", "asan"), ("python", "python_dev")):
            return _error("unsupported diagnostic profile")
        return self._run(code, language, stdin, timeout_s, memory_mb, profile)

    def _run(self, code, language, stdin, timeout_s, memory_mb, diagnostic=None):
        if not isinstance(code, str) or not isinstance(stdin, str):
            return _error("code and stdin must be strings")
        if len(stdin.encode("utf-8")) > MAX_INPUT or len(code.encode("utf-8")) > MAX_INPUT:
            return _error("input or code exceeds size limit")
        if (not isinstance(timeout_s, (int, float)) or not math.isfinite(timeout_s)
                or not 0 < timeout_s <= 120 or not isinstance(memory_mb, int)
                or not 16 <= memory_mb <= 2048):
            return _error("unsupported time or memory limit")
        aliases = {"cpp": "cpp", "c++": "cpp", "python": "python", "py": "python", "python3": "python"}
        mode = aliases.get(language.lower()) if isinstance(language, str) else None
        if mode is None:
            return _error("unsupported language")
        request = dict(mode=mode, code=code, stdin=stdin, timeout_s=timeout_s, memory_mb=memory_mb)
        if diagnostic:
            request["diagnostic"] = diagnostic
        return self._request(request)

    def run_script(self, code: str, stdin: str = "", *, timeout_s: float = 10.0,
                   memory_mb: int = 256) -> dict:
        return self._run(code, "python", stdin, timeout_s, memory_mb)

    def run_many(self, jobs):
        """Jobs are dicts of run() keyword arguments; results preserve order."""
        with ThreadPoolExecutor(max_workers=self.workers) as executor:
            return list(executor.map(lambda job: self.run(**job), jobs))


class Workspace(Sandbox):
    """Opt-in private generator session. Files persist only until close()."""
    def __init__(self):
        super().__init__(workers=1, _workspace=True)


_default = Sandbox()

def resize_default(workers):
    """Resize the shared persistent pool only at idle task boundaries."""
    if type(workers) is not int or not 1<=workers<=32:
        raise ValueError("invalid worker count")
    with _default._condition:
        if _default._active:
            raise RuntimeError("cannot resize active sandbox")
        previous=_default.workers
        _default.workers=workers
        excess=_default._idle[workers:]
        del _default._idle[workers:]
    for worker in excess:
        worker.close()
    return previous

atexit.register(_default.close)


def run(code: str, language: str, stdin: str = "", *, timeout_s: float = 1.0,
        memory_mb: int = 256) -> dict:
    scope = _worker_scope.get()
    pool = scope[0] if scope is not None else _default
    return pool.run(code, language, stdin, timeout_s=timeout_s, memory_mb=memory_mb)


def run_script(code: str, stdin: str = "", *, timeout_s: float = 10.0,
               memory_mb: int = 256) -> dict:
    scope = _worker_scope.get()
    pool = scope[0] if scope is not None else _default
    return pool.run_script(code, stdin, timeout_s=timeout_s, memory_mb=memory_mb)
