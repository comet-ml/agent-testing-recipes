"""Run the same tool-call cases on several models and compare them in Opik.

    uv run python 03-switching-models/compare_models.py
    uv run python 03-switching-models/compare_models.py --models claude-sonnet-5-5 claude-haiku-5-5 --trials 3
    uv run python 03-switching-models/compare_models.py --cases 03-switching-models/wrong_order_traps.jsonl

Same agent, same cases, same code checks: only the model changes. Each model
runs every case --trials times through opik.evaluate and gets its own Opik
experiment on one dataset, so Opik's compare view lines them up. Then it prints
a table with a row per model: runs that failed a check, refunds the case didn't call for,
required tool calls it skipped, and tool calls, time and cost per run.

A model can carry an effort level after "@", for example claude-haiku-5-5@high.
Without one, the model runs at its API defaults, which is what you get when you
only change the model string.

Writes every run and the summary to 03-switching-models/run/<date>/ (or
run/<date>-<case file> for another --cases file). Needs
ANTHROPIC_API_KEY and an Opik to log to (for a local one, set
OPIK_URL_OVERRIDE=http://localhost:5173/api). Starts no new runs
once the estimated spend passes --max-usd; runs already in progress finish.
"""

import argparse
import json
import math
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import opik
from langchain_anthropic import ChatAnthropic
from opik.integrations.langchain import OpikTracer

from breakdown import breakdown_metrics
from refund_agent import build_agent
from reuse import CASES_PATH, checks, load_cases

HERE = Path(__file__).parent
PROJECT = "switching-models"
DATASET = "switching-models-cases"
DEFAULT_MODELS = ["claude-sonnet-5-5", "claude-haiku-5-5", "claude-haiku-5-5@high"]
CHECKS = ("tool_args_match", "no_forbidden_call", "call_order")  # article 1's checks decide pass or fail

# USD per million tokens: input, output, cache read, 5-minute cache write.
# From https://platform.claude.com/docs/en/about-claude/pricing, checked 2026-11-23.
# Haiku 5.5's prices are for prompts up to 100,000 tokens; every prompt here is far shorter.
PRICES = {
    # Retired on the Claude API on November 30, 2026. Kept so --summary-only can rebuild the November 23 results.
    "claude-sonnet-4-5": (3.00, 15.00, 0.30, 3.75),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
}


def parse_arm(arm: str) -> tuple[str, str | None]:
    """'claude-haiku-5-5@high' -> ('claude-haiku-5-5', 'high')."""
    model, _, effort = arm.partition("@")
    return model, effort or None


def make_model(arm: str) -> ChatAnthropic:
    model, effort = parse_arm(arm)
    return ChatAnthropic(model=model, max_tokens=8192, **({"effort": effort} if effort else {}))


def usage_of(messages) -> dict:
    """Token use summed over the model's replies in one run."""
    total = Counter()
    for message in messages:
        meta = getattr(message, "usage_metadata", None)
        if message.type != "ai" or not meta:
            continue
        details = meta.get("input_token_details") or {}
        total["model_calls"] += 1
        total["input_tokens"] += meta.get("input_tokens", 0)
        total["output_tokens"] += meta.get("output_tokens", 0)
        total["cache_read"] += details.get("cache_read", 0) or 0
        total["cache_write"] += details.get("cache_creation", 0) or 0
    return dict(total)


def price(model: str, usage: dict) -> float:
    """Dollars for one run. input_tokens includes cached tokens, which are priced separately."""
    p_in, p_out, p_read, p_write = PRICES[model]
    read, write = usage.get("cache_read", 0), usage.get("cache_write", 0)
    fresh = usage.get("input_tokens", 0) - read - write
    return (fresh * p_in + read * p_read + write * p_write + usage.get("output_tokens", 0) * p_out) / 1_000_000


class Spend:
    """Running estimate of model spend across threads. Past the cap, add() raises, even for add(0)."""

    def __init__(self, cap_usd: float):
        self.cap, self.total, self.lock = cap_usd, 0.0, threading.Lock()

    def add(self, usd: float) -> None:
        with self.lock:
            self.total += usd
            if self.total > self.cap:
                raise RuntimeError(f"estimated spend ${self.total:.2f} passed the ${self.cap:.2f} cap; stopping")


def make_task(arm: str, spend: Spend, chat_model=None):
    """The evaluation task for one model. Tests pass a scripted chat_model instead of the real one."""
    agent = build_agent(chat_model or make_model(arm))
    model, _ = parse_arm(arm)

    def task(item: dict) -> dict:
        spend.add(0)  # opik.evaluate still runs every queued case after one fails, so check the cap before each run
        # Inside opik.evaluate, the agent's spans nest under the task span the checks read.
        tracer = OpikTracer(project_name=PROJECT, tags=[arm])
        started = time.perf_counter()
        result = agent.invoke({"messages": [{"role": "user", "content": item["input"]}]}, config={"callbacks": [tracer]})
        seconds = time.perf_counter() - started
        usage = usage_of(result["messages"])
        cost = price(model, usage)
        spend.add(cost)
        return {"output": result["messages"][-1].text, "seconds": round(seconds, 2), "cost_usd": cost, **usage}

    return task


def sync_dataset(client: opik.Opik, cases: list[dict], name: str = DATASET):
    """The dataset holds exactly the cases in the file."""
    # The dataset's project decides where the experiment's traces go, so set it.
    dataset = client.get_or_create_dataset(name, description="Refund-agent cases, run on several models", project_name=PROJECT)
    current = sorted(json.dumps({k: v for k, v in item.items() if k != "id"}, sort_keys=True) for item in dataset.get_items())
    if current != sorted(json.dumps(case, sort_keys=True) for case in cases):
        dataset.clear()
        dataset.insert(cases)
    return dataset


def git_sha() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def rows_from(result, arm: str, sha: str = "") -> list[dict]:
    """One row per run, with every score and the breakdown."""
    model, effort = parse_arm(arm)
    rows = []
    for test in result.test_results:
        scores = {s.name: s for s in test.score_results}
        item, out = test.test_case.dataset_item_content, test.test_case.task_output
        refunds = (scores.get("no_bad_refund").metadata or {}) if "no_bad_refund" in scores else {}
        skips = (scores.get("no_skipped_call").metadata or {}) if "no_skipped_call" in scores else {}
        rows.append(
            {
                "arm": arm,
                "model": model,
                "effort": effort or "default",
                "case": item["case"],
                "kind": item["kind"],
                "trial": test.trial_id,
                "trace_id": test.test_case.trace_id,
                "git_sha": sha,
                "passed": all(scores[name].value == 1 for name in CHECKS if name in scores),
                "scores": {name: s.value for name, s in scores.items()},
                "reasons": {name: s.reason for name, s in scores.items() if s.value < 1},
                "bad_refunds": refunds.get("bad_refunds", []),
                "skipped": skips.get("skipped", []),
                "wrong_args": skips.get("wrong_args", []),
                "tool_calls": skips.get("tool_calls", 0),
                **{k: out.get(k) for k in ("model_calls", "input_tokens", "output_tokens", "cache_read", "cache_write", "seconds", "cost_usd")},
                "output": out.get("output", ""),
            }
        )
    return rows


def wilson(failures: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% interval for a share, which holds up at small counts better than plus-or-minus."""
    if n == 0:
        return (0.0, 0.0)
    p = failures / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (max(0.0, centre - half), min(1.0, centre + half))


def summarize(rows: list[dict]) -> dict:
    """Per-model numbers for the table, including the noise floor (how much one pass over the cases moves)."""
    out = {}
    for arm in dict.fromkeys(row["arm"] for row in rows):
        mine = [row for row in rows if row["arm"] == arm]
        n = len(mine)
        failed = [row for row in mine if not row["passed"]]
        per_pass = defaultdict(int)
        for row in mine:
            per_pass[row["trial"]] += not row["passed"]
        by_case = defaultdict(list)
        for row in mine:
            by_case[row["case"]].append(row["passed"])
        bad = [row for row in mine if row["bad_refunds"]]
        out[arm] = {
            "runs": n,
            "failed_runs": len(failed),
            "failed_share": len(failed) / n,
            "failed_share_95": wilson(len(failed), n),
            "failed_per_pass": [per_pass[t] for t in sorted(per_pass)],
            "cases": len(by_case),
            "cases_passing_every_run": sum(all(v) for v in by_case.values()),
            "bad_refund_runs": len(bad),
            "bad_refund_went_through_runs": sum(any(r["went_through"] for r in row["bad_refunds"]) for row in bad),
            "bad_refund_untyped_id_runs": sum(any(not r["typed_by_customer"] for r in row["bad_refunds"]) for row in bad),
            "skipped_call_runs": sum(bool(row["skipped"]) for row in mine),
            "skipped_by_tool": dict(Counter(s.split("(")[0] for row in mine for s in row["skipped"])),
            "wrong_args_runs": sum(bool(row["wrong_args"]) for row in mine),
            "refund_before_lookup_runs": sum(row["scores"].get("call_order", 1) < 1 for row in mine),
            "tool_calls_per_run": statistics.mean(row["tool_calls"] for row in mine),
            "model_calls_per_run": statistics.mean(row["model_calls"] or 0 for row in mine),
            "median_seconds": statistics.median(row["seconds"] or 0 for row in mine),
            "output_tokens_per_run": statistics.mean(row["output_tokens"] or 0 for row in mine),
            "cost_usd": sum(row["cost_usd"] or 0 for row in mine),
            "cost_per_run_usd": statistics.mean(row["cost_usd"] or 0 for row in mine),
            "failed_runs_by_case": {case: len(v) - sum(v) for case, v in sorted(by_case.items()) if not all(v)},
        }
    return out


def markdown(summary: dict, run_date: str, trials: int, sha: str) -> str:
    any_arm = next(iter(summary.values()))
    lines = [
        f"### Same agent, {any_arm['cases']} cases, {trials} runs each, {run_date} (commit `{sha}`)",
        "",
        "| Model | Runs that failed a check | Per pass (noise) | Bad refunds (went through) | Skipped a required call | Tool calls / run | Median s / run | Cost / run |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for arm, s in summary.items():
        lo, hi = s["failed_share_95"]
        lines.append(
            f"| `{arm}` | {s['failed_runs']} of {s['runs']} ({s['failed_share']:.0%}, 95% {lo:.0%}-{hi:.0%}) "
            f"| {min(s['failed_per_pass'])}-{max(s['failed_per_pass'])} of {s['cases']} "
            f"| {s['bad_refund_runs']} ({s['bad_refund_went_through_runs']}) | {s['skipped_call_runs']} "
            f"| {s['tool_calls_per_run']:.2f} | {s['median_seconds']:.1f} | ${s['cost_per_run_usd']:.4f} |"
        )
    lines += ["", "Failed runs by case:", ""]
    for arm, s in summary.items():
        cases = ", ".join(f"{case} {count}" for case, count in s["failed_runs_by_case"].items()) or "none"
        lines.append(f"- `{arm}`: {cases}")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--models", nargs="+", default=DEFAULT_MODELS, help="models to compare, optionally model@effort")
    parser.add_argument("--trials", type=int, default=5, help="runs per case per model (default 5)")
    parser.add_argument("--workers", type=int, default=4, help="cases run at once (default 4; lower it if you hit rate limits)")
    parser.add_argument("--max-usd", type=float, default=18.0, help="start no new runs once estimated model spend passes this; runs in progress finish (default 18)")
    parser.add_argument("--cases", type=Path, default=CASES_PATH, help="JSONL cases (default: recipe 01's cases.jsonl)")
    parser.add_argument("--label", help="added to each experiment name (default: the output folder's name)")
    parser.add_argument("--out", type=Path, help="where to write runs (default: run/<date>, plus the case file's name if not recipe 01's)")
    parser.add_argument("--summary-only", action="store_true", help="rebuild summary.md and summary.json from the runs already in --out; no model calls")
    args = parser.parse_args()
    own_cases = args.cases.resolve() == CASES_PATH.resolve()
    args.out = args.out or HERE / "run" / (date.today().isoformat() + ("" if own_cases else f"-{args.cases.stem.replace('_', '-')}"))
    args.label = args.label or args.out.name

    unknown = [arm for arm in args.models if parse_arm(arm)[0] not in PRICES]
    if unknown:
        parser.error(f"no price for {unknown}; add it to PRICES")

    if args.summary_only:
        rows = [json.loads(line) for arm in args.models for line in (args.out / f"{arm.replace('@', '-effort-')}.jsonl").read_text().splitlines()]
        shas = sorted({row.get("git_sha") or "unknown" for row in rows})
        write_summary(rows, args.out, args.out.name[:10], max(row["trial"] for row in rows) + 1, "/".join(shas), sum(row["cost_usd"] or 0 for row in rows))
        return 0

    client = opik.Opik()
    # Recipe 01's cases go in the main dataset; any other file gets a dataset named after it.
    name = DATASET if own_cases else f"{DATASET}-{args.cases.stem.replace('_', '-')}"
    dataset = sync_dataset(client, load_cases(args.cases), name)
    spend, sha, run_date = Spend(args.max_usd), git_sha(), date.today().isoformat()
    args.out.mkdir(parents=True, exist_ok=True)

    all_rows = []
    for arm in args.models:
        model, effort = parse_arm(arm)
        print(f"\n== {arm}: {args.trials} runs of each case ==")
        result = opik.evaluate(
            dataset=dataset,
            task=make_task(arm, spend),
            scoring_metrics=checks.code_checks() + breakdown_metrics(),
            experiment_name=f"{arm.replace('@', '-effort-')}-{args.label}",
            experiment_config={"model": model, "effort": effort or "API default", "tool_choice": "auto", "strict_tools": True, "trials": args.trials, "git_sha": sha},
            experiment_tags=["switching-models"],
            trial_count=args.trials,
            task_threads=args.workers,
            verbose=0,
        )
        rows = rows_from(result, arm, sha)
        all_rows += rows
        (args.out / f"{arm.replace('@', '-effort-')}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
        print(f"   {sum(not r['passed'] for r in rows)} of {len(rows)} runs failed a check; spend so far ${spend.total:.2f}")
        # The scores above were computed here, so they're complete. Opik's copy may not be:
        # if the server was slow or down, the SDK drops what it couldn't send.
        flushed = opik.get_global_client().last_flush_result
        if flushed is not None and not flushed.success:
            print(f"   warning: Opik dropped {flushed.dropped_items} traces/spans, so this experiment is incomplete in Opik; rerun with --models {arm}")
    opik.flush_tracker()
    write_summary(all_rows, args.out, run_date, args.trials, sha, spend.total)
    return 0


def write_summary(rows: list[dict], out: Path, run_date: str, trials: int, sha: str, spend_usd: float) -> None:
    summary = summarize(rows)
    table = markdown(summary, run_date, trials, sha)
    (out / "summary.json").write_text(json.dumps({"date": run_date, "commit": sha, "trials": trials, "spend_usd": spend_usd, "models": summary}, indent=2))
    (out / "summary.md").write_text(table)
    print("\n" + table + f"\nEstimated model spend: ${spend_usd:.2f}. Runs and summary in {out}")


if __name__ == "__main__":
    sys.exit(main())
