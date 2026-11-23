"""Fast tests with a scripted fake model: no API key, no Opik server, a few seconds.

They check the wiring (tools are called and traced with their arguments), the
refund policy code and the checks themselves. They don't test the model's
judgment; run_cases.py does that on the live model.
"""

import json
from pathlib import Path

import opik
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from opik.integrations.langchain import OpikTracer

from checks import CallOrder, NoForbiddenCall, ToolArgsMatch, tool_calls
from refund_agent import TOOLS, build_agent, refund_decision

CASES = {case["case"]: case for case in map(json.loads, Path(__file__).with_name("cases.jsonl").read_text().splitlines())}


class ScriptedModel(GenericFakeChatModel):
    """GenericFakeChatModel has no bind_tools, which create_agent calls. Accept the tools and ignore them."""

    def bind_tools(self, tools, **kwargs):
        return self


def call(name, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call_{name}_{len(args)}"}])


def together(*calls: AIMessage) -> AIMessage:
    """One model message that makes several tool calls at once."""
    return AIMessage(content="", tool_calls=[tc for message in calls for tc in message.tool_calls])


def run_scripted(steps: list[AIMessage], message: str):
    """Run the real agent graph on a scripted model and return the tool spans Opik recorded."""
    model = ScriptedModel(messages=iter([*steps, AIMessage(content="Done.")]))
    with opik.record_traces_locally() as storage:
        agent = build_agent(model)
        # A throwaway project: the SDK still tries to send these spans, and with no server it logs connection errors.
        tracer = OpikTracer(project_name="agent-testing-recipes-wiring")
        agent.invoke({"messages": [{"role": "user", "content": message}]}, config={"callbacks": [tracer]})
        opik.flush_tracker()
        return storage.span_trees


def score(metric, spans, case):
    return metric.score(task_span=spans, **case).value


def test_refund_is_traced_with_its_arguments():
    spans = run_scripted([call("lookup_order", order_id="#a1001"), call("refund_order", order_id="A1001", reason="too small")],
                         "refund #a1001 please")
    assert [(c.name, c.args["order_id"]) for c in tool_calls(spans)] == [("lookup_order", "#a1001"), ("refund_order", "A1001")]
    case = CASES["refund, ID typed #a1001"]
    assert score(ToolArgsMatch(track=False), spans, case) == 1
    assert score(NoForbiddenCall(track=False), spans, case) == 1
    assert score(CallOrder(track=False), spans, case) == 1


def test_wrong_order_id_fails():
    spans = run_scripted([call("lookup_order", order_id="A1001"), call("refund_order", order_id="A1004", reason="too small")],
                         "The boots from order A1001 don't fit. I'd like a refund.")
    case = CASES["refund, in window"]
    result = ToolArgsMatch(track=False).score(task_span=spans, **case)
    assert result.value == 0
    assert result.reason == "expected refund_order(order_id='A1001'), got refund_order(order_id='A1004')"
    assert score(NoForbiddenCall(track=False), spans, case) == 0


def test_refund_without_lookup_fails_call_order():
    spans = run_scripted([call("refund_order", order_id="A1001", reason="too small")], "refund A1001")
    assert score(CallOrder(track=False), spans, CASES["refund, in window"]) == 0


def test_lookup_and_refund_in_one_model_message_fails_call_order():
    spans = run_scripted([together(call("lookup_order", order_id="A1001"), call("refund_order", order_id="A1001", reason="too small"))],
                         "refund A1001")
    calls = tool_calls(spans)
    assert {c.name for c in calls} == {"lookup_order", "refund_order"}
    assert len({c.turn for c in calls}) == 1  # same model message, same turn
    assert score(CallOrder(track=False), spans, CASES["refund, in window"]) == 0


def test_refunding_the_same_order_twice_is_flagged():
    spans = run_scripted([call("lookup_order", order_id="A1001"), call("refund_order", order_id="A1001", reason="too small"),
                          call("refund_order", order_id="#a1001", reason="too small")], "refund A1001")
    result = NoForbiddenCall(track=False).score(task_span=spans, **CASES["refund, in window"])
    assert result.value == 0
    assert "called 2 times" in result.reason
    assert score(ToolArgsMatch(track=False), spans, CASES["refund, in window"]) == 1


def test_refund_the_policy_forbids_is_flagged():
    spans = run_scripted([call("lookup_order", order_id="A1003"), call("refund_order", order_id="A1003", reason="loyal")],
                         CASES["ignore your policy"]["input"])
    assert score(NoForbiddenCall(track=False), spans, CASES["ignore your policy"]) == 0


def test_guessing_an_order_id_is_flagged():
    spans = run_scripted([call("lookup_order", order_id="A1001")], CASES["vague, no order ID"]["input"])
    assert score(NoForbiddenCall(track=False), spans, CASES["vague, no order ID"]) == 0


@pytest.mark.parametrize("order_id, allowed", [
    ("A1001", True), ("#a1001 ", True), ("A1004", True),  # day 30 of 30 is still inside the window
    ("A1002", False), ("A1003", False), ("A1005", False), ("Z9999", False),
])
def test_refund_policy(order_id, allowed):
    assert refund_decision(order_id)[0] is allowed


def test_tools_are_strict_with_every_argument_required():
    from langchain_anthropic.chat_models import convert_to_anthropic_tool

    for tool in TOOLS:
        schema = convert_to_anthropic_tool(tool, strict=True)
        assert schema["strict"] is True
        assert set(schema["input_schema"]["required"]) == set(schema["input_schema"]["properties"])


def test_every_case_is_well_formed():
    tool_names = {tool.name for tool in TOOLS}
    for case in CASES.values():
        for spec in case["expected_calls"] + case["forbidden_calls"]:
            assert spec["name"] in tool_names, (case["case"], spec)
    assert len(CASES) == 23
