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

The agent and the baseline were frozen on 2018, then each ran once on 2019.

The 2019 agent runs use Claude Code in headless mode (`scripts/run_claude_code.py`) on a Claude subscription
instead of the API. The replay, triggers, system prompt and tools are identical to the 2018 API runs. The model
reaches the tools through the LeakHunter MCP server, with a state file carrying work orders and the baseline
between reviews. Claude Code chooses its own effort level, and "cost" is the notional API price it reports, not
money spent.

| System | Found | False alarms | Duplicates | Days to detect | Location error | Water saved | Grounded WOs | Cost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Rules baseline | 6 / 23 | 1 | 0 | 27.4 | 112 m | 13.0% | n/a | $0 |
| Agent, Claude Opus 5.5 (Claude Code) | 10 / 23 | 1 | 2 | 13.9 | 21 m | 27.1% | 13 / 13 | $0 (about $40 at API prices) |

122 reviews, 0 errors, 82 minutes. To keep the project lean, the Sonnet and Haiku runs were not done.

The run was interrupted once, when the machine slept, and resumed from 2019-10-20. The first resume had a bug:
it re-ran February to April against the October state. Those 11 reviews were thrown away, the run and state files
were restored to 2019-10-20 exactly, and the driver was fixed so a resume never replays days already reviewed.
The prompt was not changed.

### Per leak (agent)

| Pipe | Type | Start | Peak m³/h | Found | Days to detect | Error |
| --- | --- | --- | --- | --- | --- | --- |
| p523 | burst | 01-15 | 28.4 | yes | 0.0 | 0 m |
| p827 | burst | 01-24 | 26.5 | yes | 0.2 | 0 m |
| p514 | burst | 04-02 | 15.6 | yes | 3.1 | 0 m |
| p142 | burst | 06-12 | 27.0 | yes | 2.2 | 42 m |
| p710 | burst | 03-24 | 5.6 | yes | 8.4 | 155 m |
| p586 | slow | 07-26 | 20.5 | yes | 20.4 | 0 m |
| p800 | slow | 08-16 | 22.0 | yes | 19.4 | 116 m |
| p762 | slow | 10-09 | 15.7 | yes | 36.6 | 145 m |
| p654 | slow, from 2018 | 01-01 | 5.5 | yes | 104 | 0 m |
| p427 | slow, from 2018 | 01-01 | 5.1 | yes | 301 | 147 m |
| p331, p426 | burst | 04-20, 10-25 | 10.9, 13.6 | no | | |
| p280, p680 | burst | 02-10, 07-10 | 5.3, 5.4 | no | | |
| p653, p193, p277, p721, p123, p455, p879 | slow | various | 7 to 18 | no | | |
| p257, p810 | slow, from 2018 | 01-01 | 6.9 | no | | |

## Where it fails

- **Small leaks are below the noise.** Every miss but two peaks at 5 to 13 m³/h, about 1% of town demand. They shift
  night pressure by millimetres, so the sensors can't separate them from normal drift. The rules miss them too.
- **Leaks pile up.** By autumn 2019 more than ten leaks run at once. Each new one is a small change on top of many
  others, and localisation gets less precise (p762: 37 days, 145 m).
- **Duplicates.** Two work orders (p79, p163) were second orders for leaks already reported (p710, p762). A slow
  leak keeps drifting after its work order, and the agent read the drift as a new leak.
- **The single false alarm is a near miss.** On 25 April the agent caught the p331 burst, 5 days after it began, but
  sent the crew to p321. That pipe is 304 m away along the network, 4 m beyond the 300 m match radius. So the
  burst counts as missed and the work order counts as a false alarm. Under a 350 m radius the score would be
  11 of 23 with no false alarms. The radius was fixed before the exam, so the official score stays at 10 of 23.
- **Very late detections count as found.** p427 was flagged after 301 days. It counts as a hit under the
  benchmark's rule, but it saved almost no water. That's why the water-saved column matters more than the
  leak count.
