// What does toolChoice: "required" turn into on Claude Sonnet 5.5?
//
//   npx tsx check-tool-choice.ts
//
// Sends one request through the Agents SDK with toolChoice "required" and
// prints the tool_choice that actually went over the wire. Then sends the
// forced form straight to the API, which is what Python users see.

import { createAnthropic } from "@ai-sdk/anthropic";
import { run, setTracingDisabled } from "@openai/agents";
import { aisdk } from "@openai/agents-extensions/ai-sdk";

import { MODEL, buildAgent } from "./src/agent.js";

try {
  process.loadEnvFile();
} catch {}
setTracingDisabled(true); // nothing to trace here, and it keeps the output to the two lines that matter

// 1. Through the Agents SDK and the AI SDK adapter, with the request body captured.
const sentToolChoices: unknown[] = [];
const anthropic = createAnthropic({
  fetch: async (url, init) => {
    sentToolChoices.push(JSON.parse(String(init?.body ?? "{}")).tool_choice ?? "(none)");
    return fetch(url, init);
  },
});
const agent = buildAgent({ model: aisdk(anthropic(MODEL)), modelSettings: { toolChoice: "required" } });
const result = await run(agent, "How long does standard shipping take?", { maxTurns: 4 });
console.log(`Agents SDK, toolChoice "required": run finished with no error.`);
console.log(`  tool_choice sent on the first request: ${JSON.stringify(sentToolChoices[0])}`);
console.log(`  first model turn: ${result.newItems[0]?.type === "tool_call_item" ? "called a tool" : "answered without a tool"}`);

// 2. The forced form, straight to the Messages API.
const response = await fetch("https://api.anthropic.com/v1/messages", {
  method: "POST",
  headers: {
    "x-api-key": process.env.ANTHROPIC_API_KEY ?? "",
    "anthropic-version": "2023-06-01",
    "content-type": "application/json",
  },
  body: JSON.stringify({
    model: MODEL,
    max_tokens: 256,
    tool_choice: { type: "any" },
    tools: [{ name: "search_help_center", description: "Search the help center.", input_schema: { type: "object", properties: { query: { type: "string" } }, required: ["query"] } }],
    messages: [{ role: "user", content: "How long does standard shipping take?" }],
  }),
});
console.log(`Messages API, tool_choice "any": HTTP ${response.status} ${JSON.stringify((await response.json()).error?.message ?? "")}`);
