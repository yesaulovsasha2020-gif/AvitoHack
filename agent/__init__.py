"""Owner 1: Qwen API, prompts and tool-calling loop."""
from collections.abc import Callable


def search(problem: dict, try_test: Callable[[str], dict]) -> None:
    """Generate tests; call try_test for every candidate.

    Stop on status=verified or budget_exceeded. The agent may use tools/
    and sandbox.run for custom generators. Never execute generated code here.
    Enforce the LLM time/token/call budget in this module.
    """
    raise NotImplementedError("LLM agent is not implemented yet")
