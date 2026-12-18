"""What an online evaluation rule's judge costs per day and per month.

    uv run python 04-online-evaluation/judge_cost.py --traces-per-day 20000 --sampling-rate 0.1 \\
        --input-tokens 1200 --output-tokens 60 --input-price 0.25 --output-price 2.00

    # or read the judge's average tokens from the rule's own traces in Opik
    uv run python 04-online-evaluation/judge_cost.py --traces-per-day 20000 --sampling-rate 0.1 \\
        --tokens-from-project refund-agent-production --input-price 0.25 --output-price 2.00

The prices in these examples are made up. Prices are inputs, in dollars per million tokens: read them from your model
provider's pricing page on the day you run this. Token counts per judged trace
come from your own traffic. Opik logs every judge call a rule makes as an
"online_evaluation" trace in the same project, with its token usage, so
--tokens-from-project averages those. Tokens from a local judge are counted by
its own tokenizer, so a hosted model's count for the same prompt will differ
somewhat. A local judge (Ollama) costs no per-token fee, so pass prices of 0
and count its hardware instead.
"""

import argparse
import sys

DAYS_PER_MONTH = 30


def judge_cost(traces_per_day: float, sampling_rate: float, input_tokens: float, output_tokens: float,
               input_price: float, output_price: float, calls_per_trace: float = 1.0) -> dict:
    """Judged traces and dollars per day and month. Prices are per million tokens."""
    if not 0 <= sampling_rate <= 1:
        raise ValueError("sampling_rate must be between 0 and 1")
    judged_per_day = traces_per_day * sampling_rate
    per_trace = calls_per_trace * (input_tokens * input_price + output_tokens * output_price) / 1_000_000
    per_day = judged_per_day * per_trace
    return {
        "judged_per_day": judged_per_day,
        "cost_per_judged_trace": per_trace,
        "cost_per_day": per_day,
        "cost_per_month": per_day * DAYS_PER_MONTH,
    }


def judge_tokens(project: str, max_results: int = 1000) -> tuple[float, float, int]:
    """Average prompt and completion tokens over the rule's judge calls in this project."""
    import opik

    traces = opik.Opik().search_traces(project_name=project, filter_string='name = "online_evaluation"',
                                       max_results=max_results)
    usage = [t.usage for t in traces if t.usage and t.usage.get("prompt_tokens")]
    if not usage:
        raise SystemExit(f"no judge calls with token usage in project '{project}'")
    n = len(usage)
    return sum(u["prompt_tokens"] for u in usage) / n, sum(u.get("completion_tokens", 0) for u in usage) / n, n


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--traces-per-day", type=float, required=True)
    p.add_argument("--sampling-rate", type=float, required=True, help="share of traces the rule scores, 0 to 1")
    p.add_argument("--input-tokens", type=float, help="judge prompt tokens per judged trace")
    p.add_argument("--output-tokens", type=float, help="judge answer tokens per judged trace")
    p.add_argument("--tokens-from-project", help="read average judge tokens from this Opik project instead")
    p.add_argument("--input-price", type=float, required=True, help="$ per million input tokens (your input)")
    p.add_argument("--output-price", type=float, required=True, help="$ per million output tokens (your input)")
    p.add_argument("--calls-per-trace", type=float, default=1.0,
                   help="judge calls per judged trace, e.g. 2 if you run two rules (default 1)")
    args = p.parse_args()
    if args.tokens_from_project:
        args.input_tokens, args.output_tokens, n = judge_tokens(args.tokens_from_project)
        print(f"judge tokens, average of {n} calls in '{args.tokens_from_project}': "
              f"{args.input_tokens:,.0f} in, {args.output_tokens:,.0f} out")
    elif args.input_tokens is None or args.output_tokens is None:
        p.error("pass --input-tokens and --output-tokens, or --tokens-from-project")
    r = judge_cost(args.traces_per_day, args.sampling_rate, args.input_tokens, args.output_tokens,
                   args.input_price, args.output_price, args.calls_per_trace)
    print(f"judged traces per day:   {r['judged_per_day']:,.0f}")
    print(f"cost per judged trace:   ${r['cost_per_judged_trace']:.6f}")
    print(f"cost per day:            ${r['cost_per_day']:,.2f}")
    print(f"cost per month (30 days): ${r['cost_per_month']:,.2f}")
    print("(prices are the ones you passed in, not looked up)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
