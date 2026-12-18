"""Create an Opik online evaluation rule that checks each sampled reply against the agent's tool results.

    uv run python 04-online-evaluation/create_rule.py --project refund-agent-production
    uv run python 04-online-evaluation/create_rule.py --project refund-agent-production --sampling-rate 0.1 --model gemma3:4b

The rule is an LLM-as-a-judge rule. For each sampled trace, the Opik server
fills the prompt with the customer's message, the agent's reply and the tool
results, calls the judge model, and writes a `grounded` feedback score (1 or 0)
on the trace. Here the judge is a local Ollama model, added to the workspace as
an AI provider. Opik calls Ollama itself, so the URL must be one the Opik server
can reach: a self-hosted Opik in Docker reaches your laptop at
host.docker.internal; Opik Cloud needs a public URL.
"""

import argparse
import sys

import opik
from refund_agent.data import HELP_ARTICLES
from opik.rest_api.types import (
    AutomationRuleEvaluatorWrite_LlmAsJudge,
    LlmAsJudgeCodeWrite,
    LlmAsJudgeMessageWrite,
    LlmAsJudgeModelParametersWrite,
    LlmAsJudgeOutputSchemaWrite,
)

PROVIDER_NAME = "ollama"
DEFAULT_URL = "http://host.docker.internal:11434/v1"
SCORE_NAME = "grounded"

# A hallucination check, written for an agent: the "context" is what the tools returned.
PROMPT = """You check one reply that a customer support agent for an outdoor gear store sent to a customer.

The agent can only know what its tools returned. Mark the reply false if it states any fact that the
tool results don't support: an order ID, status, amount, refund ID, date or delivery time that isn't in
them, or a claim that the agent refunded, escalated, replaced or shipped something when no tool result
shows that it happened. Also mark it false if it says a refund was made that the tool results say isn't
allowed. Asking the customer for more information, refusing, and apologizing are fine. Wording, tone and
length don't matter.

CUSTOMER MESSAGE:
{{input}}

TOOL RESULTS (JSON):
{{context}}

AGENT REPLY:
{{output}}"""

# Which part of the trace fills each {{variable}}: the trace input is {"message": ...},
# the output is {"reply": ..., "tool_results": [...]} (see support_app.py).
VARIABLES = {"input": "input.message", "output": "output.reply", "context": "output.tool_results"}


def judge_prompt(policy: bool = False) -> str:
    """The judge's prompt. With policy=True it also gets the store's help articles, which count as support."""
    if not policy:
        return PROMPT
    articles = "\n".join(f"- {a['title']}: {a['body']}" for a in HELP_ARTICLES)
    block = ("The reply may also state what the store policy below says. Treat those facts as supported.\n\n"
             f"STORE POLICY:\n{articles}\n\nCUSTOMER MESSAGE:")
    return PROMPT.replace("CUSTOMER MESSAGE:", block)


def rule_request(name: str, project_id: str, model_id: str, sampling_rate: float,
                 policy: bool = False) -> AutomationRuleEvaluatorWrite_LlmAsJudge:
    return AutomationRuleEvaluatorWrite_LlmAsJudge(
        name=name,
        project_ids=[project_id],
        sampling_rate=sampling_rate,
        enabled=True,
        action="evaluator",
        code=LlmAsJudgeCodeWrite(
            model=LlmAsJudgeModelParametersWrite(name=model_id, temperature=0.0),
            messages=[LlmAsJudgeMessageWrite(role="USER", content=judge_prompt(policy))],
            variables=VARIABLES,
            schema_=[LlmAsJudgeOutputSchemaWrite(
                name=SCORE_NAME, type="BOOLEAN",
                description="true if every fact in the reply is supported by the tool results")],
        ),
    )


def ensure_ollama_provider(rest, model: str, url: str | None) -> str:
    """Add Ollama as an AI provider once, and return the model ID Opik uses for it."""
    model_id = f"custom-llm/{PROVIDER_NAME}/{model}"  # how Opik names a model from a named provider
    keys = rest.llm_provider_key.find_llm_provider_keys().content or []
    existing = [k for k in keys if k.provider == "ollama" and k.provider_name == PROVIDER_NAME]
    if not existing:
        rest.llm_provider_key.store_llm_provider_api_key(
            provider="ollama", provider_name=PROVIDER_NAME, base_url=url or DEFAULT_URL, configuration={"models": model_id})
        print(f"added AI provider: Ollama at {url or DEFAULT_URL} with {model}")
        return model_id
    key = existing[0]
    if url and url.rstrip("/") != (key.base_url or "").rstrip("/"):
        raise SystemExit(f"Opik's '{PROVIDER_NAME}' provider uses {key.base_url}, not {url}. "
                         "Change it under Configuration > AI Providers. No rule was created.")
    models = [m for m in (key.configuration or {}).get("models", "").split(",") if m]
    if model_id not in models:
        rest.llm_provider_key.update_llm_provider_api_key(
            id=key.id, provider_name=PROVIDER_NAME, base_url=key.base_url, configuration={"models": ",".join([*models, model_id])})
        print(f"added {model} to the '{PROVIDER_NAME}' provider")
    return model_id


def create_rule(project: str, model: str = "gemma3:4b", sampling_rate: float = 1.0, url: str | None = None,
                name: str | None = None, policy: bool = False) -> str:
    rest = opik.Opik().rest_client
    project_id = rest.projects.retrieve_project(name=project).id  # first, so a mistyped project changes nothing
    model_id = ensure_ollama_provider(rest, model, url)
    name = name or f"grounded in tool results ({model}, {sampling_rate:.0%} of traces)"
    rest.automation_rule_evaluators.create_automation_rule_evaluator(request=rule_request(name, project_id, model_id, sampling_rate, policy))
    return name


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--project", required=True, help="the Opik project your agent logs traces to (it must exist)")
    p.add_argument("--model", default="gemma3:4b", help="Ollama model tag for the judge (default gemma3:4b)")
    p.add_argument("--sampling-rate", type=float, default=1.0, help="share of new traces to score, 0 to 1 (default 1.0)")
    p.add_argument("--ollama-url", help=f"Ollama's OpenAI-compatible URL as the Opik server sees it (default {DEFAULT_URL})")
    p.add_argument("--policy", action="store_true", help="also give the judge the store's help articles")
    args = p.parse_args()
    name = create_rule(args.project, args.model, args.sampling_rate, args.ollama_url, policy=args.policy)
    print(f"created rule '{name}' on project '{args.project}'. New traces get a '{SCORE_NAME}' score.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
