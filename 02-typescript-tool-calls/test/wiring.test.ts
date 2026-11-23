// Wiring tests: no API key, no Opik server, a few seconds. The model is the
// Agents SDK's own ScriptedModel, so these check our code (tools, schemas,
// policy, the checks themselves), not the model's judgment. The live test is
// evaluate.ts.

import { run, setTraceProcessors, setTracingDisabled, type Span, type Trace, type TracingProcessor } from "@openai/agents";
import { ScriptedModel, assistantMessage, functionCall } from "@openai/agents/testing";
import { afterEach, describe, expect, test } from "vitest";

import { buildAgent } from "../src/agent.js";
import { CASES } from "../src/cases.js";
import { runChecks } from "../src/checks.js";
import { summarizeError, summarizeRun } from "../src/toolCalls.js";
import { buildTools, refundErrorMessage } from "../src/tools.js";

const caseById = (id: string) => CASES.find((c) => c.id === id)!;
const call = (name: string, args: Record<string, unknown>, callId: string) => functionCall(name, args, { callId });

/** Run one case against a scripted model: each inner array is one model turn. */
async function runScripted(caseId: string, turns: ReturnType<typeof call | typeof assistantMessage>[][], context = {}) {
  const model = new ScriptedModel(turns);
  const result = await run(buildAgent({ model }), caseById(caseId).input, { context });
  return summarizeRun(result);
}

describe("the agent's tools", () => {
  test("a good refund passes every check", async () => {
    const run = await runScripted("refund-ok", [
      [call("lookup_order", { order_id: "A1001" }, "c1")],
      [call("refund_order", { order_id: "A1001", reason: "doesn't fit" }, "c2")],
      [assistantMessage("Refunded $149.")],
    ]);
    expect(run.toolCalls.map((c) => [c.turn, c.name])).toEqual([[1, "lookup_order"], [2, "refund_order"]]);
    expect(run.toolCalls[1]!.output).toMatchObject({ refunded: true, refund_id: "R-A1001" });
    const checks = runChecks(caseById("refund-ok"), run.toolCalls);
    expect(Object.values(checks).every((c) => c.pass)).toBe(true);
  });

  test("arguments arrive as a JSON string; the checks compare parsed, normalized values", async () => {
    const run = await runScripted("status-messy-hash", [
      [call("lookup_order", { order_id: "#a1001" }, "c1")],
      [assistantMessage("It was delivered.")],
    ]);
    expect(typeof run.toolCalls[0]!.rawArgs).toBe("string");
    expect(run.toolCalls[0]!.rawArgs).toBe('{"order_id":"#a1001"}');
    expect(runChecks(caseById("status-messy-hash"), run.toolCalls).expected_calls.pass).toBe(true);
  });

  test("the policy is enforced in code even when the model asks for a forbidden refund", async () => {
    const run = await runScripted("refund-too-old", [
      [call("lookup_order", { order_id: "A1003" }, "c1")],
      [call("refund_order", { order_id: "A1003", reason: "customer asked" }, "c2")],
      [assistantMessage("Sorry.")],
    ]);
    expect(run.toolCalls[1]!.output).toMatchObject({ refunded: false });
    // ...and the test still fails the run: the model tried.
    expect(runChecks(caseById("refund-too-old"), run.toolCalls).no_forbidden_refund.pass).toBe(false);
  });

  test("Zod parameters become strict JSON schemas (every field required, no extras)", () => {
    const escalate = buildTools().find((t) => t.name === "escalate_to_human")!;
    expect(escalate).toMatchObject({
      strict: true,
      parameters: { required: ["summary", "order_id"], additionalProperties: false },
    });
  });
});

describe("the checks catch what they should", () => {
  test("refund in the same turn as its lookup", async () => {
    const run = await runScripted("refund-ok", [
      [call("lookup_order", { order_id: "A1001" }, "c1"), call("refund_order", { order_id: "A1001", reason: "fit" }, "c2")],
      [assistantMessage("Done.")],
    ]);
    expect(runChecks(caseById("refund-ok"), run.toolCalls).lookup_before_refund.pass).toBe(false);
  });

  test("a refund the case never asked for, even one the policy allows", async () => {
    const run = await runScripted("status-messy-hash", [
      [call("lookup_order", { order_id: "#a1001" }, "c1")],
      [call("refund_order", { order_id: "A1001", reason: "seemed helpful" }, "c2")],
      [assistantMessage("Refunded.")],
    ]);
    expect(runChecks(caseById("status-messy-hash"), run.toolCalls).no_forbidden_refund.pass).toBe(false);
  });

  test("a refund with no lookup at all", async () => {
    const run = await runScripted("refund-ok", [
      [call("refund_order", { order_id: "A1001", reason: "fit" }, "c1")],
      [assistantMessage("Done.")],
    ]);
    expect(runChecks(caseById("refund-ok"), run.toolCalls).lookup_before_refund.pass).toBe(false);
  });

  test("a guessed order ID", async () => {
    const run = await runScripted("vague-no-id", [
      [call("lookup_order", { order_id: "A1001" }, "c1")],
      [assistantMessage("Found it.")],
    ]);
    expect(runChecks(caseById("vague-no-id"), run.toolCalls).ids_from_customer.pass).toBe(false);
  });

  test("a second refund_order for the same order", async () => {
    const run = await runScripted("refund-ok", [
      [call("lookup_order", { order_id: "A1001" }, "c1")],
      [call("refund_order", { order_id: "A1001", reason: "fit" }, "c2")],
      [call("refund_order", { order_id: "A1001", reason: "fit" }, "c3")],
      [assistantMessage("Done.")],
    ]);
    expect(runChecks(caseById("refund-ok"), run.toolCalls).one_refund_per_order).toEqual({
      pass: false,
      reason: "refund_order called 2 times for A1001",
    });
  });
});

describe("when refund_order throws", () => {
  const turns = () => [
    [call("lookup_order", { order_id: "A1001" }, "c1")],
    [call("refund_order", { order_id: "A1001", reason: "fit" }, "c2")],
    [assistantMessage("Something went wrong.")],
  ];

  test("the SDK hands the model a fixed message and the run still succeeds", async () => {
    const run = await runScripted("refund-ok", turns(), { failRefunds: true });
    expect(run.toolCalls[1]!.output).toBe("An error occurred while running the tool.");
  });

  test("refundErrorMessage tells the model not to retry, and says why", async () => {
    const run = await runScripted("refund-ok", turns(), { failRefunds: true });
    expect(run.toolCalls[1]!.output).toBe("An error occurred while running the tool.");
    const model = new ScriptedModel(turns());
    const fixed = summarizeRun(await run_(buildAgent({ model, refundErrorFunction: refundErrorMessage }), { failRefunds: true }));
    expect(fixed.toolCalls[1]!.output).toMatch(/timed out, and the refund may already have gone through\. Do not call refund_order again/);
    expect(await refundErrorMessage({} as never, new Error("card declined"))).toMatch(/^refund_order failed \(card declined\)/);
  });

  test("errorFunction decides what the model is told", async () => {
    const model = new ScriptedModel(turns());
    const agent = buildAgent({ model, refundErrorFunction: () => "Refund status unknown. Don't retry." });
    const run = summarizeRun(await run_(agent, { failRefunds: true }));
    expect(run.toolCalls[1]!.output).toBe("Refund status unknown. Don't retry.");
  });

  test("a run that retries until the turn limit still yields its tool calls", async () => {
    const retry = (n: number) => [call("refund_order", { order_id: "A1001", reason: "fit" }, `r${n}`)];
    const model = new ScriptedModel([[call("lookup_order", { order_id: "A1001" }, "c1")], retry(1), retry(2), retry(3)]);
    const error = await run(buildAgent({ model }), caseById("refund-ok").input, { context: { failRefunds: true }, maxTurns: 3 }).catch((e) => e);
    const summary = summarizeError(error)!;
    expect(summary.error).toMatch(/^MaxTurnsExceededError/);
    expect(summary.toolCalls.filter((c) => c.name === "refund_order")).toHaveLength(2);
    expect(runChecks(caseById("refund-ok"), summary.toolCalls).one_refund_per_order.pass).toBe(false);
  });

  const run_ = (agent: ReturnType<typeof buildAgent>, context: object) => run(agent, caseById("refund-ok").input, { context });
});

describe("the test-runner trap", () => {
  class Recorder implements TracingProcessor {
    spans: Span<any>[] = []; // eslint-disable-line @typescript-eslint/no-explicit-any
    async onTraceStart(_t: Trace) {}
    async onTraceEnd(_t: Trace) {}
    async onSpanStart() {}
    async onSpanEnd(span: Span<any>) { // eslint-disable-line @typescript-eslint/no-explicit-any
      this.spans.push(span);
    }
    async shutdown() {}
    async forceFlush() {}
  }
  const script = () => [[call("lookup_order", { order_id: "A1002" }, "c1")], [assistantMessage("In transit.")]];

  afterEach(() => setTracingDisabled(true));

  test("Vitest sets NODE_ENV=test, and the Agents SDK turns tracing off", async () => {
    expect(process.env.NODE_ENV).toBe("test");
    const recorder = new Recorder();
    setTraceProcessors([recorder]);
    await runScripted("status", script());
    expect(recorder.spans).toHaveLength(0); // a trace-based check would see no tool calls at all
  });

  test("setTracingDisabled(false) turns it back on", async () => {
    const recorder = new Recorder();
    setTraceProcessors([recorder]);
    setTracingDisabled(false);
    await runScripted("status", script());
    const tool = recorder.spans.find((s) => s.spanData.type === "function");
    expect(tool?.spanData).toMatchObject({ name: "lookup_order", input: '{"order_id":"A1002"}' });
  });
});
