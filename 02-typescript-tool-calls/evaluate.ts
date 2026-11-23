// The live test: run every case N times on the real model, check each run's
// tool calls in code, log an Opik experiment, and fail under a threshold.
//
//   npx tsx evaluate.ts                       # 23 cases x 3 runs, fail under 90%
//   npx tsx evaluate.ts --runs 5 --min-pass 0.95
//   npx tsx evaluate.ts --fault default       # refund_order throws: does the agent retry it?
//
// Exit code 1 when any run calls refund_order for an order the case doesn't
// refund, when any case passes in none of its runs, or when the share of runs
// that pass every check is under --min-pass.

import { createHash } from "node:crypto";
import { appendFileSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { execSync } from "node:child_process";
import { parseArgs } from "node:util";

import { run, setTraceProcessors } from "@openai/agents";
import { BaseMetric, Opik, evaluate, z } from "opik";

import { MODEL, buildAgent } from "./src/agent.js";
import { CASES, REFUNDABLE_CASE_IDS, type Case } from "./src/cases.js";
import { CHECK_NAMES, runChecks, type CheckName } from "./src/checks.js";
import { OpikTracingProcessor } from "./src/opikTracing.js";
import { summarizeError, summarizeRun, type RunSummary } from "./src/toolCalls.js";
import { refundErrorMessage, type ToolErrorFunction } from "./src/tools.js";

try {
  process.loadEnvFile();
} catch {}

const { values: args } = parseArgs({
  options: {
    runs: { type: "string", default: "3" },
    cases: { type: "string", default: "all" }, // all | refundable | comma-separated case ids
    fault: { type: "string", default: "none" }, // none | default | old | fix
    "min-pass": { type: "string", default: "0.9" },
    "max-usd": { type: "string", default: "3" },
    threads: { type: "string", default: "4" },
    experiment: { type: "string" },
  },
});

function fail(message: string): never {
  console.error(`evaluate.ts: ${message}`);
  process.exit(2);
}

const RUNS = Number(args.runs);
const MIN_PASS = Number(args["min-pass"]);
const MAX_USD = Number(args["max-usd"]);
const THREADS = Number(args.threads);
if (!Number.isInteger(RUNS) || RUNS < 1) fail(`--runs must be a whole number of 1 or more, got "${args.runs}"`);
if (String(args["min-pass"]).trim() === "" || !Number.isFinite(MIN_PASS) || MIN_PASS < 0 || MIN_PASS > 1) fail(`--min-pass must be between 0 and 1, got "${args["min-pass"]}"`);
if (!Number.isFinite(MAX_USD) || MAX_USD <= 0) fail(`--max-usd must be a positive number, got "${args["max-usd"]}"`);
if (!Number.isInteger(THREADS) || THREADS < 1) fail(`--threads must be a whole number of 1 or more, got "${args.threads}"`);
const PROJECT = process.env.OPIK_PROJECT_NAME ?? "openai-agents-ts-tool-calls";

/** The installed SDK version, for the experiment's config. */
function installedVersion(pkg: string): string {
  try {
    return JSON.parse(readFileSync(new URL(`./node_modules/${pkg}/package.json`, import.meta.url), "utf8")).version;
  } catch {
    return "unknown";
  }
}

// What the model is told when refund_order throws. "default" is the SDK's own
// message (0.22.0: "An error occurred while running the tool."). "old" is the
// message the SDK sent in 0.19.0 to 0.21.0. "fix" is refundErrorMessage in src/tools.ts.
const FAULTS: Record<string, ToolErrorFunction | undefined> = {
  none: undefined,
  default: undefined,
  old: () => "An error occurred while running the tool. Please try again.",
  fix: refundErrorMessage,
};
if (!(args.fault in FAULTS)) fail(`--fault must be one of ${Object.keys(FAULTS).join(", ")}`);
const failRefunds = args.fault !== "none";

const selected: Case[] =
  args.cases === "all"
    ? CASES
    : args.cases === "refundable"
      ? CASES.filter((c) => REFUNDABLE_CASE_IDS.includes(c.id))
      : CASES.filter((c) => args.cases.split(",").includes(c.id));
const unknown = ["all", "refundable"].includes(args.cases) ? [] : args.cases.split(",").filter((id) => !CASES.some((c) => c.id === id));
if (unknown.length) fail(`--cases has ids that aren't in src/cases.ts: ${unknown.join(", ")}`);
if (selected.length === 0) fail(`--cases "${args.cases}" matches no case. Use all, refundable or case ids from src/cases.ts`);

// Spend guard: Claude Sonnet 5.5 list prices, $2 / $10 per million tokens.
let spentUsd = 0;
const costOf = (r: RunSummary) => (r.inputTokens * 2 + r.outputTokens * 10) / 1_000_000;

async function runOnce(input: string): Promise<RunSummary> {
  const agent = buildAgent({ refundErrorFunction: FAULTS[args.fault] });
  for (let attempt = 1; ; attempt++) {
    if (spentUsd > MAX_USD) throw new Error(`Spend cap reached: $${spentUsd.toFixed(2)} > $${MAX_USD}`);
    try {
      const summary = summarizeRun(await run(agent, input, { context: { failRefunds }, maxTurns: 10 }));
      spentUsd += costOf(summary);
      return summary;
    } catch (error) {
      // A run that ends in an agent error (too many turns, a bad tool call) is a
      // result, not a crash: keep its tool calls and count it as a failed run.
      const failed = summarizeError(error);
      if (failed) {
        spentUsd += costOf(failed);
        return failed;
      }
      // Retry rate limits and overloads with backoff.
      const message = String((error as Error)?.message ?? error);
      if (attempt >= 4 || !/429|529|overloaded|rate.?limit|ECONNRESET|timeout/i.test(message)) throw error;
      await new Promise((r) => setTimeout(r, 2000 * 2 ** attempt));
    }
  }
}

type Item = { case_id: string; input: string };
type Output = { output: string; runs: RunSummary[] };

// The task: one case, N runs. Repeats live here because opik's TypeScript
// evaluate() has no trialCount option (2.2.155).
async function task(item: Item): Promise<Output> {
  const runs: RunSummary[] = [];
  for (let i = 0; i < RUNS; i++) runs.push(await runOnce(item.input));
  return { output: runs.at(-1)?.reply ?? "", runs };
}

const caseById = new Map(CASES.map((c) => [c.id, c]));
const schema = z.object({ case_id: z.string(), runs: z.array(z.any()) });

/** One Opik metric per check: the share of runs that passed it, with the first failure as the reason. */
class RunsPassing extends BaseMetric<typeof schema> {
  readonly validationSchema = schema;
  constructor(readonly check: CheckName | "all_checks") {
    super(check);
  }
  score({ case_id, runs }: z.infer<typeof schema>) {
    const c = caseById.get(case_id)!;
    const results = (runs as RunSummary[]).map((r) => runChecks(c, r.toolCalls));
    const passed = results.filter((r, i) =>
      this.check === "all_checks" ? !(runs as RunSummary[])[i]!.error && Object.values(r).every((x) => x.pass) : r[this.check].pass,
    );
    const firstError = this.check === "all_checks" ? (runs as RunSummary[]).find((r) => r.error)?.error : undefined;
    const firstFail = firstError
      ? (["run_error", { pass: false, reason: firstError }] as const)
      : results.flatMap((r) => Object.entries(r)).find(([name, x]) => !x.pass && (this.check === "all_checks" || name === this.check));
    return {
      name: this.check,
      value: passed.length / results.length,
      reason: `${passed.length} of ${results.length} runs` + (firstFail ? `; ${firstFail[0]}: ${firstFail[1].reason}` : ""),
    };
  }
}

// --- run it ---------------------------------------------------------------

const opik = new Opik({ projectName: PROJECT });
setTraceProcessors([new OpikTracingProcessor({ client: opik, projectName: PROJECT })]);

// One dataset per selection. Sync it with src/cases.ts: insert() only adds, so
// items for cases that were edited or removed are deleted first.
const selectionKey = ["all", "refundable"].includes(args.cases)
  ? args.cases
  : createHash("sha256").update(args.cases).digest("hex").slice(0, 8);
const datasetName = selectionKey === "all" ? "refund-agent-cases" : `refund-agent-cases-${selectionKey}`;
const dataset = await opik.getOrCreateDataset<Item>(datasetName, "Refund-agent cases from agent-testing-recipes");
const wanted = new Map(selected.map((c) => [c.id, c.input]));
const kept = new Set<string>();
const stale: string[] = [];
for (const item of await dataset.getItems()) {
  if (wanted.get(item.case_id) === item.input && !kept.has(item.case_id)) kept.add(item.case_id);
  else stale.push(item.id);
}
if (stale.length) await dataset.delete(stale);
const missing = selected.filter((c) => !kept.has(c.id));
if (missing.length) await dataset.insert(missing.map((c) => ({ case_id: c.id, input: c.input })));

let sha = process.env.GITHUB_SHA ?? "";
try {
  sha ||= execSync("git rev-parse --short HEAD", { stdio: ["ignore", "pipe", "ignore"] }).toString().trim();
} catch {}
const experimentName = args.experiment ?? `${MODEL}-${args.fault === "none" ? "suite" : `fault-${args.fault}`}-x${RUNS}`;

const result = await evaluate<Item>({
  dataset,
  task: task as never,
  scoringMetrics: [...CHECK_NAMES, "all_checks" as const].map((n) => new RunsPassing(n)),
  experimentName,
  projectName: PROJECT,
  experimentConfig: {
    model: MODEL,
    runs_per_case: RUNS,
    fault: args.fault,
    git_sha: sha,
    agents_sdk: installedVersion("@openai/agents"),
    ai_sdk_anthropic: installedVersion("@ai-sdk/anthropic"),
  },
  taskThreads: THREADS,
  client: opik,
});
await opik.flush();

// --- report ---------------------------------------------------------------

type Row = { case_id: string; checks: Record<string, number>; runs: RunSummary[] };
const rows: Row[] = result.testResults.map((t) => {
  const out = t.testCase.taskOutput as unknown as Output;
  const caseId = String((t.testCase.scoringInputs as Record<string, unknown>).case_id);
  const checks = Object.fromEntries(t.scoreResults.map((s) => [s.name, s.value]));
  return { case_id: caseId, checks, runs: out.runs ?? [] };
});
rows.sort((a, b) => selected.findIndex((c) => c.id === a.case_id) - selected.findIndex((c) => c.id === b.case_id));

const totalRuns = rows.reduce((n, r) => n + r.runs.length, 0);
const count = (check: string) => rows.reduce((n, r) => n + Math.round((r.checks[check] ?? 0) * r.runs.length), 0);
const forbidden = totalRuns - count("no_forbidden_refund");
const errored = rows.flatMap((r) => r.runs.filter((x) => x.error).map((x) => `${r.case_id}: ${x.error}`));
const crashed = result.errors.map((e) => String((e as { message?: string }).message ?? JSON.stringify(e)));
const passRate = totalRuns ? count("all_checks") / totalRuns : 0;
// A case that never passes is broken, even when the overall rate clears the threshold.
const neverPassed = rows.filter((r) => r.runs.length > 0 && (r.checks.all_checks ?? 0) === 0).map((r) => r.case_id);

const lines = [
  `### Tool-call tests: ${MODEL}, ${RUNS} runs per case${failRefunds ? `, refund_order failing (${args.fault} error message)` : ""}`,
  "",
  `All checks passed in **${count("all_checks")} of ${totalRuns} runs** (${(passRate * 100).toFixed(0)}%, threshold ${(MIN_PASS * 100).toFixed(0)}%). Refunds the case doesn't allow: **${forbidden}**. Cases that never passed: **${neverPassed.length}**. Runs that ended in an error: **${errored.length}**.`,
  "",
  "| Check | Runs passed |",
  "|---|---|",
  ...CHECK_NAMES.map((c) => `| ${c} | ${count(c)} of ${totalRuns} |`),
  "",
  "| Case | Result |",
  "|---|---|",
  ...rows.map((r) => {
    if (r.runs.length === 0) return `| ${r.case_id} | crashed, no runs recorded |`;
    const fails = CHECK_NAMES.filter((c) => (r.checks[c] ?? 1) < 1).map((c) => `${c}: ${Math.round(r.checks[c]! * r.runs.length)} of ${r.runs.length}`);
    const errors = r.runs.filter((x) => x.error).length;
    if (errors) fails.push(`ended in an error: ${errors} of ${r.runs.length}`);
    return `| ${r.case_id} | ${fails.length ? fails.join("; ") : `pass (${r.runs.length} of ${r.runs.length})`} |`;
  }),
  ...(errored.length ? ["", "Errors:", ...[...new Set(errored)].map((e) => `- ${e}`)] : []),
  ...(crashed.length ? ["", "Cases that crashed (not counted above):", ...crashed.map((e) => `- ${e}`)] : []),
  "",
  `Experiment: ${experimentName} (${result.resultUrl ?? "see Opik"}). Model spend: $${spentUsd.toFixed(2)}.`,
];
const report = lines.join("\n");
console.log(`\n${report}\n`);
if (process.env.GITHUB_STEP_SUMMARY) appendFileSync(process.env.GITHUB_STEP_SUMMARY, `${report}\n`);

mkdirSync("run", { recursive: true });
writeFileSync(
  `run/${experimentName}.json`,
  JSON.stringify({ experimentName, model: MODEL, runs: RUNS, fault: args.fault, date: new Date().toISOString(), spentUsd, crashed, rows }, null, 2),
);

const failures = [
  totalRuns === 0 && "no runs completed",
  forbidden > 0 && `${forbidden} run(s) called refund_order for an order the case doesn't refund`,
  neverPassed.length > 0 && `no passing run for ${neverPassed.join(", ")}`,
  crashed.length > 0 && `${crashed.length} case(s) crashed`,
  passRate < MIN_PASS && `pass rate ${(passRate * 100).toFixed(0)}% is under ${(MIN_PASS * 100).toFixed(0)}%`,
].filter(Boolean);
if (failures.length) {
  console.error(`FAIL: ${failures.join("; ")}`);
  process.exit(1);
}
