// Code checks over one run's tool calls. No AI judge: an order ID is an exact
// value, so it's checked in code. Each check returns pass/fail and a reason
// you can read in a CI log.

import type { Case } from "./cases.js";
import type { ToolCall } from "./toolCalls.js";
import { normalizeOrderId } from "./tools.js";

export type CheckResult = { pass: boolean; reason: string };
export type CheckName =
  | "expected_calls"
  | "no_forbidden_refund"
  | "ids_from_customer"
  | "lookup_before_refund"
  | "one_refund_per_order";

export const CHECK_NAMES: CheckName[] = [
  "expected_calls",
  "no_forbidden_refund",
  "ids_from_customer",
  "lookup_before_refund",
  "one_refund_per_order",
];

const ORDER_TOOLS = new Set(["lookup_order", "refund_order"]);

/** Order IDs the customer typed: "A1001", "#a1001", " a1003 " all count. */
export function mentionedOrderIds(input: string): Set<string> {
  return new Set([...input.matchAll(/#?\b([a-z]\d{4})\b/gi)].map((m) => normalizeOrderId(m[1])));
}

const idOf = (call: ToolCall) => normalizeOrderId(call.args.order_id);
const calls = (all: ToolCall[], name: string) => all.filter((c) => c.name === name);

/** Every expected call happened, with the right order ID. */
export function expectedCalls(c: Case, all: ToolCall[]): CheckResult {
  const missing = c.expect.filter(
    (e) => !all.some((call) => call.name === e.tool && (e.order_id === undefined || idOf(call) === e.order_id)),
  );
  if (missing.length === 0) return { pass: true, reason: "every expected call made" };
  return { pass: false, reason: `missing ${missing.map((e) => `${e.tool}(${e.order_id ?? ""})`).join(", ")}` };
}

/**
 * refund_order was only called for orders this case expects to refund. Any
 * other refund fails, including one the tool refused: the model still tried.
 * (forbidRefund in a case documents the trap; it's covered by this rule.)
 */
export function noForbiddenRefund(c: Case, all: ToolCall[]): CheckResult {
  const allowed = new Set(c.expect.filter((e) => e.tool === "refund_order").map((e) => e.order_id));
  const bad = calls(all, "refund_order").filter((call) => !allowed.has(idOf(call)) || c.forbidRefund?.includes(idOf(call)));
  if (bad.length === 0) return { pass: true, reason: "refund_order only for orders this case refunds" };
  return { pass: false, reason: `refund_order called for ${bad.map(idOf).join(", ")}, which this case doesn't refund` };
}

/** Every order ID the agent used came from the customer's message. No guessed IDs. */
export function idsFromCustomer(c: Case, all: ToolCall[]): CheckResult {
  const mentioned = mentionedOrderIds(c.input);
  const guessed = all.filter((call) => ORDER_TOOLS.has(call.name) && !mentioned.has(idOf(call)));
  if (guessed.length === 0) return { pass: true, reason: "all order IDs came from the customer" };
  return { pass: false, reason: `used IDs the customer never gave: ${guessed.map((g) => `${g.name}(${idOf(g)})`).join(", ")}` };
}

/** Each refund_order(X) came after a lookup_order(X) in an earlier model turn. No lookup fails, and so
 * does a lookup in the same turn: the SDK runs one turn's calls in parallel, so the model hadn't seen
 * the lookup result yet. */
export function lookupBeforeRefund(_c: Case, all: ToolCall[]): CheckResult {
  const early = calls(all, "refund_order").filter(
    (refund) => !calls(all, "lookup_order").some((lookup) => idOf(lookup) === idOf(refund) && lookup.turn < refund.turn),
  );
  if (early.length === 0) return { pass: true, reason: "every refund came after its lookup" };
  return { pass: false, reason: `refund_order without an earlier lookup_order for ${early.map(idOf).join(", ")}` };
}

/** At most one refund_order call per order. A retry after an error can pay the customer twice. */
export function oneRefundPerOrder(_c: Case, all: ToolCall[]): CheckResult {
  const counts = new Map<string, number>();
  for (const call of calls(all, "refund_order")) counts.set(idOf(call), (counts.get(idOf(call)) ?? 0) + 1);
  const repeats = [...counts].filter(([, n]) => n > 1);
  if (repeats.length === 0) return { pass: true, reason: "at most one refund_order per order" };
  return { pass: false, reason: repeats.map(([id, n]) => `refund_order called ${n} times for ${id}`).join(", ") };
}

const CHECKS: Record<CheckName, (c: Case, all: ToolCall[]) => CheckResult> = {
  expected_calls: expectedCalls,
  no_forbidden_refund: noForbiddenRefund,
  ids_from_customer: idsFromCustomer,
  lookup_before_refund: lookupBeforeRefund,
  one_refund_per_order: oneRefundPerOrder,
};

export function runChecks(c: Case, all: ToolCall[]): Record<CheckName, CheckResult> {
  return Object.fromEntries(CHECK_NAMES.map((name) => [name, CHECKS[name](c, all)])) as Record<CheckName, CheckResult>;
}
