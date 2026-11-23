// Just want to see it in Opik? One agent, one customer message, one trace
// with every tool call and its arguments.
//
//   cp .env.example .env     # add ANTHROPIC_API_KEY
//   npx tsx quickstart.ts
//
// Then open http://localhost:5173 > project "openai-agents-ts-quickstart".

import { run, setTraceProcessors } from "@openai/agents";

import { buildAgent } from "./src/agent.js";
import { OpikTracingProcessor } from "./src/opikTracing.js";
import { summarizeRun } from "./src/toolCalls.js";

try {
  process.loadEnvFile(); // .env, if there is one
} catch {}

// Send every Agents SDK trace to Opik (and not to OpenAI's trace viewer).
const opik = new OpikTracingProcessor({ projectName: "openai-agents-ts-quickstart" });
setTraceProcessors([opik]);

const agent = buildAgent(); // Claude Sonnet 5.5 through the AI SDK adapter
const result = await run(agent, "The boots from order A1001 don't fit. I'd like a refund.");

console.log(result.finalOutput);
for (const call of summarizeRun(result).toolCalls) {
  console.log(`  turn ${call.turn}: ${call.name}(${call.rawArgs})`);
}

// Send the last spans before the process exits, or they're lost.
await opik.forceFlush();
