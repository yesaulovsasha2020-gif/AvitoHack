"""OpenAI-compatible contest API. No request is made on import."""
import os
from pathlib import Path
import sys

BASE_URL = "https://hack-contest.hse-hack-club.ru/v1"
MODEL = "Qwen/Qwen3-Coder-Next"
KEY_FILE = Path.home() / ".config" / "avitohack" / "team_api_key"


GROQ_KEY_FILE = KEY_FILE.with_name("groq_api_key")
OPENROUTER_KEY_FILE = KEY_FILE.with_name("openrouter_api_key")
OPENROUTER_LOCAL_FILE = Path(__file__).resolve().parents[1] / "router-api.txt"
OPENROUTER_MODEL = "particle-ai/particle-1:free"


def provider():
    value = os.environ.get("AVITOHACK_API_PROVIDER", "contest").strip().lower()
    if value not in ("contest", "groq", "openrouter", "ollama"):
        raise RuntimeError("AVITOHACK_API_PROVIDER must be contest, groq, openrouter or ollama")
    return value


def connection_settings():
    if provider() == "ollama":
        return "http://127.0.0.1:11434/v1", "avitohack-qwen35:4b", "", None
    if provider() == "groq":
        return "https://api.groq.com/openai/v1", "openai/gpt-oss-120b", "GROQ_API_KEY", GROQ_KEY_FILE
    if provider() == "openrouter":
        name = os.environ.get("AVITOHACK_OPENROUTER_MODEL", OPENROUTER_MODEL).strip()
        if not (name.endswith(":free") or name == "openrouter/free"):
            raise RuntimeError("AVITOHACK_OPENROUTER_MODEL must select a free model")
        selected = os.environ.get("AVITOHACK_OPENROUTER_KEY_FILE", "").strip()
        if selected:
            path = Path(selected).expanduser().resolve()
        else:
            path = OPENROUTER_KEY_FILE if OPENROUTER_KEY_FILE.is_file() else OPENROUTER_LOCAL_FILE
        return "https://openrouter.ai/api/v1", name, "OPENROUTER_API_KEY", path
    return BASE_URL, MODEL, "TEAM_API_KEY", KEY_FILE


def get_api_key():
    """Environment variable takes priority over the provider's private local file."""
    if provider() == "ollama":
        return "ollama"  # local endpoint ignores this placeholder
    _, _, env, path = connection_settings()
    key = os.environ.get(env, "").strip()
    if not key and path.is_file():
        key = path.read_text(encoding="utf-8").strip()
    if not key:
        raise RuntimeError(f"Set {env} or put the key in {path}")
    if any(c.isspace() for c in key):
        raise RuntimeError(f"{env} must contain only the key, without spaces")
    return key


def get_client():
    from openai import OpenAI

    options = {}
    if provider() == "ollama" or os.environ.get("AVITOHACK_DIRECT_HTTP") == "1":
        # Explicit opt-in; do not silently bypass a user's configured proxy.
        from openai import DefaultHttpxClient
        options["http_client"] = DefaultHttpxClient(trust_env=False)
    try:
        return OpenAI(base_url=connection_settings()[0], api_key=get_api_key(),
                      timeout=600.0 if provider() == "ollama" else 90.0, max_retries=0, **options)
    except ValueError as exc:
        # Some SDK versions include proxy credentials in this error text.
        # Report a fixed, actionable message without propagating its contents.
        if "unknown scheme for proxy url" in str(exc).lower():
            raise RuntimeError("Invalid system proxy scheme. Use an HTTP/SOCKS5 proxy or explicitly set AVITOHACK_DIRECT_HTTP=1.") from None
        raise


def chat(messages, *, max_tokens=2048, stream=False, client=None, **options):
    """Return SDK completion (or stream). Optional tools/tool_choice pass through."""
    if not isinstance(max_tokens, int) or max_tokens < 1:
        raise ValueError("max_tokens must be a positive integer")
    if client is None:
        client = get_client()
    if provider() == "groq":
        options.setdefault("reasoning_effort", "low")
        options["max_completion_tokens"] = max_tokens
    else:
        if provider() == "ollama":
            options.setdefault("reasoning_effort", "none")
            if options.get("response_format",{}).get("type")=="json_object" and len(messages)==2:
                import json
                from .protocol import action_schema
                try:
                    payload=json.loads(messages[1]["content"])
                    if "output_contract" in payload and isinstance(payload.get("tools"),dict):
                        options["response_format"]={"type":"json_schema","json_schema":{"name":"search_action","schema":action_schema(payload["tools"]),"strict":True}}
                except (ValueError,TypeError,KeyError):
                    pass
        options["max_tokens"] = max_tokens
    return client.chat.completions.create(
        model=connection_settings()[1], messages=messages,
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
                      max_tokens=256 if provider() != "contest" else 32)
    except Exception as exc:
        # Never print a server response body, headers, or the key.
        status = getattr(exc, "status_code", None)
        if isinstance(exc, RuntimeError) and str(exc).startswith(("Set TEAM_API_KEY", "TEAM_API_KEY must", "Set GROQ_API_KEY", "GROQ_API_KEY must", "Set OPENROUTER_API_KEY", "OPENROUTER_API_KEY must", "AVITOHACK_API_PROVIDER", "AVITOHACK_OPENROUTER_MODEL", "Invalid system proxy scheme")):
            print(str(exc), file=sys.stderr)
        else:
            print(f"API check failed: {type(exc).__name__}"
                  + (f" (HTTP {status})" if status else ""), file=sys.stderr)
        return 1
    print("API connected:", connection_settings()[1])
    print("Response:", result.choices[0].message.content)
    if getattr(result, "usage", None) is not None:
        print("Usage:", result.usage)
    return 0


if __name__ == "__main__":
    sys.exit(main())
