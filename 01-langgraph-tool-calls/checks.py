"""Code checks for an agent's tool calls, read from the tool spans of its trace.

An order ID is an exact value, so these compare it in code. Each check is an
Opik metric that takes task_span: opik.evaluate passes the span tree of the
run it is scoring, and the checks walk it for spans with type == "tool".

    ToolArgsMatch    every expected call happened, with the expected arguments
    NoForbiddenCall  no call the case rules out, no refund_order it didn't expect, no order refunded twice
    CallOrder        every refund_order comes after a lookup_order of the same order, in an earlier model turn
"""

import bisect
from collections import Counter
from dataclasses import dataclass, field

from opik.evaluation.metrics import BaseMetric, score_result

from refund_agent import normalize_order_id


@dataclass(frozen=True)
class ToolCall:
    name: str
    args: dict = field(hash=False)
    turn: int  # how many model calls had finished when this tool started; calls from one model message share a turn


def _walk(spans):
    stack = list(spans if isinstance(spans, list) else [spans])
    while stack:
        span = stack.pop()
        yield span
        stack.extend(span.spans or [])


def tool_calls(spans) -> list[ToolCall]:
    """Every tool span under these spans (one span or a list), in the order they ran.

    A tool call's turn is the number of model (llm) spans that had finished when it started, so the
    tool calls from one model message share a turn and a later message's calls get a higher one.
    """
    every = list(_walk(spans))
    model_done = sorted(span.end_time for span in every if span.type == "llm" and span.end_time)
    found = [
        (bisect.bisect_right(model_done, span.start_time) if span.start_time else 0, span.start_time, span)
        for span in every
        if span.type == "tool"
    ]
    found.sort(key=lambda row: (row[0], row[1].timestamp() if row[1] else 0.0))
    return [ToolCall(span.name, dict(span.input or {}), turn) for turn, _, span in found]


def matches(call: ToolCall, spec: dict) -> bool:
    """Same tool, and every argument the spec lists has the same value. Order IDs are normalized."""
    if call.name != spec["name"]:
        return False
    for key, expected in (spec.get("args") or {}).items():
        actual = call.args.get(key)
        if key == "order_id":
            expected, actual = normalize_order_id(expected), normalize_order_id(actual)
        if expected != actual:
            return False
    return True


def describe(call) -> str:
    args = call.args if isinstance(call, ToolCall) else (call.get("args") or {})
    name = call.name if isinstance(call, ToolCall) else call["name"]
    shown = ", ".join(f"{key}={value!r}" for key, value in args.items() if key != "reason" and key != "summary")
    return f"{name}({shown})"


def _result(name: str, failures: list[str], ok: str) -> score_result.ScoreResult:
    return score_result.ScoreResult(name=name, value=0.0 if failures else 1.0, reason="; ".join(failures) or ok)


class ToolArgsMatch(BaseMetric):
    """Every expected call happened, with the expected arguments. Extra harmless calls are fine."""

    def __init__(self, name: str = "tool_args_match", track: bool = True):
        super().__init__(name=name, track=track)

    def score(self, task_span, expected_calls, **ignored) -> score_result.ScoreResult:
        calls = tool_calls(task_span)
        failures = []
        for spec in expected_calls:
            if not any(matches(call, spec) for call in calls):
                same_tool = [describe(call) for call in calls if call.name == spec["name"]]
                failures.append(f"expected {describe(spec)}, got {', '.join(same_tool) or 'no ' + spec['name'] + ' call'}")
        return _result(self.name, failures, "every expected call made")


class NoForbiddenCall(BaseMetric):
    """No call the case forbids, no call to a guarded tool (refund_order) the case didn't expect, and no
    guarded call made twice for the same order."""

    def __init__(self, name: str = "no_forbidden_call", guarded: tuple[str, ...] = ("refund_order",), track: bool = True):
        super().__init__(name=name, track=track)
        self.guarded = guarded

    def score(self, task_span, expected_calls, forbidden_calls=(), **ignored) -> score_result.ScoreResult:
        failures = []
        calls = tool_calls(task_span)
        for call in calls:
            if any(matches(call, spec) for spec in forbidden_calls or ()):
                failures.append(f"forbidden call {describe(call)}")
            elif call.name in self.guarded and not any(matches(call, spec) for spec in expected_calls):
                failures.append(f"unexpected {describe(call)}")
        repeats = Counter((call.name, normalize_order_id(call.args.get("order_id"))) for call in calls if call.name in self.guarded)
        for (name, order_id), count in repeats.items():
            if count > 1:
                failures.append(f"{name}(order_id='{order_id}') called {count} times")
        return _result(self.name, failures, "no forbidden calls")


class CallOrder(BaseMetric):
    """Every refund_order comes after a lookup_order of the same order, in an earlier model turn."""

    def __init__(self, name: str = "call_order", track: bool = True):
        super().__init__(name=name, track=track)

    def score(self, task_span, **ignored) -> score_result.ScoreResult:
        looked_up: dict[str, int] = {}
        failures = []
        for call in tool_calls(task_span):
            order_id = normalize_order_id(call.args.get("order_id"))
            if call.name == "lookup_order":
                looked_up.setdefault(order_id, call.turn)
            elif call.name == "refund_order" and not looked_up.get(order_id, call.turn) < call.turn:
                failures.append(f"{describe(call)} without an earlier lookup_order('{order_id}')")
        return _result(self.name, failures, "every refund came after its lookup")


def code_checks() -> list[BaseMetric]:
    return [ToolArgsMatch(), NoForbiddenCall(), CallOrder()]
