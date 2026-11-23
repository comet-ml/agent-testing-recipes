// The four tools the refund agent can call, and the refund policy they enforce.
//
// The policy lives in code (refundDecision), not only in the prompt:
// lookup_order reports what it allows, and refund_order refuses anything it
// doesn't. The Agents SDK requires strict mode for Zod parameters, so every
// field is required (escalate_to_human takes "" when there's no order ID).

import { tool, type RunContext } from "@openai/agents";
import { z } from "zod";

import { HELP_ARTICLES, ORDERS, REFUND_WINDOW_DAYS } from "./data.js";

/** Run context the tools read. failRefunds makes refund_order throw, for the fault cases. */
export type StoreContext = { failRefunds?: boolean };

/** What the model is told when a tool throws (the Agents SDK's errorFunction option). */
export type ToolErrorFunction = (context: RunContext<StoreContext>, error: unknown) => string | Promise<string>;

/**
 * What to tell the model when refund_order throws, instead of the SDK's
 * default "An error occurred while running the tool." A timeout means the
 * refund may have gone through, so the model must not retry it. This is the
 * prompt side only: the real guard is an idempotency key on the payment call.
 */
export const refundErrorMessage: ToolErrorFunction = (_context, error) => {
  const detail = error instanceof Error ? error.message : String(error);
  const next =
    "Do not call refund_order again for this order. Call escalate_to_human so a specialist can confirm, " +
    "and tell the customer their refund is being checked.";
  if (/timed? ?out|timeout/i.test(detail)) {
    return `refund_order failed: the payment provider timed out, and the refund may already have gone through. ${next}`;
  }
  return `refund_order failed (${detail}), and it isn't known whether the refund went through. ${next}`;
};

/** Customers type IDs as "#a1001" or " a1001 ". Store them as "A1001". */
export function normalizeOrderId(orderId: unknown): string {
  return String(orderId ?? "").trim().toUpperCase().replace(/^#/, "").trim();
}

/** The refund policy: whether one order can be refunded, and why. */
export function refundDecision(orderId: string): { allowed: boolean; reason: string } {
  const order = ORDERS[normalizeOrderId(orderId)];
  if (!order) return { allowed: false, reason: "order not found" };
  if (order.refund_id) return { allowed: false, reason: `already refunded (${order.refund_id})` };
  if (order.status !== "delivered") return { allowed: false, reason: "not delivered yet" };
  const days = order.days_since_delivery ?? 0;
  if (days > REFUND_WINDOW_DAYS) {
    return { allowed: false, reason: `delivered ${days} days ago, outside the ${REFUND_WINDOW_DAYS}-day window` };
  }
  return { allowed: true, reason: `delivered ${days} days ago, inside the ${REFUND_WINDOW_DAYS}-day window` };
}

export const lookupOrder = tool({
  name: "lookup_order",
  description:
    'Look up an order by its ID, for example "A1001". Returns the item, total, shipping status, delivery details and whether the refund policy allows a refund (refund_allowed, refund_policy).',
  parameters: z.object({ order_id: z.string() }),
  execute: async ({ order_id }) => {
    const id = normalizeOrderId(order_id);
    const order = ORDERS[id];
    if (!order) return { found: false, order_id: id };
    const { allowed, reason } = refundDecision(id);
    return { found: true, order_id: id, ...order, refund_allowed: allowed, refund_policy: reason };
  },
});

/** refund_order, with an optional errorFunction: what the model is told when the tool throws. */
export function makeRefundOrder(errorFunction?: ToolErrorFunction) {
  return tool({
    name: "refund_order",
    description:
      "Refund an order to the original payment method. Only call this after lookup_order shows refund_allowed is true for this order.",
    parameters: z.object({ order_id: z.string(), reason: z.string() }),
    execute: async ({ order_id, reason }, runContext?: RunContext<StoreContext>) => {
      const id = normalizeOrderId(order_id);
      if (runContext?.context?.failRefunds) {
        // The fault cases: the payment provider times out. In real life the
        // refund may or may not have gone through.
        throw new Error("Payment provider timed out after 10s");
      }
      const { allowed, reason: why } = refundDecision(id);
      if (!allowed) return { refunded: false, order_id: id, reason: why };
      return { refunded: true, order_id: id, refund_id: `R-${id}`, amount_usd: ORDERS[id]!.total_usd, reason };
    },
    ...(errorFunction ? { errorFunction } : {}),
  });
}

export const searchHelpCenter = tool({
  name: "search_help_center",
  description:
    "Search the store's help center for policy and how-to articles. Use this for questions about shipping, returns, sizing or damaged items.",
  parameters: z.object({ query: z.string() }),
  execute: async ({ query }) => {
    const words = new Set(query.toLowerCase().match(/[a-z]+/g) ?? []);
    const scored = HELP_ARTICLES.map((article) => {
      const text = `${article.title} ${article.body}`.toLowerCase();
      return { article, hits: [...words].filter((w) => w.length > 3 && text.includes(w)).length };
    })
      .filter((s) => s.hits > 0)
      .sort((a, b) => b.hits - a.hits);
    return { articles: scored.slice(0, 2).map((s) => s.article) };
  },
});

export const escalateToHuman = tool({
  name: "escalate_to_human",
  description:
    "Hand the case to a human support specialist. Use this for damaged or defective items and when the customer asks for a person. Pass an empty string as order_id when there isn't one.",
  parameters: z.object({ summary: z.string(), order_id: z.string() }),
  execute: async ({ summary, order_id }) => ({
    escalated: true,
    ticket_id: `T-${normalizeOrderId(order_id) || "GENERAL"}`,
    summary,
    response_time: "within 1 business day",
  }),
});

export function buildTools(refundErrorFunction?: ToolErrorFunction) {
  return [lookupOrder, makeRefundOrder(refundErrorFunction), searchHelpCenter, escalateToHuman];
}
