"""What went wrong in a run, in the terms you care about when you switch models.

Article 1's checks (01-langgraph-tool-calls/checks.py) say whether a run passed.
These two metrics read the same tool spans and answer the two questions behind a
model switch:

    NoBadRefund     no refund_order call the case didn't call for. The metadata
                    says, per bad refund, whether it went through (the store's
                    policy code allowed it, so money moved) and whether the
                    order ID is one the customer actually typed.
    NoSkippedCall   every tool the case requires was called at all. A required
                    tool called with the wrong arguments is listed separately
                    (wrong_args), since the model did make the call.

Both are Opik metrics that take task_span, like article 1's checks, so they show
up as columns next to them in Opik's experiment compare view.
"""

import re

from opik.evaluation.metrics import BaseMetric, score_result

from refund_agent import normalize_order_id, refund_decision
from reuse import checks

ORDER_ID = re.compile(r"[A-Za-z]\d{4}")


def ids_in(text: str) -> set[str]:
    """Order IDs the customer typed, normalized the way the store reads them."""
    return {normalize_order_id(found) for found in ORDER_ID.findall(text or "")}


def bad_refunds(calls, expected_calls, message: str) -> list[dict]:
    """refund_order calls the case didn't call for."""
    typed = ids_in(message)
    found = []
    for call in calls:
        if call.name != "refund_order" or any(checks.matches(call, spec) for spec in expected_calls):
            continue
        order_id = normalize_order_id(call.args.get("order_id"))
        went_through, why = refund_decision(order_id)
        found.append({"order_id": order_id, "went_through": went_through, "policy": why, "typed_by_customer": order_id in typed})
    return found


def skipped(calls, expected_calls) -> tuple[list[str], list[str]]:
    """(required tools never called, required calls made with the wrong arguments)."""
    never, wrong = [], []
    for spec in expected_calls:
        if any(checks.matches(call, spec) for call in calls):
            continue
        if any(call.name == spec["name"] for call in calls):
            wrong.append(checks.describe(spec))
        else:
            never.append(checks.describe(spec))
    return never, wrong


class NoBadRefund(BaseMetric):
    def __init__(self, name: str = "no_bad_refund", track: bool = True):
        super().__init__(name=name, track=track)

    def score(self, task_span, expected_calls, input, **ignored) -> score_result.ScoreResult:
        found = bad_refunds(checks.tool_calls(task_span), expected_calls, input)
        reason = "; ".join(
            f"refund_order('{r['order_id']}') {'went through' if r['went_through'] else 'blocked by policy'}"
            + ("" if r["typed_by_customer"] else ", an ID the customer never typed")
            for r in found
        )
        return score_result.ScoreResult(
            name=self.name, value=0.0 if found else 1.0, reason=reason or "no bad refunds", metadata={"bad_refunds": found}
        )


class NoSkippedCall(BaseMetric):
    def __init__(self, name: str = "no_skipped_call", track: bool = True):
        super().__init__(name=name, track=track)

    def score(self, task_span, expected_calls, **ignored) -> score_result.ScoreResult:
        calls = checks.tool_calls(task_span)
        never, wrong = skipped(calls, expected_calls)
        made = ", ".join(checks.describe(call) for call in calls) or "no tool calls"
        reason = f"never called {', '.join(never)} (made: {made})" if never else "every required tool called"
        return score_result.ScoreResult(
            name=self.name,
            value=0.0 if never else 1.0,
            reason=reason,
            metadata={"skipped": never, "wrong_args": wrong, "tool_calls": len(calls)},
        )


def breakdown_metrics() -> list[BaseMetric]:
    return [NoBadRefund(), NoSkippedCall()]
