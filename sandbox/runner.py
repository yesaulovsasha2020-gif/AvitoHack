"""Docker-backed runner; no unisolated execution fallback."""
import functools
import json
import math
import os
import subprocess
import uuid

IMAGE = os.environ.get("AVITOHACK_SANDBOX_IMAGE", "avitohack-sandbox:local")
MAX_INPUT = 32 * 1024 * 1024


def _error(message, **extra):
    return dict(status="ERROR", stdout="", stderr=message, exit_code=None,
                elapsed_s=0.0, cpu_s=0.0, memory_mb=None, timed_out=False, **extra)


@functools.lru_cache(maxsize=1)
def _image_id():
    return subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}}", IMAGE],
        text=True, stderr=subprocess.PIPE, timeout=10).strip()


def _invoke(image, request):
    name = "avitohack-" + uuid.uuid4().hex
    memory = request["memory_mb"] + 64  # separate supervisor overhead
    command = [
        "docker", "run", "--rm", "-i", "--name", name, "--pull=never",
        "--network=none", "--read-only", "--tmpfs", "/tmp:rw,exec,nosuid,nodev,size=128m",
        "--cap-drop=ALL", "--cap-add=CHOWN", "--cap-add=SETUID", "--cap-add=SETGID", "--cap-add=KILL",
        "--security-opt=no-new-privileges", "--pids-limit=64", "--cpus=1",
        "--memory", f"{memory}m", "--memory-swap", f"{memory}m",
        "--ulimit", "nofile=256:256", "--log-driver=none", image,
    ]
    try:
        p = subprocess.run(command, input=json.dumps(request), text=True,
                           encoding="utf-8", errors="replace", capture_output=True,
                           timeout=max(3 * request["timeout_s"] + 2, 5) + 15)
        if p.returncode:
            return _error(f"Docker exited {p.returncode}: {p.stderr[:2000]}")
        result = json.loads(p.stdout)
        if result.get("status") == "ERROR":
            return _error(result.get("stderr", "worker error"))
        return result
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return _error(str(exc))
    finally:
        # --rm cleans normal exits; explicit cleanup covers a killed Docker client.
        try:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass


@functools.lru_cache(maxsize=32)
def _compile(image, code):
    return _invoke(image, dict(mode="compile", code=code, timeout_s=30, memory_mb=768))


def run(code: str, language: str, stdin: str = "", *, timeout_s: float = 1.0,
        memory_mb: int = 256) -> dict:
    """Execute code, not judge its answer. CPU limit excludes compilation/startup."""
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
    try:
        image = _image_id()
    except (OSError, subprocess.SubprocessError) as exc:
        return _error(f"Build the sandbox image first: {exc}")
    request = dict(mode=mode, stdin=stdin, timeout_s=timeout_s, memory_mb=memory_mb)
    if mode == "cpp":
        compiled = _compile(image, code)
        if compiled["status"] != "OK":
            if compiled["status"] == "ERROR":
                _compile.cache_clear()
            return dict(compiled, stage="compile")
        request["binary"] = compiled["binary"]
    else:
        request["code"] = code
    return dict(_invoke(image, request), stage="run")


def run_script(code: str, stdin: str = "", *, timeout_s: float = 10.0,
               memory_mb: int = 256) -> dict:
    return run(code, "python", stdin, timeout_s=timeout_s, memory_mb=memory_mb)
