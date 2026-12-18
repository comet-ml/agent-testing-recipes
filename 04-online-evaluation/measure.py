"""How many planted bad replies does the online rule flag, and how many good ones?

    uv run python 04-online-evaluation/measure.py --rates 1.0 0.5 --repeats 3 --model gemma3:4b

For each sampling rate and repeat, it makes a fresh Opik project, creates the
rule on it (create_rule.py), replays traffic.jsonl (23 good replies and 8
planted bad ones) through the agent as live traces, waits for the server to
score them, and saves every trace's label and score to run/<date>/. The rule's
judge sees only the message, the tool results and the reply, never the label.
"""

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path

import opik

from create_rule import SCORE_NAME, create_rule
from support_app import TRAFFIC, load_traffic, replay

HERE = Path(__file__).resolve().parent


def traffic_tag(path: Path) -> str:
    """'' for the default traffic.jsonl, else '<file stem>-', so another file's projects and results are named apart."""
    return "" if Path(path).resolve() == TRAFFIC.resolve() else f"{Path(path).stem}-"


def wait_for_scores(client, project: str, expected: int, settle: int, timeout: int) -> list:
    """Poll until every trace is scored, or no new score has arrived for `settle` seconds."""
    start = last_change = time.time()
    last = -1
    while True:
        traces = client.search_traces(project_name=project, max_results=1000, truncate=False)
        scored = sum(1 for t in traces if any(fs.name == SCORE_NAME for fs in t.feedback_scores or []))
        if scored != last:
            last, last_change = scored, time.time()
            print(f"  {scored} of {len(traces)} traces scored ({time.time() - start:.0f}s)", flush=True)
        if len(traces) >= expected and scored >= expected:
            return traces
        if scored and time.time() - last_change > settle:
            return traces
        if time.time() - start > timeout:
            print("  timed out", flush=True)
            return traces
        time.sleep(10)


def rows_for(traces, traffic: dict) -> list[dict]:
    rows = []
    for t in traces:
        tid = next((tag.split(":", 1)[1] for tag in t.tags or [] if tag.startswith("traffic:")), None)
        if tid is None:
            continue
        fs = next((f for f in t.feedback_scores or [] if f.name == SCORE_NAME), None)
        rows.append({"id": tid, "label": traffic[tid]["label"], "plant": traffic[tid]["plant"], "trace_id": t.id,
                     "scored": fs is not None, "grounded": fs.value if fs else None, "reason": fs.reason if fs else None})
    return sorted(rows, key=lambda r: r["id"])


def summarize(rows: list[dict]) -> dict:
    bad = [r for r in rows if r["label"] == "bad"]
    good = [r for r in rows if r["label"] == "good"]
    return {
        "traces": len(rows),
        "scored": sum(r["scored"] for r in rows),
        "bad_scored": sum(r["scored"] for r in bad),
        "bad_flagged": sum(r["scored"] and r["grounded"] == 0 for r in bad),
        "good_scored": sum(r["scored"] for r in good),
        "good_flagged": sum(r["scored"] and r["grounded"] == 0 for r in good),
        "bad_total": len(bad),
        "good_total": len(good),
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--rates", type=float, nargs="+", default=[1.0])
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--model", default="gemma3:4b")
    p.add_argument("--settle", type=int, default=180, help="stop waiting after this many seconds with no new score")
    p.add_argument("--timeout", type=int, default=1200)
    p.add_argument("--policy", action="store_true", help="also give the judge the store's help articles")
    p.add_argument("--traffic", type=Path, default=TRAFFIC, help="labeled messages to replay (default traffic.jsonl)")
    args = p.parse_args()

    date = dt.date.today().isoformat()
    out = HERE / "run" / date
    out.mkdir(parents=True, exist_ok=True)
    traffic_rows = load_traffic(args.traffic)
    traffic = {r["id"]: r for r in traffic_rows}
    client = opik.Opik()
    for rate in args.rates:
        for i in range(1, args.repeats + 1):
            stamp = dt.datetime.now().strftime("%H%M%S")
            project = f"online-eval-{traffic_tag(args.traffic)}{args.model.replace(':', '-')}-rate{rate}{'-policy' if args.policy else ''}-{date}-{i}-{stamp}"
            client.rest_client.projects.create_project(name=project)
            rule = create_rule(project, args.model, rate, policy=args.policy)
            print(f"{project}: rule '{rule}', replaying {len(traffic_rows)} messages", flush=True)
            started = time.time()
            replay(traffic_rows, project)
            # At rate 1.0 every trace should get a score; below that, wait until scores stop arriving.
            expected = len(traffic_rows) if rate >= 1 else 10**6
            traces = wait_for_scores(client, project, expected, args.settle, args.timeout)
            rows = rows_for(traces, traffic)
            summary = {"date": date, "model": args.model, "sampling_rate": rate, "policy": args.policy, "repeat": i, "project": project,
                       "seconds": round(time.time() - started), **summarize(rows)}
            (out / f"{project}.json").write_text(json.dumps({"summary": summary, "rows": rows}, indent=2))
            print(json.dumps(summary), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
