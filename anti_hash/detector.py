"""Cheap source hints, not a parser and never a proof of a bug."""
import json
from pathlib import Path
import re

STRATEGIES = json.loads(Path(__file__).with_name("strategies.json").read_text(encoding="utf-8"))


def detect(code, statement=""):
    if not isinstance(code, str) or not isinstance(statement, str):
        raise ValueError("code and statement must be strings")
    text = (code[:262144] + "\n" + statement[:32768]).lower()
    result = []
    for item in STRATEGIES:
        matched = []
        for signal in item["signals"]:
            pattern = re.escape(signal)
            if signal[0].isalnum():
                pattern = r"(?<!\w)" + pattern
            if signal[-1].isalnum():
                pattern += r"(?!\w)"
            if re.search(pattern, text):
                matched.append(signal)
        if matched:
            result.append({"id": item["id"], "matched": matched, "hint": item["hint"],
                           "source": item["source"], "tool": item["tool"]})
    return result
