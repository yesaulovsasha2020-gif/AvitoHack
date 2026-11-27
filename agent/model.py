"""OpenAI-compatible contest API. No request is made on import."""
import os
from pathlib import Path
import sys

BASE_URL = "https://hack-contest.hse-hack-club.ru/v1"
MODEL = "Qwen/Qwen3-Coder-Next"
KEY_FILE = Path.home() / ".config" / "avitohack" / "team_api_key"


def get_api_key():
    """Environment variable takes priority over the private local file."""
    key = os.environ.get("TEAM_API_KEY", "").strip()
    if not key:
        if KEY_FILE.is_file():
            key = KEY_FILE.read_text(encoding="utf-8").strip()
    if not key:
        raise RuntimeError(f"Set TEAM_API_KEY or put the key in {KEY_FILE}")
    if any(c.isspace() for c in key):
        raise RuntimeError("TEAM_API_KEY must contain only the key, without spaces")
    return key


def get_client():
    from openai import OpenAI

    return OpenAI(base_url=BASE_URL, api_key=get_api_key(),
                  timeout=90.0, max_retries=0)


def chat(messages, *, max_tokens=2048, stream=False, client=None, **options):
    """Return SDK completion (or stream). Optional tools/tool_choice pass through."""
    if not isinstance(max_tokens, int) or max_tokens < 1:
        raise ValueError("max_tokens must be a positive integer")
    if client is None:
        client = get_client()
    return client.chat.completions.create(
        model=MODEL, messages=messages, max_tokens=max_tokens,
        stream=stream, **options
    )


def ask(prompt, *, max_tokens=2048, client=None):
    """Convenient single-prompt, non-streaming request; returns text."""
    result = chat([{"role": "user", "content": prompt}],
                  max_tokens=max_tokens, client=client)
    return result.choices[0].message.content or ""


def main():
    """One small paid request, only when explicitly launched."""
    try:
        result = chat([{"role": "user", "content": "Reply with exactly OK."}],
                      max_tokens=32)
    except Exception as exc:
        # Never print a server response body, headers, or the key.
        status = getattr(exc, "status_code", None)
        if isinstance(exc, RuntimeError) and str(exc).startswith(("Set TEAM_API_KEY", "TEAM_API_KEY must")):
            print(str(exc), file=sys.stderr)
        else:
            print(f"API check failed: {type(exc).__name__}"
                  + (f" (HTTP {status})" if status else ""), file=sys.stderr)
        return 1
    print("API connected:", MODEL)
    print("Response:", result.choices[0].message.content)
    if getattr(result, "usage", None) is not None:
        print("Usage:", result.usage)
    return 0


if __name__ == "__main__":
    sys.exit(main())
