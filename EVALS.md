# LeakHunter evals

All numbers come from `scripts/evaluate.py`. Raw results are in `reports/results_*.json`.

## Method

- **Data:** BattLeDIM L-Town. 2018 (14 leaks) is the development year. 2019 (23 leaks) is held out, and its answer
  key is read only by the eval script.
- **Replay:** the year is replayed day by day, and tools never return data after "today". The agent is woken by a
  deterministic alarm (reactive) or by a weekly Sunday sweep (proactive).
- **Match rule:** a work order is a true positive when the leak is running on the day it is issued and the named pipe
  is within 300 m of the leaking pipe along the network. A second order for the same leak is a *duplicate*, which
  earns no credit and no penalty. Anything else is a *false alarm*.
- **Water saved:** the volume that would not have leaked if the pipe had been fixed on the detection day, as a share
  of all leaked water. Leak flow comes from the answer key: constant for bursts, growing with area for slow leaks.
- **Grounded work orders:** every number and date in a work order must match a tool result the agent saw before
  issuing it. This is checked automatically.
- **Baseline:** the same tools in a fixed pipeline with no LLM (`leakhunter/baseline.py`). Its thresholds were tuned
  on 2018 only.

## Development year (2018)

| System | Found | False alarms | Days to detect (median) | Location error (median) | Water saved | Cost |
| --- | --- | --- | --- | --- | --- | --- |
| Rules baseline | 10 / 14 | 1 | 2.8 | 20 m | 60.2% | $0 |
| Agent v1, Claude Opus 5.5, effort medium | 9 / 14 | 2 (+1 duplicate) | 2.9 | 40 m | 57.7% | $7.00 |
| Agent v2 (tuned prompt), same model | 10 / 14 | 1 | 4.2 | 104 m | 63.7% | $7.51* |

The baseline found all 6 bursts in about 2 days. It missed 4 slow leaks of 5-16 m³/h (p427, p810, p31, p654),
whose pressure signal is a few millimetres a week.

Agent v1 (81 reviews, 29 min) spotted every burst but sent two crews to the wrong place (p610 for p628, 361 m;
p172 for p866, 300 m). In both cases `localise_leak` compared against an old baseline that still held an earlier
leak, which pulled the location towards the old site. The v2 prompt makes the agent pass a clean 'before' window
(the days just before the change) and re-localise when the top pick sits on a repaired leak or the top-5 spread is
wide. v2 found p628 and caught the slow p31 leak that the baseline misses, but still sends the p866 crew 356 m off,
and missed p866 overall. Every work order in both runs passed the grounding check (12/12, 11/11).

\* v2 re-checks locations more often and hit its $7.50 cap after the 4 Nov review, so the 22 reviews from
11 Nov to 31 Dec were skipped. No 2018 leak starts after 26 Oct, so recall and water saved are unaffected, but
false alarms in Nov-Dec would not show. `evaluate.py --budget` now enforces a cap and records skipped reviews.

## Exam year (2019, held out)

Pending. The agent and the baseline are frozen first, then both run once on 2019.

The 2019 agent runs use Claude Code in headless mode (`scripts/run_claude_code.py`) on a Claude subscription
instead of the API. The replay, triggers, system prompt and tools are identical to the 2018 API runs. The model
reaches the tools through the LeakHunter MCP server, with a state file carrying work orders and the baseline
between reviews. Claude Code chooses its own effort level, and "cost" is the notional API price it reports, not
money spent.

| System | Found | False alarms | Days to detect | Location error | Water saved | Grounded WOs | Cost |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Rules baseline | | | | | | n/a | $0 |
| Agent, Claude Haiku 5.5 | | | | | | | |
| Agent, Claude Sonnet 5.5 | | | | | | | |
| Agent, Claude Opus 5.5 | | | | | | | |

## Where it fails

To be written from the 2019 per-leak table.
