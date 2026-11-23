# 01: Test a LangGraph agent's tool calls in CI

Checks that the agent calls the right tool with the exact arguments the customer gave, runs each case several times,
and fails the build when a run makes a forbidden call or the pass rate drops. Setup is in the
[repo README](../README.md).

| File | What it does |
|---|---|
| `quickstart.py` | One traced run of the agent. Open the Opik link to see each tool span and its arguments. |
| `cases.jsonl` | 23 customer messages with the calls each one needs (`expected_calls`) and the calls it rules out (`forbidden_calls`). |
| `checks.py` | Three Opik metrics that read the tool spans: `ToolArgsMatch`, `NoForbiddenCall`, `CallOrder`. |
| `run_cases.py` | Runs every case N times through `opik.evaluate`, logs an experiment tagged with the commit, prints the pass table. |
| `reply_suite.py` | An Opik test suite with two plain-English assertions on the reply, checked by an LLM judge. |
| `test_wiring.py` | Fast tests with a scripted fake model. No API key, no Opik server. |
| `test_tool_calls.py` | The live test for CI (`-m live`). |

## Run it

```bash
uv run python 01-langgraph-tool-calls/quickstart.py      # one trace, about a cent
uv run pytest 01-langgraph-tool-calls                     # fake model, seconds, free, no key or server needed
uv run python 01-langgraph-tool-calls/run_cases.py        # 23 cases x 3 runs on the live model, about $0.60
uv run python 01-langgraph-tool-calls/reply_suite.py      # the reply assertions, 23 cases x 3 runs plus the judge
```

The fake-model tests pass with no API key and no Opik server. The SDK still tries to send their spans, so "401 API
key should be provided" and "flush completed with data loss" lines in the output are expected.

`run_cases.py` exits 1 when any run makes a forbidden call (including a second refund of the same order) or refunds
an order before looking it up, or when fewer than 90% of runs pass every check (`--min-pass-rate`). The table also
shows how many cases passed every run, the stricter number. Lower `--workers` if you hit rate limits. On
claude-sonnet-5-5 one pass over the 23 cases cost $0.18 to $0.22 in our runs, so the default 3 trials cost about
$0.60.

## In CI

`.github/workflows/tool-calls.yml` has three jobs:

- **Fake model, every PR:** `pytest 01-langgraph-tool-calls`. Catches broken wiring, tool schemas and policy code.
- **Did the agent change?** A path filter over the agent, this folder's code and cases, and the lock files.
- **Live model:** runs on PRs that change the agent, on PRs with the `run-live` label, and by hand. Three runs per
  case, then the pass table goes to the job summary. It needs two things as repository secrets: `ANTHROPIC_API_KEY`,
  and an Opik to log to, either `OPIK_URL_OVERRIDE` for a self-hosted Opik or `OPIK_API_KEY` and `OPIK_WORKSPACE`
  for Comet. A run you asked for (by hand or with the label) fails if either is missing; an automatic PR run skips
  with a note in the summary. PRs from forks don't get secrets, so the live job runs on branches in your repo only.

For a nightly run in your own repo, add a schedule to the workflow's `on:` block:

```yaml
  schedule:
    - cron: "0 7 * * *"
```

## Adding a case

When a production trace goes wrong, add the customer's message to `cases.jsonl` with the calls it should and shouldn't
make. Order IDs are compared after normalizing (`"#a1001 "` matches `A1001`); other arguments must match exactly.
Arguments you leave out of a spec aren't checked.
