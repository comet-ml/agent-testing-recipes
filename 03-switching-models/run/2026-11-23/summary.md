### Same agent, 23 cases, 5 runs each, 2026-11-23 (commit `6760c3b/e418b51`)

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
