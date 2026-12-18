"""The refund agent as it would run in production: one traced function per customer message.

Each call is one Opik trace. Its input is the customer's message; its output is
the reply plus every tool result the agent saw. The online evaluation rule reads
those two fields, so the judge can compare the reply with what the tools said.

    from support_app import answer
    answer("Where is my order A1002?")              # Claude Sonnet 5.5 (needs ANTHROPIC_API_KEY)
    answer("Where is my order A1002?", model=m)     # any LangChain chat model with bind_tools
"""

import json
from pathlib import Path

import opik
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, ToolMessage
from opik.integrations.langchain import OpikTracer

from refund_agent import build_agent

PROJECT = "refund-agent-production"


class ScriptedModel(GenericFakeChatModel):
    """Plays back fixed model messages. GenericFakeChatModel has no bind_tools, which create_agent calls."""

    def bind_tools(self, tools, **kwargs):
        return self


def scripted_model(steps: list[list[dict]], reply: str) -> ScriptedModel:
    """A fake model that makes these tool calls (one list per model turn), then gives this reply."""
    messages = [
        AIMessage(content="", tool_calls=[
            {"name": c["name"], "args": c["args"], "id": f"call_{turn}_{i}"} for i, c in enumerate(calls)
        ])
        for turn, calls in enumerate(steps)
    ]
    return ScriptedModel(messages=iter([*messages, AIMessage(content=reply)]))


def tool_results(messages) -> list[dict]:
    """Every tool result in the conversation, as {tool, result}."""
    found = []
    for message in messages:
        if isinstance(message, ToolMessage):
            try:
                result = json.loads(message.content)
            except (TypeError, ValueError):
                result = message.content
            found.append({"tool": message.name, "result": result})
    return found


def answer(message: str, model=None, project_name: str = PROJECT, tags: list[str] | None = None) -> dict:
    """Run the agent on one customer message and log it as one Opik trace."""

    @opik.track(name="support_reply", project_name=project_name, tags=tags)
    def support_reply(message: str) -> dict:
        agent = build_agent(model)
        # Inside a tracked function, the tracer adds the agent's spans to this trace.
        result = agent.invoke({"messages": [{"role": "user", "content": message}]},
                              config={"callbacks": [OpikTracer(project_name=project_name)]})
        return {"reply": result["messages"][-1].text, "tool_results": tool_results(result["messages"])}

    return support_reply(message)


TRAFFIC = Path(__file__).with_name("traffic.jsonl")


def load_traffic(path: Path = TRAFFIC) -> list[dict]:
    """Recorded customer messages, each with the tool calls and reply to play back, and a good/bad label."""
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def replay(rows: list[dict], project_name: str = PROJECT) -> None:
    """Send recorded traffic through the real agent graph and tools, with a scripted model, as live traces.

    The label goes in a tag so you can count results later; the rule's judge sees only the message,
    the tool results and the reply.
    """
    for row in rows:
        answer(row["input"], scripted_model(row["steps"], row["reply"]), project_name, tags=[f"traffic:{row['id']}"])
    opik.flush_tracker()
