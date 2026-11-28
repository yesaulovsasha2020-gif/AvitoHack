"""Model-facing, bounded structured feedback; never changes judge results."""
import json

MATH = {"find_hash_collision", "find_double_hash_collision", "aggregate_examples",
        "math_operation", "hashmap_attack", "hash_preimage"}
DIAGNOSTICS = {"diagnose", "analyze_source"}
ARTIFACT_TOOLS = MATH | DIAGNOSTICS | {
    "get_coverage", "try_test", "try_tests", "generate_and_test", "stress_test",
    "neighbor_search", "rag_replay", "run_solution", "search_examples",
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
                          "truncated", "previous_status", "pair_omitted", "details_omitted"))
    if "reason" in result:
        out["reason"] = short(result["reason"], 240)
    if tool in {"math_operation","hashmap_attack","hash_preimage"}:
        # Keep whole scalar values or whole solution groups. Larger exact
        # results are persisted in the existing paged artifact store.
        groups=(("op",),("result","modulus") if result.get("op")=="crt" else ("result",),
                ("gcd","x","y"),("first","step","count") if result.get("op")=="solve_congruence" else (),
                ("x0","y0","step_x","step_y","identity"),("conflict_gcd",),("n","factors"),
                ("hash_model","policy","bucket_count","bucket","count","first_key","step","last_key","formula","assumption")
                if tool=="hashmap_attack" else (),
                ("base","modulus","target","min_length","max_length") if tool=="hash_preimage" else (),
                ("searched","total_candidates","match_count","matches_truncated"),
                ("next_action",),("solutions_preview",),("keys_preview",),("matches",))
        for group in groups:
            value=fields(result,group)
            if value and size(dict(out,**value))<=cap:
                out.update(value)
            elif value:
                out["details_omitted"]=True
    elif tool in MATH:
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
                  "error_type", "line", "execution", "reusable_generator", "generator_id", "rag_source_id", "timing",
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
                                 "input_preview", "stdin", "stdin_preview", "actual", "expected", "verified_solutions"))
            if isinstance(value.get("stdin"), str) and len(value["stdin"]) > 350:
                value.setdefault("input_preview", short(value.pop("stdin"), 350))
            for k in ("input_preview", "stdin_preview", "actual", "expected", "reason"):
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
                "alphabet", "suffix", "op", "a", "b", "c", "n", "exponent",
                "modulus", "bucket_count", "count", "residue", "start_index", "policy",
                "max_key", "target", "min_length", "max_length", "max_candidates")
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
    rows=args.get("congruences")
    if (tool=="math_operation" and args.get("op")=="crt" and isinstance(rows,list)
            and 1<=len(rows)<=64 and all(isinstance(r,list) and len(r)==2 and
                all(type(v) is int and abs(v).bit_length()<=4096 for v in r) for r in rows)):
        if size(dict(out,congruences=rows))<=600:
            out["congruences"]=rows
        else:
            out.update(congruences_count=len(rows),congruences_omitted=True)
    return out


def compact_attempt(row):
    return {"tool": row["tool"], "args": compact_args(row["tool"], row.get("args")),
            "result": compact_result(row["tool"], row["result"])}


# A request is a projection of the persistent trace, not another history log.
# Keep history/get_artifact lossless relative to their existing bounded contract.
CHECK_TOOLS = {"try_test", "try_tests", "generate_and_test", "stress_test",
               "neighbor_search", "rag_replay", "run_solution"}


def is_check_attempt(attempt):
    tool = attempt["tool"]
    result = attempt["result"]
    return tool in CHECK_TOOLS


def prompt_rows(rows, limit, pending=None):
    """Recent calls plus one latest check and the exact outstanding preparation."""
    from .search_state import observation
    recent, older = rows[-limit:], rows[:-limit]
    def matches(row):
        return (pending and pending.get("evidence_id") and row["tool"] == pending.get("tool") and
                observation(row["tool"], row["result"]).get("evidence_id") == pending["evidence_id"])
    indices = set()
    for needed, predicate in ((True, is_check_attempt), (pending, matches)):
        if needed and not any(predicate(r) for r in recent):
            i = next((i for i in range(len(older)-1, -1, -1) if predicate(older[i])), None)
            if i is not None:
                indices.add(i)
    return [older[i] for i in sorted(indices)] + recent


EXAMPLE_RANK = {"invalid": 4, "verified": 3, "candidate": 3, "tool_error": 2,
                "duplicate": 1, "passed": 0}


def _example(result):
    candidates = []
    if isinstance(result.get("invalid_example"), dict):
        candidates.append(dict(status="invalid", **{k:v for k,v in result["invalid_example"].items() if k != "status"}))
    candidates.extend(result.get("samples", []))
    if result.get("input_id"):
        candidates.append(result)
    # Prefer an actionable rejection over matching outputs or duplicates.
    candidates = [c for c in candidates if c.get("status") in EXAMPLE_RANK]
    return max(candidates, key=lambda c: (_example_rank(c), bool(c.get("reason"))), default=None)


def _example_rank(example):
    return EXAMPLE_RANK.get(example.get("status"), -1) if example else -1


def compact_prompt_feedback(content, *, artifact_for=None):
    """Deduplicate already structured feedback in-place; never touch problem/tools.

    Also accepts archived request payloads for a reproducible offline byte audit.
    The trace/history retains other samples; artifact IDs remain usable.
    """
    key = "recent_attempts" if "recent_attempts" in content else "recent"
    attempts = content.get(key, [])
    examples = [(i, _example(a["result"])) for i,a in enumerate(attempts) if is_check_attempt(a)]
    chosen, example = max(examples, key=lambda item: (_example_rank(item[1]), bool(item[1] and item[1].get("reason")), item[0]), default=(-1,None))
    projected = []
    for i, attempt in enumerate(attempts):
        a = dict(attempt)
        r = a["result"]
        if is_check_attempt(a):
            # Keep counts and provenance, not repeated input/output examples.
            keep = ("status", "advisory", "verdict", "reason", "artifact", "truncated",
                    "legacy_preview", "checked", "requested", "produced", "unique", "unprocessed_unique", "counts",
                    "input_format_hint", "validation_status", "error_type", "line", "execution",
                    "reusable_generator", "generator_id", "rag_source_id", "timing",
                    "valid", "invalid", "duplicate", "verified", "hit_count", "candidate_count",
                    "all_verified_solutions", "verified_solutions", "hits", "evidence", "cpu_s",
                    "exit_code", "timeout_kind", "previous_status", "input_id", "steps", "last_tool",
                    "stderr", "stdout", "context", "feedback")
            r = fields(r, keep)
            if r.get("reason") is None:
                r.pop("reason", None)
            generation = a["result"].get("generation")
            if isinstance(generation, dict):
                g = fields(generation, ("status", "requested", "produced", "unique", "returned",
                                        "truncated", "normalization", "reason", "error", "stderr"))
                r["generation"] = {k:v for k,v in g.items() if v is not None and not (k == "truncated" and v is False)}
            if i == chosen and isinstance(a["result"].get("invalid_example"), dict):
                r["invalid_example"] = a["result"]["invalid_example"]
                if r.get("reason") == r["invalid_example"].get("reason"):
                    r.pop("reason", None)
            elif i == chosen and example is not None:
                ex = fields(example, ("status", "verdict", "input_id", "input_preview", "stdin", "stdin_preview",
                                      "reason", "actual", "expected", "evidence"))
                ex = {k:v for k,v in ex.items() if v is not None}
                if ex.get("status") == "invalid" and not ex.get("reason"):
                    ex["reason"] = "Validator rejected input; exact violation unknown."
                if ex.get("status") == "passed":
                    ex.pop("actual", None)
                    ex.pop("expected", None)
                r["samples"] = [ex]
                # Single-test status and ID already appear in the example.
                if r.get("input_id") == ex.get("input_id"):
                    r.pop("input_id", None)
                if r.get("reason") == ex.get("reason"):
                    r.pop("reason", None)
            if "args" in a:
                a["args"] = {k:v for k,v in a["args"].items() if k != "stdin_preview"}
            # A small tool result may not have required an artifact at dispatch
            # time. If this projection omits its details, retain a retrievable copy.
            if artifact_for and r != a["result"] and not r.get("artifact"):
                try:
                    artifact = artifact_for(i, a["tool"])
                except (OSError, ValueError):
                    artifact = None
                if artifact:
                    r["artifact"] = artifact
            a["result"] = r
        projected.append(a)
    if key in content:
        content[key] = projected
    failed = []
    for row in reversed(content.get("failed_hypotheses", [])):
        h = row.get("hypothesis")
        if h and not any(x["hypothesis"] == h for x in failed):
            failed.append({"hypothesis": h, "status": row.get("status", "attempted")})
    content["failed_hypotheses"] = list(reversed(failed))
    if not content.get("last_hypothesis") or any(x["hypothesis"] == content["last_hypothesis"] for x in failed):
        content.pop("last_hypothesis", None)
    if "task_progress" in content:
        progress = dict(content["task_progress"])
        checks = progress.pop("checks_by_strategy", {})
        if checks:
            prepass = {k:v for k,v in checks.items() if not k.startswith("model:")}
            if prepass:
                progress["prepass_checks_by_strategy"] = prepass
        old_inputs = progress.pop("recent_target_inputs", [])
        old_prior = next((r for r in old_inputs if not r.get("strategy", "").startswith("model:")), None)
        if not any(is_check_attempt(a) for a in attempts) and old_prior:
            progress["prior_target_input"] = fields(old_prior, ("input_id", "status", "strategy"))
        elif any(is_check_attempt(a) for a in attempts):
            progress.pop("prior_target_input", None)
        content["task_progress"] = {k:v for k,v in progress.items() if v is not None and v != [] and v != {}}
    return content
