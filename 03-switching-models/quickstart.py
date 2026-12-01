"""Just want to see it? One customer message, two models, both traces in Opik.

    export ANTHROPIC_API_KEY=...
    export OPIK_URL_OVERRIDE=http://localhost:5173/api      # local Opik
    uv run python 03-switching-models/quickstart.py

Sends the same message to the same agent on Claude Sonnet 5.5 and Claude Haiku
5.5, prints the tool calls each one made, and logs both runs to the Opik project
"switching-models-quickstart". Costs about a cent.
"""

import opik
from langchain_anthropic import ChatAnthropic
from opik.integrations.langchain import OpikTracer

from refund_agent import build_agent

# Two orders, two different right answers: A1001 is damaged, so it goes to a person
# (escalate_to_human, not a refund); A1004 is refunded after its lookup.
MESSAGE = "The boots in A1001 arrived torn at the seam. Separately, please refund A1004, wrong size."
MODELS = ["claude-sonnet-5-5", "claude-haiku-5-5"]

for model in MODELS:
    agent = build_agent(ChatAnthropic(model=model, max_tokens=8192))
    tracer = OpikTracer(project_name="switching-models-quickstart", tags=[model])
    result = agent.invoke({"messages": [{"role": "user", "content": MESSAGE}]}, config={"callbacks": [tracer]})

    calls = [f"{c['name']}({c['args'].get('order_id', '')!r})" for m in result["messages"] if m.type == "ai" for c in m.tool_calls]
    print(f"\n{model}\n  tool calls: {' -> '.join(calls) or 'none'}\n  reply: {result['messages'][-1].text}")

opik.flush_tracker()
print("\nBoth traces are in Opik, project switching-models-quickstart.")
