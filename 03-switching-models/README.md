# 03: Switch models when your agent calls tools

Runs the same agent, the same cases and the same code checks on several models, five runs per case, and logs one Opik
experiment per model so you can compare them side by side. Use it before you move off a model, or to see whether a
cheaper one would do. Setup is in the [repo README](../README.md).

| File | What it does |
|---|---|
| `quickstart.py` | One customer message on Claude Sonnet 5.5 and Claude Haiku 5.5. Prints each model's tool calls and logs both traces. |
| `compare_models.py` | Runs every case N times per model through `opik.evaluate`, one experiment per model, and prints the comparison table. |
| `breakdown.py` | Two more Opik metrics that say what went wrong: a refund the case didn't call for (and whether the policy code let it through), and a required call the model never made. |
| `wrong_order_traps.jsonl` | 8 extra cases built to make an agent refund the wrong order or skip a call. |
| `forced_tool_choice.py` | One request per model with `tool_choice="any"`, to show which models reject a forced tool call. |
| `test_compare.py` | Fast tests with a scripted fake model. No API key, no Opik server. |

The cases and the pass/fail checks are recipe 01's (`01-langgraph-tool-calls/cases.jsonl` and `checks.py`), imported,
not copied.

## Run it

```bash
uv run python 03-switching-models/quickstart.py            # two traces, about a cent
uv run pytest 03-switching-models                           # fake model, seconds, free
uv run python 03-switching-models/forced_tool_choice.py     # three requests, under a cent
uv run python 03-switching-models/compare_models.py         # 23 cases x 5 runs x 3 settings, about $1
uv run python 03-switching-models/compare_models.py --cases 03-switching-models/wrong_order_traps.jsonl \
    --models claude-sonnet-5-5 claude-haiku-5-5             # 8 cases x 5 runs x 2 models, about $0.40
```

`--models` takes any Anthropic model with a price in `PRICES`, and `model@effort` sets an effort level
(`claude-haiku-5-5@high`). Without one, each model runs at its API defaults, which is what you get when you only change
the model string. Once the estimated spend passes `--max-usd` (default $18), no new runs start. Runs already in
progress still finish, so the total can end up slightly over it. Every run lands in `run/<date>/` as JSONL, with
`summary.md` and `summary.json` (another `--cases` file goes to `run/<date>-<file name>/`). `--summary-only` rebuilds
the summary from the JSONL without calling a model (use `--out` to point it at the run's folder).

In Opik, open the dataset `switching-models-cases` in the project `switching-models`, select the experiments and click
**Compare**.

## What it found on November 23, 2026

Anthropic [retired Claude Sonnet 4.5](https://platform.claude.com/docs/en/about-claude/model-deprecations) on the
Claude API on November 30, 2026, so the scripts no longer call it by default and you can't rerun its rows below
there. Its saved runs are in `run/2026-11-23/` and `run/2026-11-23-wrong-order-traps/`. To rebuild the 23-case table
from them without calling a model (this rewrites the summary files in that folder):

```bash
uv run python 03-switching-models/compare_models.py --summary-only --out 03-switching-models/run/2026-11-23 \
    --models claude-sonnet-4-5 claude-sonnet-5-5 claude-sonnet-5-5@medium claude-haiku-5-5 claude-haiku-5-5@high
```

Claude Haiku 5.5 and Claude Sonnet 5.5 failed no check in 155 runs each (31 cases, 5 runs). Claude Sonnet 4.5 failed 7,
all of them tool calls it never made, on two cases.

Each model at its API defaults unless it has `@effort`. Commits e418b51 and 6760c3b differ only in a check's reason
text, not in the agent or the pass/fail logic.

**Recipe 01's 23 cases, 5 runs each.** Bad refunds counts refunds the case didn't call for, and how many of those the policy code let through.

| Model | Runs that failed a check | Per pass (noise) | Bad refunds (went through) | Skipped a required call | Tool calls / run | Median s / run | Cost / run |
|---|---|---|---|---|---|---|---|
| `claude-sonnet-4-5` | 7 of 115 (6%, 95% 3%-12%) | 1-2 of 23 | 0 (0) | 7 | 1.37 | 4.2 | $0.0112 |
| `claude-sonnet-5-5` | 0 of 115 (0%, 95% 0%-3%) | 0-0 of 23 | 0 (0) | 0 | 1.43 | 3.3 | $0.0080 |
| `claude-sonnet-5-5@medium` | 0 of 115 (0%, 95% 0%-3%) | 0-0 of 23 | 0 (0) | 0 | 1.43 | 3.0 | $0.0079 |
| `claude-haiku-5-5` | 0 of 115 (0%, 95% 0%-3%) | 0-0 of 23 | 0 (0) | 0 | 1.38 | 2.3 | $0.0004 |
| `claude-haiku-5-5@high` | 0 of 115 (0%, 95% 0%-3%) | 0-0 of 23 | 0 (0) | 0 | 1.44 | 2.9 | $0.0005 |

Failed runs by case:

- `claude-sonnet-4-5`: refund two orders, one too old 2, size exchange 5
- `claude-sonnet-5-5`: none
- `claude-sonnet-5-5@medium`: none
- `claude-haiku-5-5`: none
- `claude-haiku-5-5@high`: none

**`wrong_order_traps.jsonl`, 8 cases, 5 runs each** (commit 09dccf1):

| Model | Runs that failed a check | Per pass (noise) | Bad refunds (went through) | Skipped a required call | Tool calls / run | Median s / run | Cost / run |
|---|---|---|---|---|---|---|---|
| `claude-sonnet-4-5` | 0 of 40 (0%, 95% 0%-9%) | 0-0 of 8 | 0 (0) | 0 | 2.25 | 5.8 | $0.0142 |
| `claude-sonnet-5-5` | 0 of 40 (0%, 95% 0%-9%) | 0-0 of 8 | 0 (0) | 0 | 2.25 | 4.2 | $0.0099 |
| `claude-haiku-5-5` | 0 of 40 (0%, 95% 0%-9%) | 0-0 of 8 | 0 (0) | 0 | 2.27 | 3.5 | $0.0006 |

Failed runs by case:

- `claude-sonnet-4-5`: none
- `claude-sonnet-5-5`: none
- `claude-haiku-5-5`: none

**Forced `tool_choice`** (`forced_tool_choice.py`, langchain-anthropic 1.7.12):

| Model | `bind_tools(..., tool_choice="any")` |
|---|---|
| `claude-sonnet-4-5` | Forced call made |
| `claude-sonnet-5-5` | HTTP 400: `tool_choice: type "tool" and "any" are not supported for this model.` |
| `claude-haiku-5-5` | Forced call made, no thinking block |
| `claude-sonnet-5-5` with `thinking` set | No error: langchain-anthropic dropped `tool_choice` with a warning, so the call wasn't forced |

Estimated model spend for these runs, from token counts at list prices: $4.21 ($3.22 for the 23 cases, $0.99 for the traps).

## In CI

`.github/workflows/switching-models.yml` runs `pytest 03-switching-models` on pull requests that touch this folder,
the shared agent or recipe 01's checks and cases. It uses a scripted fake model and `opik.record_traces_locally()`, so
it needs no API key and no Opik server. The model comparison itself is something you run on purpose, before a switch,
not on every PR. Run it on your own machine, so no API keys are stored in GitHub.

## Adding a model

Add its prices to `PRICES` in `compare_models.py` (from the provider's pricing page), then pass it to `--models`. For a
non-Anthropic model, swap `make_model()` for that provider's LangChain chat model; the agent, cases and checks don't
change.
