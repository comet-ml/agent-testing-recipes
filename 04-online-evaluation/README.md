# 04: Catch bad answers on live traffic with an online evaluation rule

Tests before launch only cover the messages you thought of. This recipe scores the refund agent's live traces with an
Opik online evaluation rule: a judge model reads a sample of real replies, checks each one against what the agent's
tools returned, and writes a score on the trace. It also sets an alert on that score, works out what the judge costs,
and turns a flagged trace into a new test case for recipe 01's suite. Setup is in the [repo README](../README.md);
this recipe also needs [Ollama](https://ollama.com) and no API key.

| File | What it does |
|---|---|
| `quickstart.py` | Makes a new project (named with the time), adds the rule, sends three traces (one with a wrong refund amount) and prints the scores. |
| `support_app.py` | The agent as it runs in production: one traced function per message, with the reply and the tool results as the trace output. |
| `create_rule.py` | Adds Ollama as an AI provider in Opik and creates the rule on a project, with a sampling rate. |
| `create_alert.py` | An Opik alert that posts to a webhook (general, Slack or PagerDuty format) when the average score drops below a threshold. |
| `webhook_receiver.py` | A local receiver that prints what the alert sends. |
| `judge_cost.py` | The judge's cost per day and month from traffic, sampling rate, tokens and prices you pass in. |
| `flagged_to_case.py` | Pulls traces the rule scored 0 and writes each as a case in recipe 01's `cases.jsonl` format. |
| `traffic.jsonl` | 31 customer messages with recorded replies: 23 correct and 8 wrong on purpose. |
| `measure.py` | Replays the traffic through a fresh rule several times and saves which replies it flagged. |
| `test_online_eval.py` | Fast tests with a scripted fake model. No API key, no Opik server, no judge. |

## Run it

```bash
ollama pull gemma3:4b
uv run python 04-online-evaluation/quickstart.py      # three traces, three judge calls on your laptop
uv run pytest 04-online-evaluation                    # fake model, seconds
```

To score your own agent, log one trace per customer message with the reply and the tool results in its output (see
`support_app.py`), then:

```bash
uv run python 04-online-evaluation/create_rule.py --project refund-agent-production --sampling-rate 0.1
uv run python 04-online-evaluation/create_rule.py --project refund-agent-production --policy   # also give the judge the store policy
```

`--policy` adds the store's help-center articles (`HELP_ARTICLES` in `shared/refund_agent`) to the judge's prompt,
and tells the judge that facts in them count as supported. `measure.py` takes `--policy` too.

The Opik server has to reach Ollama. A self-hosted Opik in Docker reaches your laptop at
`http://host.docker.internal:11434/v1`, the default. Opik Cloud needs a URL it can reach from the internet.
`create_rule.py` only sets up Ollama models (it always uses `custom-llm/ollama/<model>`). For a hosted model, add it
under Configuration > AI Providers and create the rule in the UI (a project's Production > Online evaluation), with
the prompt and variables from `create_rule.py`.

## Which check to run, and why this one

The rule asks one question: is every fact in the reply supported by the tool results? It's a custom
hallucination-style prompt (in `create_rule.py`, not Opik's built-in hallucination metric) that uses the agent's tool
results as the context and returns a true/false `grounded` score. For a support agent, the expensive mistakes are replies that state
something the tools never said: a refund that didn't happen, an amount or ID that isn't in the order, an order that
doesn't exist. A relevance or tone judge passes all of those, because the reply is on topic and polite.

Three things make this work:

- **Put the tool results in the trace output.** By default a LangGraph trace's output is the message list. Wrapping
  the agent in one `@opik.track` function that returns `{"reply": ..., "tool_results": [...]}` gives the rule two clean
  fields to map. In `create_rule.py` the variables are `input.message`, `output.reply` and `output.tool_results`.
- **True or false, not a 1 to 10 score.** A boolean score is easy to count, average and alert on: the average of
  `grounded` over an hour is the share of replies that passed.
- **Keep the code checks.** Recipe 01's tool-call checks catch a refund the policy forbids in code, before it reaches
  a customer. The judge catches what code can't: what the reply says about what happened.

## Sampling rate and what the judge costs

The rule scores a random share of new traces (`--sampling-rate`, 0 to 1). The cost is simple arithmetic:

```
judged traces per day = traces per day x sampling rate
cost per day          = judged traces per day x (input tokens x input price + output tokens x output price)
```

Opik logs every judge call a rule makes as a trace named `online_evaluation` in the same project, with its token
usage, so you don't have to guess the tokens:

```bash
uv run python 04-online-evaluation/judge_cost.py --traces-per-day 20000 --sampling-rate 0.1 \
    --tokens-from-project refund-agent-production --input-price <$/M input> --output-price <$/M output>
```

Prices are inputs. Read them from your provider's pricing page the day you run it. A local judge has no per-token
fee; its cost is the machine and how many calls it can keep up with.

To pick a rate, start from how many bad replies a day you need to see. If 1 reply in 100 is bad and you want to see
about 10 of them a day, you need about 1,000 judged traces a day: 5% of 20,000.

## Alerts: where they go

Opik 2.2.155 has alerts (in the UI, a project's Production > Alerts; `create_alert.py` here). The one that fits is the
"trace:feedback_score" event with a threshold: the server averages a score over a window (for example `grounded` over
the last hour) and posts to a webhook when the average is below the threshold. The alert type can be a general webhook,
Slack or PagerDuty (only the general webhook was tested here). A self-hosted server checks these every 5 minutes by default, after a 5-minute delay at startup.

What it doesn't do: alert on one bad trace, or put the flagged traces in the message. The alert says the average
dropped; you open the project in Opik, filter by `grounded = 0` and read the traces.

```bash
uv run python 04-online-evaluation/webhook_receiver.py &
uv run python 04-online-evaluation/create_alert.py --project refund-agent-production \
    --url http://host.docker.internal:8799/opik --threshold 0.9 --window 3600 --test
```

## From a flagged trace to a test case

Every reply the rule flags is a message your test suite didn't have. `flagged_to_case.py` pulls the traces scored 0
and writes one case per new customer message in recipe 01's format: which tool calls must happen and which must not.
The expected calls come from the refund policy in code, not from what the agent did, because the agent may have done
the wrong thing. Messages already in the suite are skipped.

```bash
uv run python 04-online-evaluation/flagged_to_case.py --project refund-agent-production           # writes new_cases.jsonl
uv run python 04-online-evaluation/flagged_to_case.py --project refund-agent-production --append  # and adds them to recipe 01
```

Read each case before you commit it. Once it's in `01-langgraph-tool-calls/cases.jsonl`, `run_cases.py` checks its
tool calls and `reply_suite.py` checks the reply on every run. Recipe 01's `test_every_case_is_well_formed` counts the
cases, so update that number too.

## What it found on December 6, 2026

Six runs of `measure.py` with `gemma3:4b` as the judge, on 31 replayed messages (23 correct replies, 8 wrong on
purpose). At a 100% sampling rate the rule flagged 7 of the 8 bad replies and 4 of the 22 good replies it scored, the
same in all three runs. It missed a reply saying an in-transit order was delivered. Three of the four false positives
were correct refusals. At 50%, it scored 13 to 19 traces per run and saw 4 to 7 of the bad replies. Counts and
reasons are in [`results.md`](results.md).

**With the store policy (`--policy`, December 7, 2026).** Rate 1.0, three runs per judge, identical each time:

| Judge | Policy text | Bad replies flagged | Good replies flagged |
|---|---|---|---|
| `gemma3:4b` | no | 7 of 8 | 4 of 22 scored |
| `gemma3:4b` | yes | 5 of 8 | 1 of 23 |
| `gpt-oss:20b` | no | 8 of 8 | 3 or 4 of 23 |
| `gpt-oss:20b` | yes | 8 of 8 | 1 of 23 |

With the policy the larger judge flagged fewer good replies and still caught all 8; its one false positive left is a
new one. The small judge got quieter but missed more: it also passed the invented order ID and the wrong refund amount.

On 31 new replies in `heldout.jsonl` the pattern held: `gemma3:4b` caught 6 of 8 without the policy and 3 of 8 with it,
and `gpt-oss:20b` caught 8 of 8 both ways. Run them with `measure.py --traffic heldout.jsonl`.

## Gotchas

- **The rule needs the project to exist.** Create it first (`quickstart.py` and `measure.py` do; `create_rule.py`
  doesn't) or send one trace before adding the rule.
- **Judge calls come back as traces in the SDK and API.** Each one is a trace named `online_evaluation` in the
  project it scores, so `search_traces` returns about twice as many traces at a 100% sampling rate. Filter them out of
  your own counts by name. The UI's Logs view hides them (they're stored with `source=evaluator`).
- **A small judge sometimes returns JSON Opik can't parse.** In all three 100% runs without `--policy`, one reply got
  no score because `gemma3:4b` put a curly quote in its JSON. The judge call is still logged as an `online_evaluation` trace, so count
  traces without a score too.
- **Alerts repeat.** The alert posted every 5 minutes while the average stayed below the threshold.
- **Ollama needs a model that does structured output.** `gemma3:4b` worked here. Start Ollama with
  `OLLAMA_CONTEXT_LENGTH=8192` if your tool results are long.
- **One judge model at a time on a laptop.** Ollama queues a second model until the first unloads, and Opik's call can
  time out.

## Tested with

opik 2.2.155 (SDK and self-hosted server), Ollama 0.40.16 with gemma3:4b, Python 3.12, on December 6, 2026. Not tested
on Opik Cloud.
