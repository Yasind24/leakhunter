# LeakHunter

**A Claude agent that finds leaks in a city water network, explains why, and writes the work order. Scored on a public benchmark where the real leaks are known.**

Indian cities lose a large share of treated water before it reaches a tap. Finding those losses today means an
engineer reading night-flow charts and a crew walking pipes with listening sticks. LeakHunter turns that
detective work into an agent that reasons over sensor data with real hydraulic tools, and abstains when the
evidence is thin, so nobody digs a dry hole.

> Status: week 1 of 6. Data pipeline and the first two tools are in. The agent comes in week 4.

## How it works

- **Claude reasons, Python measures.** The agent never eyeballs raw numbers. Every figure in a work order comes
  from a deterministic tool call, so it can be checked.
- **Two modes**, mirroring how a non-revenue water (NRW) team works: *reactive* ("pressure just dropped at
  sensor n54, what's going on?") and *proactive* (a weekly sweep for slow, hidden leaks).
- **Tools** (served over MCP, coming in week 4):

| Tool | Status | What it does |
| --- | --- | --- |
| `query_scada` | done | Sensor readings for a window, downsampled to about 200 points |
| `night_flow_check` | done | 2-4 AM net inflow against a baseline; a sustained rise is the classic leak sign |
| `pressure_residuals` | planned | Measured minus modelled pressure per sensor, via WNTR |
| `find_changepoints` | planned | When did a residual shift? Estimates leak start |
| `localise_leak` | planned | Ranks candidate pipes by how well a leak there explains the residuals |
| `network_context` | planned | Pipe material, diameter, neighbours |
| `draft_work_order` | planned | Structured work order with confidence and evidence |

## Data: BattLeDIM L-Town

[BattLeDIM](https://github.com/KIOS-Research/BattLeDIM) simulates "L-Town": 782 junctions, 905 pipes, two
reservoirs, one tank, 33 pressure sensors, 3 flow sensors and 82 smart meters, at 5-minute resolution.

| Year | Leaks | Role |
| --- | --- | --- |
| 2018 | 14 | Development: build and tune tools, write prompts |
| 2019 | 23 | Held-out exam. Answers live in `data/locked/`; only the eval harness may read them |

## Quickstart

```bash
uv venv && source .venv/bin/activate
uv pip install -e ".[dev]"
scripts/fetch_battledim.sh      # network models + leak configs from the official repo
scripts/generate_all.sh         # simulate both years with WNTR (about an hour per year)
pytest
python scripts/first_look.py    # night flow vs the known 2018 leaks
```

## Credits

L-Town and BattLeDIM by KIOS CoE, University of Cyprus. See [NOTICE.md](NOTICE.md). Code is MIT.
