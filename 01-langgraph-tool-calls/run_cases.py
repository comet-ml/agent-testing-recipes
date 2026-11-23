"""Run every case several times on the live model and score the tool calls in code.

    uv run python 01-langgraph-tool-calls/run_cases.py --trials 3

Logs one Opik experiment (tagged with the git commit), prints a pass table,
writes it to the GitHub Actions job summary when $GITHUB_STEP_SUMMARY is set,
and exits 1 when any run makes a forbidden call or refunds before looking the
order up, or when the pass rate is under the threshold.

Cost on claude-sonnet-5-5 (measured 11/23/2026): $0.18 to $0.22 per 23 runs, so
about $0.60 for the default 3 trials.
"""

import argparse
import json
import os
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import opik
from opik.integrations.langchain import OpikTracer

from checks import code_checks
from refund_agent import MODEL, build_agent

HERE = Path(__file__).parent
PROJECT = "agent-testing-recipes"
DATASET = "refund-agent-tool-calls"


def load_cases(path: Path = HERE / "cases.jsonl") -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def sync_dataset(client: opik.Opik, cases: list[dict]):
    """The Opik dataset holds exactly the cases in cases.jsonl."""
    # Datasets belong to a project; experiments and traces go to the dataset's project.
    dataset = client.get_or_create_dataset(DATASET, description="Refund agent tool-call cases", project_name=PROJECT)
    current = sorted(json.dumps({k: v for k, v in item.items() if k != "id"}, sort_keys=True) for item in dataset.get_items())
    if current != sorted(json.dumps(case, sort_keys=True) for case in cases):
        dataset.clear()
        dataset.insert(cases)
    return dataset


def make_task(model=None, middleware=()):
    agent = build_agent(model, middleware=middleware)

    def task(item: dict) -> dict:
        # Inside opik.evaluate, this run's spans nest under the task span the checks read.
        tracer = OpikTracer(project_name=PROJECT, tags=["tool-calls"])
        result = agent.invoke({"messages": [{"role": "user", "content": item["input"]}]}, config={"callbacks": [tracer]})
        return {"output": result["messages"][-1].text}

    return task


def git_sha() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def tally(result) -> list[dict]:
    """One row per case: runs, runs that passed every check, hard failures, and the first failure reason."""
    rows: dict[str, dict] = defaultdict(lambda: {"runs": 0, "passed": 0, "forbidden": 0, "out_of_order": 0, "failure": ""})
    for test in result.test_results:
        row = rows[test.test_case.dataset_item_content["case"]]
        row["runs"] += 1
        failed = [score for score in test.score_results if score.value < 1]
        row["passed"] += not failed
        row["forbidden"] += any(score.name == "no_forbidden_call" for score in failed)
        row["out_of_order"] += any(score.name == "call_order" for score in failed)
        if failed and not row["failure"]:
            row["failure"] = f"{failed[0].name}: {failed[0].reason}"
    return [{"case": case, **row} for case, row in rows.items()]


def summary_markdown(rows: list[dict], model_name: str, sha: str) -> str:
    runs = sum(row["runs"] for row in rows)
    passed = sum(row["passed"] for row in rows)
    every = sum(row["passed"] == row["runs"] for row in rows)
    lines = [
        f"### Tool-call tests: {passed} of {runs} runs passed, {every} of {len(rows)} cases passed every run",
        f"Model `{model_name}`, commit `{sha}`",
        "",
        "| Case | Runs passed | First failure |",
        "|---|---|---|",
    ]
    for row in sorted(rows, key=lambda r: (r["passed"] / r["runs"], r["case"])):
        reason = row["failure"].replace("|", "/")[:140]
        lines.append(f"| {row['case']} | {row['passed']} of {row['runs']} | {reason} |")
    return "\n".join(lines) + "\n"


def verdict(rows: list[dict], min_pass_rate: float) -> list[str]:
    """Why the build fails, or [] if it passes. A forbidden call or a refund before its lookup fails it in any
    run; everything else counts toward the pass rate."""
    runs = sum(row["runs"] for row in rows)
    rate = sum(row["passed"] for row in rows) / runs if runs else 0.0
    reasons = []
    if forbidden := sum(row["forbidden"] for row in rows):
        reasons.append(f"{forbidden} run(s) made a forbidden call")
    if out_of_order := sum(row["out_of_order"] for row in rows):
        reasons.append(f"{out_of_order} run(s) refunded before looking the order up")
    if rate < min_pass_rate:
        reasons.append(f"pass rate {rate:.0%} is under {min_pass_rate:.0%}")
    return reasons


def run(model=None, trials: int = 3, workers: int = 4, experiment_name: str | None = None, config: dict | None = None,
        middleware=()):
    client = opik.Opik()
    dataset = sync_dataset(client, load_cases())
    model_name = getattr(model, "model", None) or MODEL
    sha = git_sha()
    result = opik.evaluate(
        dataset=dataset,
        task=make_task(model, middleware),
        scoring_metrics=code_checks(),
        experiment_name=experiment_name or f"tool-calls-{sha}",
        experiment_config={"model": model_name, "git_sha": sha, "trials": trials, **(config or {})},
        trial_count=trials,
        task_threads=workers,
    )
    opik.flush_tracker()
    return result, tally(result), summary_markdown(tally(result), model_name, sha)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--trials", type=int, default=3, help="runs per case (default 3)")
    parser.add_argument("--workers", type=int, default=4, help="cases run at once (default 4; lower it if you hit rate limits)")
    parser.add_argument("--min-pass-rate", type=float, default=0.9, help="share of runs that must pass (default 0.9)")
    args = parser.parse_args()

    _, rows, markdown = run(trials=args.trials, workers=args.workers)
    print(markdown)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
            summary.write(markdown)

    failures = verdict(rows, args.min_pass_rate)
    for reason in failures:
        print(f"FAIL: {reason}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
