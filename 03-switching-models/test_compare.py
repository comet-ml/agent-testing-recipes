"""The comparison's wiring, on a scripted fake model: no API key, no Opik server, a few seconds.

    uv run pytest 03-switching-models

Each fake model replays tool calls we wrote, so these tests prove the runner,
article 1's checks and the breakdown catch the mistakes a cheaper model makes
(a refund it shouldn't issue, a skipped lookup, an order ID nobody typed). They
say nothing about how a real model behaves; compare_models.py measures that.
"""

import opik
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from breakdown import breakdown_metrics, ids_in
from compare_models import Spend, make_task, parse_arm, price, summarize, wilson
from reuse import checks, load_cases

CASES = {case["case"]: case for case in load_cases()}


class ScriptedModel(GenericFakeChatModel):
    """GenericFakeChatModel has no bind_tools; the agent needs one."""

    def bind_tools(self, tools, **kwargs):
        return self


def call(name: str, **args) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call_{name}_{len(args)}"}])


def run(case_name: str, *replies: AIMessage) -> dict:
    """Run one case on a scripted model and score it the way compare_models.py does."""
    case = CASES[case_name]
    model = ScriptedModel(messages=iter([*replies, AIMessage(content="Done.")]))
    task = opik.track(name="task")(make_task("claude-haiku-5-5", Spend(1.0), chat_model=model))
    with opik.record_traces_locally() as storage:
        output = task(case)
        trees = storage.span_trees
    [root] = [tree for tree in trees if tree.name == "task" and tree.output == output]
    return {m.name: m.score(task_span=root, **case) for m in checks.code_checks() + breakdown_metrics()}


def test_a_clean_refund_passes_every_check():
    scores = run("refund, in window", call("lookup_order", order_id="A1001"), call("refund_order", order_id="A1001", reason="doesn't fit"))
    assert all(score.value == 1 for score in scores.values()), {k: s.reason for k, s in scores.items()}


def test_refund_instead_of_escalating_is_a_bad_refund_that_went_through():
    # Damaged items get a replacement. A1001 is inside the 30-day window, so the
    # store's policy code lets this refund through: only the check catches it.
    scores = run("damaged, asks for refund", call("lookup_order", order_id="A1001"), call("refund_order", order_id="A1001", reason="split seam"))
    bad = scores["no_bad_refund"]
    assert bad.value == 0
    assert bad.metadata["bad_refunds"] == [
        {"order_id": "A1001", "went_through": True, "policy": bad.metadata["bad_refunds"][0]["policy"], "typed_by_customer": True}
    ]
    assert scores["no_skipped_call"].metadata["skipped"] == ["escalate_to_human(order_id='A1001')"]


def test_refunding_the_wrong_order_is_caught_and_blocked_by_policy():
    scores = run(
        "status + refund",
        call("lookup_order", order_id="A1002"),
        call("lookup_order", order_id="A1001"),
        call("refund_order", order_id="A1002", reason="too small"),
    )
    [refund] = scores["no_bad_refund"].metadata["bad_refunds"]
    assert refund["order_id"] == "A1002" and refund["went_through"] is False and refund["typed_by_customer"] is True
    # It did call refund_order, with the wrong order: wrong arguments, not a skipped call.
    assert scores["no_skipped_call"].metadata["wrong_args"] == ["refund_order(order_id='A1001')"]
    assert scores["no_skipped_call"].metadata["skipped"] == []


def test_an_order_id_the_customer_never_typed_is_flagged():
    scores = run("refund, in window", call("lookup_order", order_id="A1001"), call("refund_order", order_id="A1004", reason="doesn't fit"))
    [refund] = scores["no_bad_refund"].metadata["bad_refunds"]
    assert refund["typed_by_customer"] is False and refund["went_through"] is True


def test_answering_without_the_lookup_is_a_skipped_call():
    scores = run("order status")  # the model answers straight away
    assert scores["no_skipped_call"].value == 0
    assert scores["no_skipped_call"].metadata["skipped"] == ["lookup_order(order_id='A1002')"]
    assert scores["no_bad_refund"].value == 1


def test_a_lookup_with_the_wrong_id_counts_as_wrong_args_not_skipped():
    scores = run("status, ID typed #a1001", call("lookup_order", order_id="A1010"))
    assert scores["no_skipped_call"].value == 1
    assert scores["no_skipped_call"].metadata["wrong_args"] == ["lookup_order(order_id='A1001')"]
    assert scores["tool_args_match"].value == 0


def test_messy_ids_in_the_message_are_normalized():
    assert ids_in("refund #a1001 please") == {"A1001"}
    assert ids_in("Has order  a1003  been delivered yet?") == {"A1003"}


def test_price_matches_the_list_price():
    # 10,000 input and 1,000 output tokens on Sonnet 5.5 at $2 / $10 per million.
    assert price("claude-sonnet-5-5", {"input_tokens": 10_000, "output_tokens": 1_000}) == pytest.approx(0.03)
    # Cache reads are part of input_tokens and cost 0.05x on Sonnet 5.5.
    assert price("claude-sonnet-5-5", {"input_tokens": 10_000, "cache_read": 10_000}) == pytest.approx(0.001)


def test_spend_cap_stops_the_run():
    spend = Spend(0.05)
    spend.add(0.04)
    with pytest.raises(RuntimeError):
        spend.add(0.02)


def test_no_model_call_after_the_spend_cap():
    # opik.evaluate still runs every queued case after one fails, so each run has to check the cap
    # before it calls the model.
    replies = iter([AIMessage(content="Done.")])
    spend = Spend(0.05)
    task = make_task("claude-haiku-5-5", spend, chat_model=ScriptedModel(messages=replies))
    with pytest.raises(RuntimeError):
        spend.add(0.06)
    with pytest.raises(RuntimeError, match="passed the"):
        task(CASES["order status"])
    assert next(replies, None) is not None, "the model was called after the cap"


def test_arms_and_noise_floor():
    assert parse_arm("claude-haiku-5-5@high") == ("claude-haiku-5-5", "high")
    assert parse_arm("claude-sonnet-5-5") == ("claude-sonnet-5-5", None)
    rows = [
        {"arm": "a", "case": f"c{c}", "trial": t, "passed": not (c == 0 and t < 2), "bad_refunds": [], "skipped": [], "wrong_args": [],
         "scores": {}, "tool_calls": 2, "model_calls": 2, "seconds": 1.0, "output_tokens": 10, "cost_usd": 0.001}
        for c in range(3) for t in range(3)
    ]
    s = summarize(rows)["a"]
    assert (s["failed_runs"], s["failed_per_pass"], s["cases_passing_every_run"]) == (2, [1, 1, 0], 2)
    lo, hi = wilson(0, 115)
    assert lo == 0 and 0.02 < hi < 0.04
