"""Three-argument launcher for a closed contest benchmark."""
import argparse
from datetime import datetime
import os
from pathlib import Path
import sys


def benchmark_command(input_tokens, output_tokens, minutes, manifest, root):
    total_seconds = minutes * 60
    export_reserve = min(120, max(10, total_seconds // 20))
    search_seconds = total_seconds - export_reserve
    flags = {
        "run": root,
        "manifest": manifest,
        "run-input-budget": input_tokens,
        "run-output-budget": output_tokens,
        "wall-seconds": search_seconds,
        "task-seconds": min(3600, search_seconds),
        "task-input": input_tokens,
        "task-output": output_tokens,
        "task-total": input_tokens + output_tokens,
        "solution-output": output_tokens,
        "setup-output": min(output_tokens, 3500),
        "max-tokens": min(output_tokens, 2000),
        "checker-workers": 2,
        "background-llm-percent": 25,
        "background-tests": 1600,
        "background-batch": 8,
        "first-rounds": 2,
        "max-rounds": 30,
        "max-tests": 384,
        "max-calls": 120,
        "max-time": min(3600, search_seconds),
        "auto-seconds": min(45, search_seconds),
        "bootstrap-tests": 16,
        "rag-tests": 16,
        "random-tests": 0,
    }
    command = [
        "timeout", "-s", "INT", "-k", "15s", f"{total_seconds - 15}s",
        sys.executable, "-m", "agent.bench", "run",
        "--trust-manifest-judge", "--closed-contest", "--performance-search",
        "--export", "--include-candidates",
    ]
    for option, value in flags.items():
        command.extend((f"--{option}", str(value)))
    return command


def main():
    parser = argparse.ArgumentParser(
        prog="./run-night contest",
        description="Run the closed contest with explicit input, output and time limits.",
    )
    for name in ("input_tokens", "output_tokens", "minutes"):
        parser.add_argument(name, type=int)
    args = parser.parse_args()
    if min(args.input_tokens, args.output_tokens, args.minutes)<1:
        parser.error("all three limits must be positive integers")

    manifest = Path(os.environ.get("AVITOHACK_MANIFEST", "data/contest-manifest.json")).expanduser()
    if not manifest.is_file():
        parser.error(f"contest manifest missing: {manifest}; set AVITOHACK_MANIFEST or use run-night prepare")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    root = Path("results") / f"closed-{stamp}"
    command = benchmark_command(args.input_tokens, args.output_tokens, args.minutes, manifest, root)
    print(f"Run directory: {root}", flush=True)
    os.execvp(command[0], command)


if __name__ == "__main__":
    main()
