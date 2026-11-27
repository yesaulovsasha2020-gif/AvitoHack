"""Owner 4: dataset, embeddings and nearest-neighbor test retrieval."""
from collections.abc import Iterable


def find_tests(problem: dict) -> Iterable[str]:
    """Return candidate stdin strings, most relevant first.

    Index the allowed dataset offline; retrieve exact/near matches.
    Only suggest inputs compatible with this task; adapt similar-task
    examples rather than assuming their tests are valid. All candidates
    must still pass sandbox.check_test.
    """
    # Empty retrieval is a safe fallback until the index is implemented.
    return []
