"""Interactive API playground; no benchmark state or judge changes."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent import model
from agent.api_errors import error_info


def display_error(exc):
    info = error_info(exc)
    print("API error:", json.dumps(info, ensure_ascii=False))
    if isinstance(exc, RuntimeError) and str(exc).startswith("Invalid system proxy scheme"):
        print(str(exc))
    elif info["status_code"] == 401:
        print("Check the selected API key.")
    elif info["status_code"] == 429:
        print("Rate limit reached; wait for the provider limit to reset.")
    elif info["status_code"] == 403:
        print("Provider denied access.")
    else:
        print("Check API configuration, network/proxy and provider status. Raw errors are hidden to protect credentials.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", help="send a single prompt, then exit")
    parser.add_argument("--json", action="store_true", help="request a JSON object")
    parser.add_argument("--max-tokens", type=int, default=2048)
    parser.add_argument("--replay", type=Path, help="send the last logged triage request from a JSONL file")
    args = parser.parse_args()
    if not 1 <= args.max_tokens <= 4096:
        parser.error("--max-tokens must be 1..4096")
    if args.replay and args.once is not None:
        parser.error("choose either --once or --replay")
    try:
        base, name, _, _ = model.connection_settings()
        print(f"Provider: {model.provider()} | Model: {name}")
        print(f"Endpoint: {base} | Direct HTTP: {os.environ.get('AVITOHACK_DIRECT_HTTP') == '1'}")
        client = model.get_client()
    except Exception as exc:
        display_error(exc)
        return 1
    messages = []
    json_mode = args.json
    total_in = total_out = 0

    def send():
        nonlocal total_in, total_out
        options = {"response_format": {"type": "json_object"}} if json_mode else {}
        start = time.monotonic()
        try:
            result = model.chat(messages, client=client, max_tokens=args.max_tokens, **options)
            if not result.choices:
                print("API returned no choices.")
                return False
            choice = result.choices[0]
            print("\nModel:", choice.message.content or "(empty answer)")
            usage = result.usage
            if usage is not None:
                inp = usage.prompt_tokens or 0
                out = usage.completion_tokens or 0
                total_in += inp
                total_out += out
                cost = getattr(usage, "cost", None)
                print(f"[{inp} input / {out} output | session {total_in}/{total_out} | cost {cost if cost is not None else 'unknown'}]")
            print(f"[{time.monotonic()-start:.2f}s | finish={choice.finish_reason}]")
            if json_mode:
                try:
                    parsed = json.loads(choice.message.content or "")
                    print("JSON valid:", isinstance(parsed, dict))
                except (ValueError, TypeError):
                    print("JSON valid: False")
            messages.append({"role":"assistant", "content":choice.message.content or ""})
            return True
        except Exception as exc:
            display_error(exc)
            print(f"[{time.monotonic()-start:.2f}s]")
            return False

    try:
        if args.replay:
            row = json.loads(args.replay.read_text().splitlines()[-1])
            messages = row["messages"]
            json_mode = True
            return 0 if send() else 1
        if args.once is not None:
            messages.append({"role":"user", "content":args.once})
            return 0 if send() else 1
        print("Commands: /reset (clear history), /json (toggle JSON), /exit")
        while True:
            try:
                prompt = input("You> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            if prompt == "/exit":
                return 0
            if prompt == "/reset":
                messages.clear()
                print("History cleared.")
                continue
            if prompt == "/json":
                json_mode = not json_mode
                print("JSON mode:", json_mode)
                continue
            if not prompt:
                continue
            messages.append({"role":"user","content":prompt})
            if not send():
                messages.pop()
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
