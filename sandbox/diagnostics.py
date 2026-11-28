"""Advisory diagnostics. These results never enter the judge/corpus verdicts."""
import json
from pathlib import Path
import re

from .runner import Sandbox, run_script


def inspect_python(code):
    harness = Path(__file__).with_name("python_diagnostic.py").read_text(encoding="utf-8")
    result = run_script(harness, json.dumps({"code": code}), timeout_s=3)
    if result["status"] != "OK":
        return {"status": "unavailable", "reason": "isolated AST analysis failed", "advisory": True}
    try:
        findings = json.loads(result["stdout"])["findings"]
    except (ValueError, KeyError, TypeError):
        return {"status": "unavailable", "reason": "invalid analyzer response", "advisory": True}
    return {"status": "ok", "profile": "python_ast", "advisory": True, "findings": findings}


def summarize(result, code, profile):
    stderr = result.get("stderr", "")
    lines = code.splitlines()
    findings = []
    if profile in ("ubsan", "asan"):
        for text in stderr.splitlines():
            if "runtime error:" in text or "ERROR: AddressSanitizer:" in text:
                match = (re.search(r"main\.cpp:(\d+)(?::\d+)?", text)
                         or re.search(r"main\.cpp:(\d+)(?::\d+)?", stderr))
                finding = {"kind": "undefined_behavior" if "runtime error:" in text else "memory_error",
                           "message": text[-700:], "confidence": "observed_in_diagnostic_build"}
                if match:
                    line = int(match.group(1))
                    finding["line"] = line
                    if 1 <= line <= len(lines):
                        finding["source"] = lines[line - 1][:240]
                findings.append(finding)
    else:
        locations = re.findall(r'File "[^"\n]*/main\.py", line (\d+)', stderr)
        if locations:
            line = int(locations[-1])
            findings.append({"kind": "python_traceback", "line": line,
                             "source": lines[line - 1][:240] if 1 <= line <= len(lines) else "",
                             "message": stderr.splitlines()[-1][:500],
                             "confidence": "observed_in_diagnostic_build"})
    return {"status": "observed", "advisory": True, "profile": profile,
            "execution_status": result["status"], "findings": findings[:6],
            "stderr": stderr[-2400:], "compiler_warnings": result.get("compiler_stderr", "")[-1200:],
            "stdout_preview": result.get("stdout", "")[:300],
            "warning": "Diagnostic limits/timings differ. Confirm input with the ordinary judge; no verified verdict here."}


def diagnose(code, language, stdin, profile="auto", timeout_s=4):
    language = {"py": "python", "python3": "python", "c++": "cpp"}.get(language, language)
    if profile == "auto":
        profile = "python_dev" if language == "python" else "ubsan"
    allowed = ("python_dev",) if language == "python" else ("ubsan", "asan") if language == "cpp" else ()
    if profile not in allowed:
        raise ValueError("diagnostic profile does not match the source language")
    # A separate worker avoids mixing ordinary and diagnostic allocations.
    # ASan's virtual address mapping is unlimited; Docker still caps physical
    # memory and process count. Never use this result to measure contest limits.
    with Sandbox() as pool:
        result = pool.run_diagnostic(code, language, stdin, profile=profile,
                                     timeout_s=timeout_s, memory_mb=768)
    if result["status"] == "ERROR":
        return {"status": "unavailable", "advisory": True, "reason": result["stderr"][:300]}
    return summarize(result, code, profile)
