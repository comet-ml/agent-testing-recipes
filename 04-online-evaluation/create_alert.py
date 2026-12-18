"""Send a webhook when the average `grounded` score on a project drops below a threshold.

    uv run python 04-online-evaluation/create_alert.py --project refund-agent-production \\
        --url https://hooks.example.com/opik --threshold 0.9 --window 3600

    # Try it locally: run the receiver, then point the alert at it
    uv run python 04-online-evaluation/webhook_receiver.py &
    uv run python 04-online-evaluation/create_alert.py --project refund-agent-production \\
        --url http://host.docker.internal:8799/opik --test

This creates an Opik alert on the "trace:feedback_score" event. The Opik server
checks it on a schedule (every 5 minutes by default on a self-hosted server,
after a 5-minute start delay): if the average score over the window is below the
threshold, it posts to the URL. --type slack or pagerduty formats the payload
for those tools instead of a general webhook. --test asks the server to send one
test payload now and prints the response.
"""

import argparse
import sys

import opik
from opik.rest_api.types import AlertTriggerConfigWrite, AlertTriggerWrite, WebhookWrite

SCORE_NAME = "grounded"


def alert_triggers(score: str, threshold: float, window_seconds: int, operator: str = "<") -> list[AlertTriggerWrite]:
    config = {"name": score, "operator": operator, "threshold": str(threshold), "window": str(window_seconds)}
    return [AlertTriggerWrite(event_type="trace:feedback_score",
                              trigger_configs=[AlertTriggerConfigWrite(type="threshold:feedback_score", config_value=config)])]


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--project", required=True)
    p.add_argument("--url", required=True, help="where Opik posts the alert (must be reachable from the Opik server)")
    p.add_argument("--threshold", type=float, default=0.9, help="alert when the average score is below this (default 0.9)")
    p.add_argument("--window", type=int, default=3600, help="seconds of traces to average over (default 3600)")
    p.add_argument("--type", default="general", choices=["general", "slack", "pagerduty"])
    p.add_argument("--test", action="store_true", help="send one test payload now")
    args = p.parse_args()

    rest = opik.Opik().rest_client
    project_id = rest.projects.retrieve_project(name=args.project).id
    name = f"{SCORE_NAME} below {args.threshold} on {args.project}"
    kwargs = dict(name=name, enabled=True, alert_type=args.type, webhook=WebhookWrite(url=args.url),
                  triggers=alert_triggers(SCORE_NAME, args.threshold, args.window), project_id=project_id)
    if args.test:
        result = rest.alerts.test_webhook(**kwargs)
        print(f"test webhook: {result}")
    rest.alerts.create_alert(**kwargs)
    print(f"created alert '{name}': posts to {args.url} when the {args.window}s average of '{SCORE_NAME}' < {args.threshold}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
