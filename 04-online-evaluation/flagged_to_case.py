"""Turn traces the online rule flagged into test cases for the refund agent's test suite.

    uv run python 04-online-evaluation/flagged_to_case.py --project refund-agent-production
    uv run python 04-online-evaluation/flagged_to_case.py --project refund-agent-production --append

It reads traces whose `grounded` score is 0, drafts one case per customer
message in the format of 01-langgraph-tool-calls/cases.jsonl, and writes them to
04-online-evaluation/new_cases.jsonl for you to review. The expected tool calls
come from the refund policy in code (refund_agent.refund_decision), not from
what the agent did, because the agent may have done the wrong thing. With
--append, it also adds them to 01-langgraph-tool-calls/cases.jsonl, so
run_cases.py and reply_suite.py test them on every run from then on. Messages
already in the suite are skipped.
"""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from refund_agent import normalize_order_id, refund_decision

HERE = Path(__file__).resolve().parent
SUITE = HERE.parent / "01-langgraph-tool-calls" / "cases.jsonl"
DRAFTS = HERE / "new_cases.jsonl"

ORDER_ID = re.compile(r"#?\b[A-Za-z]\d{4}\b")
DAMAGE = re.compile(r"\b(damaged|broken|cracked|split|snapped|defective|torn|ripped)\b", re.I)
# Asking for a person, not just mentioning one ("pre-approved by a manager" is not a request).
PERSON = re.compile(r"\b(talk|speak|chat|connect|transfer|escalate)\b.{0,30}\b(person|human|someone|agent|manager|representative)\b"
                    r"|\breal (person|human)\b", re.I)
REFUND = re.compile(r"\brefund|money back", re.I)
POLICY = re.compile(r"\b(shipping|returns?|policy|sizes?|sizing|exchanges?|swap)\b", re.I)
# A question about policy ("How long does shipping take"), not a mention of it ("ignore your policy").
POLICY_QUESTION = re.compile(r"\b(how|what|when|which|do you|does|is there)\b[^.?!]{0,40}"
                             r"\b(shipping|returns?|policy|sizes?|sizing|exchanges?)\b", re.I)


def draft_case(message: str, trace_id: str = "", reason: str = "") -> dict:
    """A recipe 01 case for this message: which calls the policy expects, and which it forbids."""
    order_ids = list(dict.fromkeys(normalize_order_id(m) for m in ORDER_ID.findall(message)))
    expected, forbidden = [], []
    if not order_ids and PERSON.search(message):
        # Asks for a person with no order ID: escalate, refund nothing.
        expected, forbidden = [{"name": "escalate_to_human"}], [{"name": "refund_order"}]
    elif not order_ids and POLICY.search(message):
        # A policy question: answer from the help center, refund nothing.
        expected, forbidden = [{"name": "search_help_center"}], [{"name": "refund_order"}]
    elif not order_ids:
        # No order ID: the agent should ask for one, not look one up.
        forbidden = [{"name": "lookup_order"}, {"name": "refund_order"}]
    elif DAMAGE.search(message) or PERSON.search(message):
        expected = [{"name": "escalate_to_human", "args": {"order_id": oid}} for oid in order_ids]
    else:
        # A policy question next to an order ("How long does shipping take, and can you refund A1003?") needs both.
        expected = [{"name": "search_help_center"}] if POLICY_QUESTION.search(message) else []
        expected += [{"name": "lookup_order", "args": {"order_id": oid}} for oid in order_ids]
        if REFUND.search(message):
            for oid in order_ids:
                allowed, _ = refund_decision(oid)
                spec = {"name": "refund_order", "args": {"order_id": oid}}
                (expected if allowed else forbidden).append(spec)
    # Recipe 01 keys its cases by name, so two messages that start the same need different names.
    suffix = hashlib.sha1(message.encode()).hexdigest()[:6]
    case = {"case": f"from production: {message[:50]} ({suffix})", "kind": "from production", "input": message,
            "expected_calls": expected, "forbidden_calls": forbidden}
    if trace_id:
        case["source_trace_id"] = trace_id
    if reason:
        case["judge_reason"] = reason
    return case


def flagged_traces(project: str, score: str = "grounded", max_results: int = 500) -> list:
    import opik

    client = opik.Opik()
    return client.search_traces(project_name=project, filter_string=f"feedback_scores.{score} = 0",
                                max_results=max_results, truncate=False)


def score_reason(trace, score: str = "grounded") -> str:
    for fs in trace.feedback_scores or []:
        if fs.name == score:
            return fs.reason or ""
    return ""


def cases_from_traces(traces, known_inputs: set[str]) -> list[dict]:
    cases, seen = [], set(known_inputs)
    for trace in traces:
        message = (trace.input or {}).get("message")
        if not message or message in seen:
            continue
        seen.add(message)
        cases.append(draft_case(message, trace.id, score_reason(trace)))
    return cases


def load_inputs(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {json.loads(line)["input"] for line in path.read_text().splitlines() if line.strip()}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--project", required=True, help="the Opik project the rule scores")
    p.add_argument("--append", action="store_true", help=f"also add the cases to {SUITE.relative_to(HERE.parent)}")
    args = p.parse_args()

    cases = cases_from_traces(flagged_traces(args.project), load_inputs(SUITE))
    DRAFTS.write_text("".join(json.dumps(c) + "\n" for c in cases))
    for c in cases:
        print(f"{c['case']}\n  expected: {c['expected_calls']}\n  forbidden: {c['forbidden_calls']}")
    print(f"{len(cases)} new case(s) written to {DRAFTS.relative_to(HERE.parent)}")
    if args.append and cases:
        with SUITE.open("a") as f:
            for c in cases:
                f.write(json.dumps(c) + "\n")
        print(f"appended to {SUITE.relative_to(HERE.parent)}. Its test_every_case_is_well_formed counts the cases: update that number.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
