# 02: Test an OpenAI Agents SDK agent's tool calls in TypeScript

The same refund agent and the same 23 customer messages as [recipe 01](../01-langgraph-tool-calls), built with the
OpenAI Agents SDK for TypeScript and run on Claude Sonnet 5.5. Checks that the agent calls the right tool with the
order ID the customer gave, runs each case several times, and fails the build when a run makes a forbidden refund or
the pass rate drops. Traces go to [Opik](https://github.com/comet-ml/opik) through a small trace processor, since
Opik's Agents SDK integration is Python only.

| File | What it does |
|---|---|
| `quickstart.ts` | One traced run of the agent. Open Opik to see each tool span and its arguments. |
| `src/agent.ts`, `src/tools.ts`, `src/data.ts` | The agent: four tools with Zod schemas, the refund policy in code. |
| `src/opikTracing.ts` | `OpikTracingProcessor`: sends Agents SDK traces and spans to Opik. Copy it into your project. |
| `src/toolCalls.ts` | Reads every tool call, its parsed arguments and its model turn out of a run result. |
| `src/cases.ts` | The 23 messages with the calls each one needs and the refunds it rules out. |
| `src/checks.ts` | Five checks in code: expected calls, no forbidden refund, IDs from the customer, lookup before refund, one refund per order. |
| `evaluate.ts` | Runs every case N times through Opik's `evaluate()`, logs an experiment, prints the pass table, exits 1 under the threshold. |
| `test/wiring.test.ts` | Fast tests with the SDK's `ScriptedModel`. No API key, no Opik server. |
| `check-tool-choice.ts` | Shows what `toolChoice: "required"` turns into on Claude Sonnet 5.5. |

## Setup

Node 26 (`.nvmrc`), Docker for Opik, and an Anthropic API key.

```bash
git clone https://github.com/comet-ml/agent-testing-recipes
cd agent-testing-recipes/02-typescript-tool-calls
npm ci
cp .env.example .env        # then add your ANTHROPIC_API_KEY

# Open-source Opik on localhost:5173 (the first start pulls the images)
git clone --branch 2.2.155 https://github.com/comet-ml/opik.git ../../opik
OPIK_VERSION=2.2.155 ../../opik/opik.sh
```

To log to Comet's hosted Opik instead, put `OPIK_API_KEY` and `OPIK_WORKSPACE` in `.env` in place of
`OPIK_URL_OVERRIDE`.

The npm that ships with Node 26.13.1 (11.20) warns that `esbuild` and `fsevents` have install scripts it didn't run.
Everything here works without them, so you can ignore it.

## Run it

```bash
npx tsx quickstart.ts                 # one trace, about a cent
npm test                              # ScriptedModel, seconds, free
npx tsx evaluate.ts                   # 23 cases x 3 runs on the live model, about 60 cents
npx tsx evaluate.ts --cases refundable --fault default --runs 10
                                      # refund_order throws: does the agent call it again? About 65 cents
npx tsx evaluate.ts --cases refundable --fault fix --runs 10
                                      # the same, with refundErrorMessage from src/tools.ts
npx tsx check-tool-choice.ts          # what toolChoice "required" becomes on Claude Sonnet 5.5
```

`evaluate.ts` exits 1 when any run calls `refund_order` for an order the case doesn't refund, when any case passes in
none of its runs, or when fewer than 90% of runs pass every check (`--min-pass`, between 0 and 1). `--fault` makes
`refund_order` throw and picks what the model is told: `default` (the SDK's message), `old` (the SDK's message in 0.19.0
to 0.21.0) or `fix` (`refundErrorMessage`, which says not to retry). It stops itself at `--max-usd` (default $3). Lower
`--threads` if you hit rate limits. Each run's tool calls and reply are saved to `run/<experiment>.json`. With
`--cases refundable --fault default` or `old`, it exits 1 if the agent retries, because `one_refund_per_order` fails. With `fix`, it
exits 0 if every check passes. A refund call that fails still counts for `expected_calls`.

## In CI

`.github/workflows/tool-calls-ts.yml` (at the repo root) has two jobs:

- **ScriptedModel, every PR that touches this folder:** `npm run typecheck` and `npm test`. Catches broken wiring,
  tool schemas, policy code and checks.
- **Live model:** by hand and on PRs with the `run-live` label. Three runs per case, then the pass table goes to the
  job summary. It needs an Anthropic key and an Opik to log to, as repository secrets:
  `ANTHROPIC_API_KEY`, plus `OPIK_URL_OVERRIDE` for a self-hosted Opik (for example `https://opik.example.com/api`;
  `localhost` isn't reachable from a GitHub runner) or `OPIK_API_KEY` and `OPIK_WORKSPACE` for Comet. Without them the
  job fails with a message saying what's missing. PRs from forks don't get secrets.

To run it nightly in your own repo, once the secrets are in, add a schedule to the workflow's `on:` block:

```yaml
  schedule:
    - cron: "30 7 * * *"   # every day at 07:30 UTC
```

## Things that bit us

- The Agents SDK turns tracing off when `NODE_ENV` is `test`, which Vitest and Jest set. The checks here read tool
  calls from the run result (`result.newItems`), so they work either way. If you assert on traces in tests, call
  `setTracingDisabled(false)` first.
- Tool arguments arrive as a JSON string (`'{"order_id":"a1003"}'`). Parse them, and normalize IDs, before comparing.
- When a tool throws, the SDK hands the model "An error occurred while running the tool." and the run still succeeds.
  Set `errorFunction` on tools that move money, and test for a second call.
- On Claude Sonnet 5.5, `modelSettings.toolChoice: "required"` is sent as `auto`: `@ai-sdk/anthropic` downgrades it
  and raises a warning, and the Agents SDK adapter doesn't pass the warning on, so you see nothing.
- Without `OPENAI_API_KEY`, the SDK's default trace exporter prints "No API key provided for OpenAI tracing exporter".
  `setTraceProcessors([...])` replaces it.
- Opik's TypeScript `evaluate()` has no `trialCount` (Python's has `trial_count`), so `evaluate.ts` repeats runs
  inside the task and scores the share of runs that passed.

## Adding a case

When a production trace goes wrong, add the customer's message to `src/cases.ts` with the calls it needs and the
refunds it rules out. Any `refund_order` call the case doesn't list in `expect` fails. Order IDs are compared after
normalizing (`"#a1001 "` matches `A1001`). `evaluate.ts` syncs the Opik dataset with `src/cases.ts` on every run, so
edited and removed cases drop out of it too.

## Tested with

Node 26.13.1, TypeScript 7.0.2, @openai/agents 0.22.0, @openai/agents-extensions 0.22.0, ai 7.0.180,
@ai-sdk/anthropic 4.0.107, opik 2.2.155 (SDK and local server), zod 4.6.7, vitest 5.1.1, tsx 4.23.15,
@types/node 26.6.6, on November 23, 2026.
Versions are pinned in `package.json` and `package-lock.json`.
