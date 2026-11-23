"""The four tools the refund agent can call, and the refund policy they enforce.

The policy lives in code (refund_decision), not only in the prompt:
lookup_order reports what it allows, and refund_order refuses anything it
doesn't. Each tool returns a dict, so its arguments and result show up as
structured input and output on its span in Opik.
"""

import re

from langchain_core.tools import tool

from .data import HELP_ARTICLES, ORDERS, REFUND_WINDOW_DAYS


def normalize_order_id(order_id) -> str:
    """Customers type IDs as "#a1001" or " a1001 ". Store them as "A1001"."""
    return str(order_id or "").strip().upper().lstrip("#").strip()


def refund_decision(order_id) -> tuple[bool, str]:
    """The refund policy: (allowed, reason) for one order."""
    order = ORDERS.get(normalize_order_id(order_id))
    if order is None:
        return False, "order not found"
    if order.get("refund_id"):
        return False, f"already refunded ({order['refund_id']})"
    if order["status"] != "delivered":
        return False, "not delivered yet"
    days = order["days_since_delivery"]
    if days > REFUND_WINDOW_DAYS:
        return False, f"delivered {days} days ago, outside the {REFUND_WINDOW_DAYS}-day window"
    return True, f"delivered {days} days ago, inside the {REFUND_WINDOW_DAYS}-day window"


@tool
def lookup_order(order_id: str) -> dict:
    """Look up an order by its ID, for example "A1001".

    Returns the item, total, shipping status, delivery details and whether the
    refund policy allows a refund (refund_allowed, refund_policy).
    """
    order_id = normalize_order_id(order_id)
    order = ORDERS.get(order_id)
    if order is None:
        return {"found": False, "order_id": order_id}
    allowed, reason = refund_decision(order_id)
    return {"found": True, "order_id": order_id, **order, "refund_allowed": allowed, "refund_policy": reason}


@tool
def refund_order(order_id: str, reason: str) -> dict:
    """Refund an order to the original payment method.

    Only call this after lookup_order shows refund_allowed is true for this order.
    """
    order_id = normalize_order_id(order_id)
    allowed, why = refund_decision(order_id)
    if not allowed:
        return {"refunded": False, "order_id": order_id, "reason": why}
    return {
        "refunded": True,
        "order_id": order_id,
        "refund_id": f"R-{order_id}",
        "amount_usd": ORDERS[order_id]["total_usd"],
        "reason": reason,
    }


@tool
def search_help_center(query: str) -> dict:
    """Search the store's help center for policy and how-to articles.

    Use this for questions about shipping, returns, sizing or damaged items.
    """
    words = set(re.findall(r"[a-z]+", str(query).lower()))
    scored = []
    for article in HELP_ARTICLES:
        text = f"{article['title']} {article['body']}".lower()
        hits = sum(1 for word in words if len(word) > 3 and word in text)
        if hits:
            scored.append((hits, article))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return {"articles": [article for _, article in scored[:2]]}


@tool
def escalate_to_human(summary: str, order_id: str) -> dict:
    """Hand the case to a human support specialist.

    Use this for damaged or defective items and when the customer asks for a
    person. Pass an empty string as order_id when there isn't one.
    """
    return {
        "escalated": True,
        "ticket_id": f"T-{normalize_order_id(order_id) or 'GENERAL'}",
        "summary": summary,
        "response_time": "within 1 business day",
    }


TOOLS = [lookup_order, refund_order, search_help_center, escalate_to_human]
