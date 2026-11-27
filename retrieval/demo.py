"""Smoke test the real local index using the team's problem statements."""
from pathlib import Path
from . import search_examples

def main():
    root = Path(__file__).resolve().parents[1]
    paths = sorted((root / "data" / "problems").glob("*/statement.md"), key=lambda p: int(p.parent.name))
    if not paths:
        raise SystemExit("No problem statements found")
    for path in paths:
        result = search_examples({"statement": path.read_text(encoding="utf-8")})
        print(path.parent.name, [(x["id"], x["title"], len(x["countertests"])) for x in result])
        if not result:
            raise SystemExit("Empty search result for " + str(path))

if __name__ == "__main__":
    main()
