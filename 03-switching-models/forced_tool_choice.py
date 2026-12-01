"""Which models still accept a forced tool call? One request each, through LangChain.

    uv run python 03-switching-models/forced_tool_choice.py

Sends "Where is my order A1002?" with bind_tools(..., tool_choice="any") to each
model and prints what came back: a tool call, or the error. The last row sets
thinking on the model explicitly. langchain-anthropic then drops the forced
tool_choice before sending (with a warning), so there's no 400, and no forced
call either. Needs ANTHROPIC_API_KEY. Costs well under a cent.
"""

import json
import sys
import warnings
from datetime import date
from pathlib import Path

import anthropic
from langchain_anthropic import ChatAnthropic

from refund_agent.tools import lookup_order

ROWS = [
    ("claude-sonnet-5-5", {}),
    ("claude-haiku-5-5", {}),
    ("claude-sonnet-5-5", {"thinking": {"type": "adaptive"}}),
]


def try_forced(model: str, settings: dict) -> dict:
    row = {"model": model, "settings": settings or "defaults"}
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        # langchain-anthropic decides what to do with tool_choice here, in bind_tools.
        chat = ChatAnthropic(model=model, max_tokens=2048, **settings).bind_tools([lookup_order], tool_choice="any")
        try:
            reply = chat.invoke("Where is my order A1002?")
            row["result"] = "ok"
            row["tool_calls"] = [{"name": c["name"], "args": c["args"]} for c in reply.tool_calls]
            row["thinking_blocks"] = sum(1 for b in reply.content if isinstance(b, dict) and b.get("type") == "thinking")
        except anthropic.BadRequestError as error:
            row["result"] = f"HTTP {error.status_code}"
            row["error"] = (error.body or {}).get("error", {}).get("message", str(error))
    row["langchain_warnings"] = [str(w.message) for w in caught if "tool_choice" in str(w.message)]
    return row


def main() -> int:
    rows = [try_forced(model, settings) for model, settings in ROWS]
    for row in rows:
        what = row.get("error") or ", ".join(f"{c['name']}({c['args']})" for c in row.get("tool_calls", [])) or "no tool call"
        note = "  [LangChain dropped tool_choice]" if row["langchain_warnings"] else ""
        settings = "thinking set" if isinstance(row["settings"], dict) and "thinking" in row["settings"] else str(row["settings"])
        print(f"{row['model']:<19} {settings:<13} {row['result']:<9} {what}{note}")
    out = Path(__file__).parent / "run" / date.today().isoformat()
    out.mkdir(parents=True, exist_ok=True)
    (out / "forced_tool_choice.json").write_text(json.dumps(rows, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
