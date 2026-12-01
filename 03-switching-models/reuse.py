"""Article 1's cases and code checks, used here unchanged.

Recipe 01 owns them (01-langgraph-tool-calls/cases.jsonl and checks.py). That
folder name isn't a Python package name, so this puts it on the import path.
"""

import json
import sys
from pathlib import Path

ARTICLE_1 = Path(__file__).resolve().parent.parent / "01-langgraph-tool-calls"
if str(ARTICLE_1) not in sys.path:
    sys.path.insert(0, str(ARTICLE_1))

import checks  # noqa: E402  (01-langgraph-tool-calls/checks.py)

CASES_PATH = ARTICLE_1 / "cases.jsonl"


def load_cases(path: Path = CASES_PATH) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


__all__ = ["checks", "load_cases", "CASES_PATH"]
