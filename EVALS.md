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
| Agent, Claude Opus 5.5 | pending | | | | | |

The baseline found all 6 bursts in about 2 days. It missed 4 slow leaks of 5-16 m³/h (p427, p810, p31, p654),
whose pressure signal is a few millimetres a week.

## Exam year (2019, held out)

Pending. The agent and the baseline are frozen first, then both run once on 2019.

| System | Found | False alarms | Days to detect | Location error | Water saved | Grounded WOs | Cost |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Rules baseline | | | | | | n/a | $0 |
| Agent, Claude Haiku 5.5 | | | | | | | |
| Agent, Claude Sonnet 5.5 | | | | | | | |
| Agent, Claude Opus 5.5 | | | | | | | |

## Where it fails

To be written from the 2019 per-leak table.
