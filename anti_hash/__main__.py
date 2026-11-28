import argparse
import json
import sys
from pathlib import Path
from . import detect, tool_call

parser = argparse.ArgumentParser(description="Local contest anti-hash helpers")
sub = parser.add_subparsers(dest="command", required=True)
scan = sub.add_parser("inspect")
scan.add_argument("file")
scan.add_argument("--statement")
sub.add_parser("collision", help="Read JSON arguments from stdin")
sub.add_parser("double", help="Read two hash parameter sets as JSON from stdin")
sub.add_parser("aggregates", help="Read JSON arguments from stdin")
args = parser.parse_args()
if args.command == "inspect":
    statement = Path(args.statement).read_text() if args.statement else ""
    output = detect(Path(args.file).read_text(), statement)
else:
    output = tool_call({"collision":"find_hash_collision", "double":"find_double_hash_collision",
                        "aggregates":"aggregate_examples"}[args.command], json.load(sys.stdin))
print(json.dumps(output, ensure_ascii=False, indent=2))
