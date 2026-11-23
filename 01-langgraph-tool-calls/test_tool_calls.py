"""The live test: every case several times on the real model, scored by the code checks.

    uv run pytest 01-langgraph-tool-calls -m live

Needs ANTHROPIC_API_KEY and an Opik to log to. Fails on any forbidden call or
refund before its lookup, or when fewer than MIN_PASS_RATE of the runs pass every check. Writes the pass
table to the GitHub Actions job summary when $GITHUB_STEP_SUMMARY is set.
"""

import os

import pytest

import run_cases

TRIALS = int(os.environ.get("TRIALS", "3"))
MIN_PASS_RATE = float(os.environ.get("MIN_PASS_RATE", "0.9"))


@pytest.mark.live
def test_tool_calls_hold_across_runs():
    _, rows, markdown = run_cases.run(trials=TRIALS, workers=int(os.environ.get("WORKERS", "4")))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
            summary.write(markdown)
    failures = run_cases.verdict(rows, MIN_PASS_RATE)
    assert not failures, "; ".join(failures) + "\n\n" + markdown
