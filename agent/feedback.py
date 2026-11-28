"""Model-facing, bounded structured feedback; never changes judge results."""
import json

MATH = {"find_hash_collision", "find_double_hash_collision", "aggregate_examples"}
DIAGNOSTICS = {"diagnose", "analyze_source"}
ARTIFACT_TOOLS = MATH | DIAGNOSTICS | {
    "get_coverage", "try_test", "try_tests", "generate_and_test", "stress_test",
    "neighbor_search", "rag_replay", "run_solution", "search_examples", "search_bugs",
    "code_mode",
}
ARTIFACT_MAX = 128_000
PAGE_MAX = 1200
RECENT_MAX = 2600
HISTORY_MAX = 4200


def serialized(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def size(value):
    return len(serialized(value))


def fields(value, keys):
    return {k: value[k] for k in keys if k in value}


def short(value, cap):
    return value[:cap] + " [truncated]" if isinstance(value, str) and len(value) > cap else value


def finding(value):
    out = fields(value, ("kind", "line", "message", "source", "confidence"))
    for k in ("message", "source"):
        if k in out:
            out[k] = short(out[k], 500 if k == "message" else 240)
    return out


def _append(out, key, values, cap):
    """Keep whole structured items, not slices of serialized JSON."""
    for value in values:
        candidate = out.get(key, []) + [value]
        if size(dict(out, **{key: candidate})) > cap:
            break
        out[key] = candidate


def compact_result(tool, result, cap=RECENT_MAX):
    """Preserve actionable values, including BOTH complete strings when they fit."""
    if not isinstance(result, dict):
        return {"status": "unavailable"}
    if tool == "code_mode":
        steps=result.get("steps",[])[:4]
        last=result.get("last_tool") or next((s.get("tool") for s in reversed(steps) if s.get("status")!="skipped"),None)
        if last in MATH|{"try_test","try_tests"}:
            out=compact_result(last,result,cap=max(500,cap-size(steps)-100))
        else:
            out=fields(result,("status","reason","artifact"))
        return dict(out,steps=steps,last_tool=last)
    if tool == "stress_help":
        return fields(result, ("status","reason","category","categories","catalog","example","usage"))
    if tool == "get_artifact":
        # The page itself is already bounded, and must survive the next prompt.
        return fields(result, ("status", "reason", "artifact_id", "offset", "next_offset",
                               "total_chars", "content"))
    if tool == "history":
        out = fields(result, ("status", "reason", "next_offset"))
        _append(out, "history", result.get("history", []), HISTORY_MAX)
        return out
    out = fields(result, ("status", "advisory", "verdict", "input_id", "artifact",
                          "truncated", "previous_status", "pair_omitted"))
    if "reason" in result:
        out["reason"] = short(result["reason"], 240)
    if tool in MATH:
        for k in ("method", "base", "mod", "length", "parameters", "hashes",
                  "verified_collision", "attempts", "examples", "strings", "next_action"):
            if k in result and size(dict(out, **{k: result[k]})) <= cap:
                out[k] = result[k]
        # Never pass just one string or a cut-off string as a collision.
        if "strings" in result and "strings" not in out:
            out["pair_omitted"] = True
    elif tool in DIAGNOSTICS:
        if tool == "diagnose":
            reports = []
            for report in result.get("reports", []):
                row = fields(report, ("status", "input_id", "profile", "execution_status", "advisory"))
                if "reason" in report:
                    row["reason"] = short(report["reason"], 160)
                # First finding from EACH input before optional additional findings.
                found = report.get("findings", [])
                if found:
                    row["findings"] = [finding(found[0])]
                reports.append(row)
            _append(out, "reports", reports, cap)
            for i, row in enumerate(out.get("reports", [])):
                extra = result["reports"][i].get("findings", [])[1:]
                for item in extra:
                    row.setdefault("findings", []).append(finding(item))
                    if size(out) > cap:
                        row["findings"].pop()
                        break
                for k in ("compiler_warnings", "stderr"):
                    if not row.get("findings") and result["reports"][i].get(k):
                        row[k] = short(result["reports"][i][k], 240)
                        if size(out) > cap:
                            row.pop(k)
        else:
            out.update(fields(result, ("profile",)))
            _append(out, "findings", [finding(f) for f in result.get("findings", [])], cap)
    elif tool == "get_coverage":
        feedback = result.get("feedback", {})
        out["feedback"] = fields(feedback, ("observed_runs", "lines_hit", "lines_total",
                                             "branches_hit", "branches_total"))
        for k in ("missing_lines", "missing_branches"):
            if k in feedback:
                out["feedback"][k] = feedback[k]
                if size(out) > cap:
                    out["feedback"].pop(k)
        _append(out, "novelty", result.get("novelty", []), cap)
    else:
        # Reserve space for the one actionable rejection before bulky hit/sample
        # details. Counts and raw generation totals survive compaction.
        for k in ("checked", "requested", "produced", "unique", "unprocessed_unique",
                  "counts", "invalid_example", "input_format_hint", "validation_status",
                  "error_type", "line", "execution", "reusable_generator", "generator_id",
                  "hit_count", "candidate_count",
                  "all_verified_solutions", "verified_solutions", "evidence", "cpu_s",
                  "exit_code", "timeout_kind", "input_preview", "actual", "expected",
                  "stdout", "stderr", "generation", "context", "feedback", "source",
                  "calls_left", "tests_left", "active_seconds_left", "rounds", "target_solved"):
            if k in result:
                value = short(result[k], 240)
                if size(dict(out, **{k: value})) <= cap:
                    out[k] = value
        _append(out, "hits", result.get("hits", []), cap)
        for row in result.get("samples", []):
            value = fields(row, ("status", "verdict", "input_id", "reason", "evidence",
                                 "input_preview", "actual", "expected", "verified_solutions"))
            for k in ("input_preview", "actual", "expected", "reason"):
                if k in value:
                    value[k] = short(value[k], 120)
            _append(out, "samples", [value], cap)
        # Legacy traces may already have lost the structure.
        if result.get("truncated") and "preview" in result:
            out["legacy_preview"] = short(result["preview"], 200)
    return out


def compact_args(tool, args):
    if not isinstance(args, dict):
        return {}
    # Arguments originate in the model. Never let malformed nested objects or
    # giant numeric/string arguments inflate the next prompt.
    out = {}
    if tool in MATH:
        keys = ("base", "mod", "base1", "mod1", "base2", "mod2", "length",
                "budget", "seed", "method", "different_first", "low", "high",
                "alphabet", "suffix")
    else:
        keys = ("profile", "seed", "count", "size", "generator_id", "limit", "method", "input_id",
                "artifact_id", "offset", "category")
    for k in keys:
        value = args.get(k)
        if k not in args or type(value) not in (str, int, float, bool, type(None)):
            continue
        if isinstance(value, str):
            value = short(value, 96)
        if size(dict(out, **{k: value})) <= 600:
            out[k] = value
    if isinstance(args.get("stdin"), str):
        out["stdin_preview"] = short(args["stdin"], 120)
    if isinstance(args.get("inputs"), list):
        out["inputs_count"] = len(args["inputs"])
    return out


def compact_attempt(row):
    return {"tool": row["tool"], "args": compact_args(row["tool"], row.get("args")),
            "result": compact_result(row["tool"], row["result"])}
