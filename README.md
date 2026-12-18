# LeakHunter

**A Claude agent that finds leaks in a city water network, explains why, and writes the work order. Scored against a public benchmark where the real leaks are known.**

Indian cities lose a large share of treated water before it reaches a tap. Today, finding those losses means an
engineer reading night-flow charts and a crew walking pipes with listening sticks. LeakHunter turns that detective
work into an agent. It reasons over sensor data with real hydraulic tools. When the evidence is thin, it abstains,
so nobody digs a dry hole.

**[Explore the interactive results →](https://yasind24.github.io/leakhunter/)** (network map, every leak, every work order)

![2018 night flow vs the known leaks](reports/2018_night_flow_vs_leaks.png)

*Night flow rises during the big leaks and falls back after repairs. It tells you **when** and **how much** water is
lost, never **where**. The pressure tools below find the pipe.*

## How it works

**Claude reasons, Python measures.** The agent never eyeballs raw numbers. Every figure in a work order comes from a
deterministic tool call, and the eval checks that automatically.

**Two modes, like a real non-revenue water (NRW) team:**
- *Reactive:* a cheap deterministic alarm wakes the agent the same day. It fires when a pressure sensor has been more
  than 6 sigma off its baseline for 3 days.
- *Proactive:* a weekly sweep looks for slow, quiet leaks below the alarm level.

```
 alarm or weekly sweep ──► Claude agent ──► work order (pipe, start date, size, confidence, evidence)
                               │  ▲              or "no actionable leak"
                    tool calls │  │ results
                               ▼  │
                  toolbox / MCP server (clock-bound: no data after "today")
                   │                         │
           SCADA in DuckDB            L-Town hydraulic model (WNTR / EPANET)
```

| Tool | What it does |
| --- | --- |
| `system_overview` | Today's briefing: night-flow trend, biggest pressure shifts, open work orders |
| `night_flow_check` | 02:00-04:00 net inflow (tank-corrected) against a baseline |
| `pressure_residuals` | Each sensor compared with what the other 32 predict; a leak pulls nearby sensors down |
| `find_changepoints` | When did a sensor (or night flow) shift? |
| `localise_leak` | Matches the pressure change against simulated 20 m³/h leaks at all 782 junctions and ranks pipes |
| `network_context` | Pipe size, length, nearest sensors, open work orders nearby |
| `acknowledge_shift` | Accept a change as the new normal, for example after a repair |
| `draft_work_order` | Structured work order with confidence, urgency and evidence |

The same toolbox is served over MCP (`leakhunter/mcp_server.py`), so you can investigate from Claude Code or
Claude Desktop.

## Data: BattLeDIM L-Town

[BattLeDIM](https://github.com/KIOS-Research/BattLeDIM) simulates L-Town, a realistic network:

- 782 junctions and 905 pipes
- two reservoirs and one pumped tank
- 33 pressure sensors, 3 flow sensors and 82 smart meters
- readings every 5 minutes

The agent only ever sees the operator's *model* of the network. The "real" network that generated the data stays
hidden, just like at a utility.

| Year | Leaks | Role |
| --- | --- | --- |
| 2018 | 14 | Development: build and tune tools, prompts and thresholds |
| 2019 | 23 | Held-out exam. Answers live in `data/locked/`, and only `scripts/evaluate.py` reads them |

## Results

On **2019, a year the agent never saw** (the prompt was tuned on 2018 and then frozen), against a rules baseline that
uses the same hydraulic tools:

| 2019, held out | Leaks found | False alarms | Water saved | Days to detect (median) | Location error (median) |
| --- | --- | --- | --- | --- | --- |
| Rules baseline | 6 / 23 | 1 | 13.0% | 27.4 | 112 m |
| **Claude agent (Opus 5.5)** | **10 / 23** | 1 | **27.1%** | **13.9** | **21 m** |

- Claude found 67% more leaks and saved twice as much water, with the same single false alarm.
- It caught the big bursts within 0 to 3 days, often on the exact pipe.
- All 13 of its work orders passed the grounding check: every number traces back to a tool result.
- On the 2018 practice year the two tie on leaks found (10 of 14), and Claude saves more water (63.7% vs 60.2%).
- Most misses are slow leaks of 5 to 11 m³/h, which barely move the pressure sensors.

The 2019 exam ran through Claude Code in headless mode on a Claude subscription: 122 reviews in 82 minutes.
[EVALS.md](EVALS.md) has the method, the per-leak table and the failure analysis.

## Quickstart

```bash
uv venv && source .venv/bin/activate
uv pip install -e ".[dev]"
scripts/fetch_battledim.sh      # network models and leak configs from the official repo
scripts/generate_all.sh         # simulate both years with WNTR (about 50 minutes per year)
pytest                          # 7 tests, no API calls

python scripts/evaluate.py --year 2018 --who rules          # rules baseline
ant auth login                  # or export ANTHROPIC_API_KEY
python scripts/demo.py          # watch the agent work the March 2018 burst (one review, a few cents)
python scripts/evaluate.py --year 2018 --who agent --model claude-opus-5-5 --effort medium
```

Use it from Claude Code:

```bash
LEAKHUNTER_YEAR=2018 LEAKHUNTER_AS_OF=2018-03-09 claude mcp add leakhunter -- python -m leakhunter.mcp_server
```

## Design notes

- **Why an agent at all?** Bursts are easy: the rules baseline finds them in two days. The hard part is everything
  around them:
    - slow leaks that hide in noise for weeks;
    - telling a growing leak that already has a work order apart from a new one;
    - recognising repairs;
    - writing a work order a crew lead trusts.
  Those are judgement calls over several pieces of evidence, which is where a reasoning model earns its cost.
- **Why the Messages API with a manual loop?** The eval replays a year day by day. The harness owns the clock, logs
  every tool call for the grounding check, and caps turns per review.
- **Why not fine-tune?** The signal lives in hydraulics, not language. A physics model plus tools beats teaching an
  LLM to read pressure curves, and it stays auditable.

## Credits

L-Town and BattLeDIM are by KIOS CoE, University of Cyprus. See [NOTICE.md](NOTICE.md). Code is MIT.
