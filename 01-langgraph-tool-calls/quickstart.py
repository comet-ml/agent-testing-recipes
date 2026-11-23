"""See a LangGraph agent's tool calls in Opik in about five minutes.

    export ANTHROPIC_API_KEY=...
    uv run python 01-langgraph-tool-calls/quickstart.py

One customer message, one traced run of the refund agent, then open the link
Opik prints: the trace shows each tool span with its arguments.
"""

import opik
from opik.integrations.langchain import OpikTracer, track_langgraph

from refund_agent import build_agent


def main(model=None, message: str = "The boots from order A1001 don't fit. I'd like a refund.") -> str:
    # track_langgraph adds the tracer to every run of this graph.
    agent = track_langgraph(build_agent(model), OpikTracer(project_name="agent-testing-quickstart"))
    result = agent.invoke({"messages": [{"role": "user", "content": message}]})
    for step in result["messages"]:
        for call in getattr(step, "tool_calls", None) or []:
            print(f"tool call: {call['name']}({call['args']})")
    reply = result["messages"][-1].text
    print(f"reply: {reply}")
    opik.flush_tracker()  # send the last spans before the process exits
    return reply


if __name__ == "__main__":
    main()
