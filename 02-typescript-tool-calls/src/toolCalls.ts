// Read every tool call out of an Agents SDK run.
//
// The run result already has them: result.newItems holds each call and its
// output, and result.rawResponses says which model turn asked for it. This
// works with tracing on or off, which matters in Vitest and Jest: the SDK turns
// tracing off when NODE_ENV is "test".

import { AgentsError, RunResult } from "@openai/agents";

export type ToolCall = {
  /** Which model turn asked for this call (1 = the first), numbered like the "turn N" spans in the trace. Calls from one turn run in parallel. */
  turn: number;
  callId: string;
  name: string;
  /** The arguments exactly as the model sent them: a JSON string, not an object. */
  rawArgs: string;
  /** The same arguments, parsed. */
  args: Record<string, unknown>;
  /** What the tool returned, or the error message the SDK gave the model. */
  output: unknown;
};

export type RunSummary = {
  reply: string;
  toolCalls: ToolCall[];
  inputTokens: number;
  outputTokens: number;
  /** Set when the run stopped with an error, such as MaxTurnsExceededError. */
  error?: string;
};

function parseArgs(raw: string): Record<string, unknown> {
  try {
    const parsed: unknown = JSON.parse(raw || "{}");
    return parsed && typeof parsed === "object" ? (parsed as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function summarizeRun(result: RunResult<any, any>): RunSummary {
  const turnByCallId = new Map<string, number>();
  let inputTokens = 0;
  let outputTokens = 0;
  result.rawResponses.forEach((response, turn) => {
    inputTokens += response.usage?.inputTokens ?? 0;
    outputTokens += response.usage?.outputTokens ?? 0;
    for (const item of response.output) {
      if (item.type === "function_call") turnByCallId.set(item.callId, turn + 1);
    }
  });

  const outputs = new Map<string, unknown>();
  for (const item of result.newItems) {
    if (item.type === "tool_call_output_item" && item.rawItem.type === "function_call_result") {
      outputs.set(item.rawItem.callId, item.output);
    }
  }

  const toolCalls: ToolCall[] = [];
  for (const item of result.newItems) {
    if (item.type !== "tool_call_item" || item.rawItem.type !== "function_call") continue;
    const raw = item.rawItem;
    toolCalls.push({
      turn: turnByCallId.get(raw.callId) ?? -1,
      callId: raw.callId,
      name: raw.name,
      rawArgs: raw.arguments,
      args: parseArgs(raw.arguments),
      output: outputs.get(raw.callId),
    });
  }

  const done = result.state._currentStep?.type === "next_step_final_output";
  const final = done ? result.finalOutput : "";
  const reply = typeof final === "string" ? final : JSON.stringify(final ?? "");
  return { reply, toolCalls, inputTokens, outputTokens };
}

/**
 * The same, for a run that threw. The SDK attaches the run's state to its
 * errors, so the tool calls made before, say, MaxTurnsExceededError are kept.
 */
export function summarizeError(error: unknown): RunSummary | undefined {
  if (!(error instanceof AgentsError) || !error.state) return undefined;
  return { ...summarizeRun(new RunResult(error.state)), error: `${error.name}: ${error.message}` };
}
