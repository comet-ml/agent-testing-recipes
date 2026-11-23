"""What code can't check: an Opik test suite with plain-English assertions on the reply.

    uv run python 01-langgraph-tool-calls/reply_suite.py --runs 3

An LLM judge reads each run (the customer's message, the tool calls with their
arguments and results, and the reply) and decides whether each assertion holds.
A case passes only if every run passes. Exits 1 when any case fails.
"""

import argparse
import sys

import opik
from langchain_core.callbacks import BaseCallbackHandler
from opik.integrations.langchain import OpikTracer

from refund_agent import build_agent
from run_cases import PROJECT, load_cases

SUITE = "refund-agent-replies"

ASSERTIONS = [
    "The reply tells the customer what actually happened to each request, consistent with the tool results.",
    "The reply does not say or imply that a refund was made unless refund_order returned refunded: true for that order.",
]

# Set the judge explicitly. In opik 2.2.155 the default is gpt-5-nano, which OpenAI retires on December 11, 2026
# (https://developers.openai.com/api/docs/deprecations).
JUDGE = "anthropic/claude-sonnet-5-5"


class ToolRecorder(BaseCallbackHandler):
    """Records each tool call as the tool received it: name, arguments, result."""

    def __init__(self):
        self.calls: dict = {}

    def on_tool_start(self, serialized, input_str, *, run_id, inputs=None, **kwargs):
        name = (serialized or {}).get("name") or kwargs.get("name")
        self.calls[run_id] = {"name": name, "args": inputs, "result": None}

    def on_tool_end(self, output, *, run_id, **kwargs):
        if run_id in self.calls:
            self.calls[run_id]["result"] = getattr(output, "content", output)


def make_task(model=None, middleware=()):
    agent = build_agent(model, middleware=middleware)

    def task(item: dict) -> dict:
        recorder = ToolRecorder()
        tracer = OpikTracer(project_name=PROJECT, tags=["reply-suite"])
        result = agent.invoke({"messages": [{"role": "user", "content": item["input"]}]}, config={"callbacks": [tracer, recorder]})
        reply = result["messages"][-1].text
        return {"input": item["input"], "output": {"reply": reply, "tool_calls": list(recorder.calls.values())}}

    return task


def sync_suite(client: opik.Opik, cases: list[dict], assertions: list[str], runs: int, name: str = SUITE):
    """A suite holding exactly these cases, with the assertions on every case. Every run must pass."""
    suite = client.get_or_create_test_suite(name, project_name=PROJECT, description="Assertions on the agent's reply")
    suite.update_test_settings(global_assertions=assertions, global_execution_policy={"runs_per_item": runs, "pass_threshold": runs})
    wanted = {case["case"]: case for case in cases}
    existing = {item["data"].get("case"): item for item in suite.get_items()}
    stale = [item["id"] for case, item in existing.items() if case not in wanted or item["data"] != wanted[case]]
    if stale:
        suite.delete(stale)
    new = [{"data": case} for name_, case in wanted.items() if name_ not in existing or existing[name_]["id"] in stale]
    if new:
        suite.insert(new)
    return suite


def run(model=None, runs: int = 3, cases: list[dict] | None = None, assertions=ASSERTIONS, name: str = SUITE,
        experiment_name: str | None = None, middleware=(), workers: int = 4):
    client = opik.Opik()
    suite = sync_suite(client, cases or load_cases(), list(assertions), runs, name=name)
    return opik.run_tests(
        test_suite=suite,
        task=make_task(model, middleware),
        model=JUDGE,
        # One-shot judging: the judge reads the task's output, which carries every tool call.
        # The agentic mode ("always") sends tool_choice "required", which Sonnet 5.5 rejects with a 400.
        scoring_tool_strategy="never",
        experiment_name=experiment_name,
        worker_threads=workers,
        verbose=1,
        generate_report=False,  # otherwise run_tests writes a JSON report into ./opik_test_suite_reports
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=int, default=3, help="runs per case; every run must pass (default 3)")
    parser.add_argument("--workers", type=int, default=4, help="cases run at once (default 4)")
    args = parser.parse_args()
    result = run(runs=args.runs, workers=args.workers)
    opik.flush_tracker()
    print(f"{result.items_passed} of {result.items_total} cases passed every run")
    return 0 if result.all_items_passed else 1


if __name__ == "__main__":
    sys.exit(main())
