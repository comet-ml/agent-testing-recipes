// Send OpenAI Agents SDK (TypeScript) traces to Opik.
//
// Opik has an Agents SDK integration for Python but not for TypeScript, so this
// is one: a TracingProcessor that turns each Agents SDK span into an Opik span.
//
//   import { setTraceProcessors } from "@openai/agents";
//   setTraceProcessors([new OpikTracingProcessor({ projectName: "my-agent" })]);
//
// setTraceProcessors replaces the SDK's default exporter (which sends traces to
// OpenAI). Use addTraceProcessor to keep both. Inside opik's evaluate() or a
// track()ed function, the agent's spans nest under the current Opik span.

import type { Span as AgentsSpan, Trace as AgentsTrace, TracingProcessor } from "@openai/agents";
import { Opik, getTrackContext, type Span as OpikSpan, type Trace as OpikTrace } from "opik";

type Parent = OpikTrace | OpikSpan;
type Root = { parent: Parent; trace?: OpikTrace; input?: unknown; output?: unknown };

/** Tool arguments and outputs arrive as JSON strings. Parse them so Opik shows fields, not a string. */
function parseJson(value: unknown): unknown {
  if (typeof value !== "string") return value;
  try {
    return JSON.parse(value);
  } catch {
    return value;
  }
}

const asRecord = (value: unknown): Record<string, unknown> =>
  value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : { value };

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function describe(span: AgentsSpan<any>): { name: string; type: "general" | "tool" | "llm" | "guardrail" } {
  const d = span.spanData;
  switch (d.type) {
    case "function":
      return { name: d.name, type: "tool" };
    case "generation":
      return { name: String(d.model ?? "generation").split(":").pop()!, type: "llm" };
    case "response":
      return { name: "response", type: "llm" };
    case "agent":
      return { name: d.name, type: "general" };
    case "turn":
      return { name: `turn ${d.turn}`, type: "general" };
    case "handoff":
      return { name: `handoff to ${d.to_agent ?? "agent"}`, type: "general" };
    case "guardrail":
      return { name: d.name, type: "guardrail" };
    case "task":
    case "custom":
      return { name: d.name, type: "general" };
    default:
      return { name: d.type, type: "general" };
  }
}

export class OpikTracingProcessor implements TracingProcessor {
  readonly client: Opik;
  readonly #projectName?: string;
  readonly #roots = new Map<string, Root>();
  readonly #spans = new Map<string, OpikSpan>();

  constructor(options: { projectName?: string; client?: Opik } = {}) {
    this.#projectName = options.projectName;
    this.client = options.client ?? new Opik({ projectName: options.projectName });
  }

  async onTraceStart(trace: AgentsTrace): Promise<void> {
    try {
      const metadata = { agents_trace_id: trace.traceId, ...(trace.metadata ?? {}) };
      const current = getTrackContext();
      if (current?.span) {
        // Inside evaluate() or track(): the agent's spans go under the current span.
        this.#roots.set(trace.traceId, { parent: current.span });
      } else {
        const opikTrace = this.client.trace({
          name: trace.name,
          projectName: this.#projectName,
          metadata,
          ...(trace.groupId ? { threadId: trace.groupId } : {}),
        });
        this.#roots.set(trace.traceId, { parent: opikTrace, trace: opikTrace });
      }
    } catch (error) {
      console.warn("[opik] could not start trace:", error);
    }
  }

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  async onSpanStart(span: AgentsSpan<any>): Promise<void> {
    const root = this.#roots.get(span.traceId);
    if (!root) return;
    try {
      const parent = (span.parentId && this.#spans.get(span.parentId)) || root.parent;
      const { name, type } = describe(span);
      const opikSpan = parent.span({
        name,
        type,
        startTime: span.startedAt ? new Date(span.startedAt) : new Date(),
        metadata: { agents_span_type: span.spanData.type },
      });
      this.#spans.set(span.spanId, opikSpan);
    } catch (error) {
      console.warn("[opik] could not start span:", error);
    }
  }

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  async onSpanEnd(span: AgentsSpan<any>): Promise<void> {
    const opikSpan = this.#spans.get(span.spanId);
    const root = this.#roots.get(span.traceId);
    if (!opikSpan || !root) return;
    this.#spans.delete(span.spanId);
    try {
      const d = span.spanData;
      const update: Parameters<OpikSpan["update"]>[0] = {
        endTime: span.endedAt ? new Date(span.endedAt) : new Date(),
      };
      if (d.type === "function") {
        // The SDK hands over the model's arguments as a JSON string.
        update.input = asRecord(parseJson(d.input));
        update.output = asRecord(parseJson(d.output));
      } else if (d.type === "generation") {
        const [providerPart, model] = String(d.model ?? "").includes(":") ? String(d.model).split(":") : ["", d.model];
        update.input = { messages: d.input ?? [] };
        update.output = { output: d.output ?? [] };
        if (model) update.model = update.name = String(model);
        if (providerPart) update.provider = String(providerPart).split(".")[0];
        const input = Number(d.usage?.input_tokens ?? 0);
        const output = Number(d.usage?.output_tokens ?? 0);
        if (input || output) update.usage = { prompt_tokens: input, completion_tokens: output, total_tokens: input + output };
        root.input ??= { messages: d.input ?? [] };
        root.output = { output: d.output ?? [] };
      } else if (d.type === "agent") {
        update.metadata = { agents_span_type: "agent", tools: d.tools ?? [], handoffs: d.handoffs ?? [] };
      } else if (d.type === "handoff" || d.type === "guardrail" || d.type === "custom") {
        update.metadata = { agents_span_type: d.type, ...d };
      }
      if (span.error) {
        update.errorInfo = {
          exceptionType: span.error.message,
          message: JSON.stringify(span.error.data ?? {}),
          traceback: "",
        };
      }
      opikSpan.update(update);
    } catch (error) {
      console.warn("[opik] could not end span:", error);
    }
  }

  async onTraceEnd(trace: AgentsTrace): Promise<void> {
    const root = this.#roots.get(trace.traceId);
    if (!root) return;
    this.#roots.delete(trace.traceId);
    try {
      const io = { ...(root.input ? { input: asRecord(root.input) } : {}), ...(root.output ? { output: asRecord(root.output) } : {}) };
      // A trace this processor opened gets the conversation as its input and output.
      // Nested under evaluate() or track(), the enclosing span keeps its own.
      root.trace?.update({ ...io, endTime: new Date() });
    } catch (error) {
      console.warn("[opik] could not end trace:", error);
    }
  }

  async forceFlush(): Promise<void> {
    await this.client.flush();
  }

  async shutdown(): Promise<void> {
    await this.client.flush();
  }
}
