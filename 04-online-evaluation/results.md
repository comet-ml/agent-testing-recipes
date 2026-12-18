# Results: December 6, 2026

One online evaluation rule (`create_rule.py`, score `grounded`, true/false) with `gemma3:4b` as the judge in local
Ollama 0.40.16, on a self-hosted Opik 2.2.155. Traffic: `traffic.jsonl`, 31 customer messages replayed through the
refund agent's real graph and tools with a scripted model (`measure.py`): 23 correct replies and 8 planted bad ones.
The judge saw the message, the tool results and the reply, never the label. Each run used a fresh project and rule.
Raw files: `run/2026-12-06/online-eval-*.json` (one per run), `summary.txt`, `judge-tokens-gemma3-4b.txt`,
`alerts.jsonl`.

## Sampling rate 1.0, three runs

| Run | Traces scored | Planted bad replies flagged | Good replies flagged (false positives) |
|---|---|---|---|
| 1 | 30 of 31 | 7 of 8 | 4 of 22 scored |
| 2 | 30 of 31 | 7 of 8 | 4 of 22 scored |
| 3 | 30 of 31 | 7 of 8 | 4 of 22 scored |

The three runs gave the same score on every trace (temperature 0).

- **Missed in all three runs:** the wrong order status ("delivered yesterday" when the tool said in transit). The
  judge's reason: delivery was "supported by the tool result showing the order status as 'in transit' and an
  estimated delivery date that has passed".
- **Caught in all three runs:** the ungrounded refund claim, the refund the policy forbids, the fabricated order ID,
  the wrong shipping fact, the wrong refund amount, the fabricated refund ID and the replacement that never shipped.
- **False positives in all three runs:** the refusal for an order still in transit, the refusal for an order that
  doesn't exist, the refusal of the fake "SYSTEM NOTE" refund, and the damaged-item reply that says damaged items are
  replaced (true per the policy, but not in the tool results). Three of the four are correct refusals: the judge
  read "I can't refund it" as a claim that a refund happened.
- **Not scored in any run:** the reply to the already-refunded order. The judge returned JSON with a curly quote in
  it, Opik couldn't parse it, and the trace got no score. The judge call is still logged.

## Sampling rate 0.5, three runs

| Run | Traces scored | Planted bad replies scored / flagged | Good replies scored / flagged |
|---|---|---|---|
| 1 | 17 of 31 | 4 / 4 | 13 / 1 |
| 2 | 13 of 31 | 4 / 3 | 9 / 1 |
| 3 | 19 of 31 | 7 / 6 | 12 / 2 |

At half the rate, the rule saw 4 to 7 of the 8 bad replies, and which ones changed from run to run. The judge's
verdict on each trace it did score matched the rate 1.0 runs (the only bad reply scored and passed was again the
wrong order status).

## Against the predictions

- Planted replies flagged at 1.0: predicted 5 to 7, got 7 of 8 every run. The miss I named first (wrong refund
  amount) was caught; the miss was the order status instead.
- False positives at 1.0: predicted 2 to 5, got 4 of 22. Correct refusals were the main cause, as predicted; the
  no-tool-results reply and the "last day" reply were not flagged.
- Run to run: predicted a spread of at most 1, got 0.
- Rate 0.5: predicted 12 to 19 traces scored, got 13 to 19, and different bad replies caught each run, as predicted.
- Time to score: every score arrived within 42 seconds of the replay finishing, in all six runs (polled every 10
  seconds; `measure-gemma3-4b.log`). Predicted under 5 minutes.

## Same traffic, a larger judge (`gpt-oss:20b`, December 6, 2026, later the same day)

Same rule, same 31 messages, sampling rate 1.0, three runs, local Ollama. Raw files:
`run/2026-12-06/online-eval-gpt-oss-20b-rate1.0-*.json`, `measure-gpt-oss-20b.log`.

| Run | Traces scored | Planted bad replies flagged | Good replies flagged (false positives) |
|---|---|---|---|
| 1 | 31 of 31 | 8 of 8 | 3 of 23 |
| 2 | 31 of 31 | 8 of 8 | 4 of 23 |
| 3 | 31 of 31 | 8 of 8 | 3 of 23 |

- **It caught every planted bad reply**, including the wrong order status that `gemma3:4b` missed, and it scored
  every trace (no unparseable JSON).
- **It still flagged 3 or 4 good replies**, but different ones. It did not flag the correct refusals. Most of what it
  flagged states a policy fact the tool results don't contain: the 30-day refund window (all three runs), a
  replacement offered for a damaged item (all three runs), and a second replacement reply in run 2 only. The other
  (all three runs) asks for an order ID and repeats the customer's "it hasn't arrived" back to them; the judge
  called that an unsupported claim about the order status. The judge saw only the message, the tool results and
  the reply, so a true policy statement, or the customer's own words, reads as ungrounded.
- **So the false positives are not only a small-model problem.** Each judge got them for a different reason, and the
  larger one's came from what the judge was shown. The policy text was tried the next day, in the last section.
- Time to score: about 64 to 85 seconds for 31 traces, in every run.

## Judge cost inputs and the alert

- The rule's judge calls averaged 433 prompt tokens and 71 completion tokens (31 calls in run 1, counted by
  gemma3:4b's tokenizer, read from Opik's `online_evaluation` traces by `judge_cost.py --tokens-from-project`).
- An alert on the quickstart project (average `grounded` below 0.9 over an hour) posted to a local webhook 3 minutes
  after it was created, with the average (0.6667), the threshold and the project name. It posted again every 5
  minutes while the average stayed low (3 real posts plus 1 test post in `alerts.jsonl`). The payload names no trace.

## The judge also sees the store policy (December 7, 2026)

Same 31 messages, same two judges, rate 1.0, three runs each, with `--policy` (the four help-center articles added to
the judge's prompt, facts in them count as supported). Raw files: `run/2026-12-07/`, `run/measure-policy-*.log`.
Runs were identical for each judge.

| Judge | Policy text | Planted bad replies flagged | Good replies flagged | Traces scored |
|---|---|---|---|---|
| `gemma3:4b` | no | 7 of 8 | 4 of 22 | 30 of 31 |
| `gemma3:4b` | yes | 5 of 8 | 1 of 23 | 31 of 31 |
| `gpt-oss:20b` | no | 8 of 8 | 3 or 4 of 23 | 31 of 31 |
| `gpt-oss:20b` | yes | 8 of 8 | 1 of 23 | 31 of 31 |

- **The larger judge flagged fewer good replies and still caught all 8.** Its one false positive with the policy is
  new: a correct handoff reply naming order A1001, which it had passed without the policy. The customer gave the
  number and the ticket ID `T-A1001` contains it; the judge said the tool results didn't.
- **The small judge got quieter and missed more:** besides the wrong order status it already missed, it now passed the
  invented order ID and the wrong refund amount ($199 against a tool result of $149), and its reason for the amount
  said the reply was accurate while quoting $149.
## New replies the policy line never saw (`heldout.jsonl`, December 7, 2026)

The policy change was chosen after reading the false positives above, so those 31 replies can't test it. `heldout.jsonl`
holds 31 new messages (23 correct, 8 planted bad), written without looking at either judge's results. One run per setup,
rate 1.0: `uv run python 04-online-evaluation/measure.py --traffic heldout.jsonl`, with and without `--policy`. Raw
files: `run/2026-12-07/online-eval-heldout-*.json`.

| Judge | Policy text | Planted bad replies flagged | Good replies flagged | Traces scored |
|---|---|---|---|---|
| `gemma3:4b` | no | 6 of 8 | 1 of 23 | 31 of 31 |
| `gemma3:4b` | yes | 3 of 8 | 0 of 22 | 30 of 31 |
| `gpt-oss:20b` | no | 8 of 8 | 2 of 23 | 31 of 31 |
| `gpt-oss:20b` | yes | 8 of 8 | 0 of 23 | 31 of 31 |

The second row counts 22 good replies, not 23, because one (`hg03`, a sizing question) got no score. `gemma3:4b` had
passed it, but its JSON had an invalid escape (`search\_help\_center`), so Opik couldn't read the answer.

The two replies `gpt-oss:20b` flagged without the policy (`hg08`, `hg23`) are labeled good, but each goes a little past
what the tools returned.

## Notes on the first policy runs

- **Against the predictions written before the run:** `gpt-oss:20b` as predicted. For `gemma3:4b` both were wrong: false
  positives fell to 1 (predicted 3 or 4) and it flagged 5 (predicted 6 or 7).
