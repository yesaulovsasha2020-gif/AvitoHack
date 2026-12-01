"""Explicit fixture metadata for the exact bundled educational dataset.

This adapter never infers trust from problem numbers, similarity, model
output, or a reference program accepting an input. An altered statement,
reference or resource limit does not match the reviewed fixture.
"""
from pathlib import Path

from .dataset import DATA, load_task

MODULE=Path(__file__).resolve().parent


def attach_reviewed_fixtures(manifest):
    """Attach existing independently maintained judges to exact fixtures.

    Existing explicit metadata is left alone. Return matched problem IDs;
    unmatched problems remain unchanged. No target programs are executed.
    """
    validators=(MODULE/"validators.py").read_text(encoding="utf-8")
    checkers=(MODULE/"checkers.py").read_text(encoding="utf-8").replace(
        "from .validators import validate", "")
    matched=[]
    for row in manifest["problems"]:
        pid=str(row["id"])
        if pid not in {str(n) for n in range(1,11)}:
            continue
        if "validator" in row or "checker" in row or row.get("comparison","unknown")!="unknown":
            continue
        known=load_task(pid,DATA)
        ref=row.get("oracle",{})
        if (row["statement"]!=known.statement or
                row["time_limit_s"]!=known.judge["time_limit_s"] or
                row["memory_limit_mb"]!=known.judge["memory_limit_mb"] or
                ref.get("code")!=known.judge["reference_code"] or
                ref.get("language")!=known.judge["reference_language"]):
            continue
        row["validator"]={"language":"python","code":validators+
            "\nimport sys\nprint('VALID' if validate("+repr(pid)+",sys.stdin.read()) else 'INVALID')\n"}
        semantic={"3":"file_manager_checker","7":"tournament_checker"}.get(pid)
        if semantic:
            row["checker"]={"language":"python","code":validators+"\n"+checkers+
                "\nimport sys, json\nr=json.load(sys.stdin)\nprint('ACCEPT' if "+semantic+
                "(r['stdin'],r['expected'],r['actual']) else 'REJECT')\n"}
        else:
            row["comparison"]="tokens"
        matched.append(pid)
    return matched
