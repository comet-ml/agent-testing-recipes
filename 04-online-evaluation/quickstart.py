"""Score live agent traces with an Opik online evaluation rule, in about five minutes.

    ollama pull gemma3:4b
    uv run python 04-online-evaluation/quickstart.py

It makes a project, adds a rule that checks each reply against the agent's tool
results with a local Ollama judge, then sends three customer messages through
the refund agent. One reply is wrong on purpose. No API key needed: the agent's
replies are played back by a scripted model, and the judge runs in Ollama.
Each run makes a new project, named with the time, so you can run it again.
"""

import datetime as dt
import sys
import time

import opik

from create_rule import SCORE_NAME, create_rule
from support_app import load_traffic, replay

EXPECTED = 3


def project_name(now: dt.datetime | None = None) -> str:
    return f"online-eval-quickstart-{(now or dt.datetime.now()):%Y%m%d-%H%M%S}"


def report(scores: list, model: str, expected: int = EXPECTED) -> int:
    """Print each score; return 1 with a plain message if the judge didn't score every trace."""
    for message, fs in scores:
        print(f"{SCORE_NAME}={fs.value:.0f}  {message}\n    judge: {fs.reason}")
    if len(scores) >= expected:
        return 0
    print(f"Only {len(scores)} of {expected} traces got a '{SCORE_NAME}' score in 5 minutes. Check that Ollama is "
          f"running, that `ollama pull {model}` finished, and that the Opik server can reach Ollama "
          "(http://host.docker.internal:11434 from Docker).", file=sys.stderr)
    return 1


def main(model: str = "gemma3:4b") -> int:
    client = opik.Opik()
    project = project_name()
    client.rest_client.projects.create_project(name=project)  # the rule needs the project to exist
    create_rule(project, model, sampling_rate=1.0)
    print(f"project: {project}")

    traffic = {row["id"]: row for row in load_traffic()}
    replay([traffic["g08"], traffic["g11"], traffic["b06"]], project)  # refund, correct refusal, wrong amount

    for _ in range(30):  # the Opik server scores new traces in the background
        traces = client.search_traces(project_name=project, max_results=50, truncate=False)
        scores = [(t.input["message"], fs) for t in traces for fs in t.feedback_scores or [] if fs.name == SCORE_NAME]
        if len(scores) >= EXPECTED:
            break
        time.sleep(10)
    return report(scores, model)


if __name__ == "__main__":
    sys.exit(main())
