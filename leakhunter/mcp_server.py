"""MCP server exposing the LeakHunter toolbox to Claude Desktop, Claude Code or any MCP client.

Run:  python -m leakhunter.mcp_server            (stdio)
Env:  LEAKHUNTER_YEAR=2018   LEAKHUNTER_AS_OF=2018-03-09   (the clock: no data after this date)
      LEAKHUNTER_STATE=path.json  (optional: work orders, baseline and tool log persist across servers;
                                   scripts/run_claude_code.py uses this to replay a year one review at a time)

Claude Code:  claude mcp add leakhunter -- python -m leakhunter.mcp_server
"""
from __future__ import annotations

import os

import pandas as pd
from mcp.server.mcpserver import MCPServer

from .toolbox import Toolbox

YEAR = os.environ.get("LEAKHUNTER_YEAR", "2018")
box = Toolbox(year=YEAR, as_of=pd.Timestamp(os.environ["LEAKHUNTER_AS_OF"]) if os.environ.get("LEAKHUNTER_AS_OF") else None)
STATE = os.environ.get("LEAKHUNTER_STATE")
if STATE:
    box.load_state(STATE)


def _call(name: str, args: dict) -> dict:
    out = box.call(name, args)
    if STATE:
        box.save_state(STATE)
    return out

server = MCPServer(
    name="leakhunter",
    instructions=("Leak detection tools for the L-Town water network (BattLeDIM benchmark). "
                  "Start with system_overview. Tools never return data after the server's as_of date."),
)


@server.tool()
def system_overview() -> dict:
    """Briefing: night flow trend, biggest pressure shifts vs the acknowledged baseline, open work orders."""
    return _call("system_overview", {})


@server.tool()
def night_flow_check(start: str, end: str, baseline_days: int = 28) -> dict:
    """Minimum night flow (02:00-04:00 net inflow, m3/h) in a window vs the preceding baseline."""
    return _call("night_flow_check", {"start": start, "end": end, "baseline_days": baseline_days})


@server.tool()
def pressure_residuals(start: str, end: str, compare_start: str | None = None, compare_end: str | None = None) -> dict:
    """Per-sensor night pressure residual shift in a window vs a comparison window or the baseline."""
    args = {"start": start, "end": end}
    if compare_start:
        args |= {"compare_start": compare_start, "compare_end": compare_end}
    return _call("pressure_residuals", args)


@server.tool()
def find_changepoints(sensor: str, start: str, end: str) -> dict:
    """Most likely change date in a sensor's daily residual (or 'night_flow')."""
    return _call("find_changepoints", {"sensor": sensor, "start": start, "end": end})


@server.tool()
def localise_leak(after_start: str, after_end: str, before_start: str | None = None, before_end: str | None = None) -> dict:
    """Rank pipes by how well a leak there explains the pressure change between two windows."""
    args = {"after_start": after_start, "after_end": after_end}
    if before_start:
        args |= {"before_start": before_start, "before_end": before_end}
    return _call("localise_leak", args)


@server.tool()
def network_context(pipe: str) -> dict:
    """Pipe size, length, ends, nearest sensors and nearby open work orders."""
    return _call("network_context", {"pipe": pipe})


@server.tool()
def list_work_orders() -> dict:
    """Work orders issued in this session."""
    return _call("list_work_orders", {})


@server.tool()
def acknowledge_shift(reason: str) -> dict:
    """Accept the current pressure state as the new baseline."""
    return _call("acknowledge_shift", {"reason": reason})


@server.tool()
def draft_work_order(pipe: str, suspected_start: str, est_leak_m3_per_h: float, confidence: str,
                     urgency: str, evidence: list[str], summary: str) -> dict:
    """Issue a work order. confidence: low|medium|high; urgency: routine|this_week|immediate."""
    return _call("draft_work_order", dict(pipe=pipe, suspected_start=suspected_start,
                                             est_leak_m3_per_h=est_leak_m3_per_h, confidence=confidence,
                                             urgency=urgency, evidence=evidence, summary=summary))


@server.tool()
def query_scada(kind: str, sensors: list[str], start: str, end: str) -> dict:
    """Raw sensor readings (pressure | flow | level | demand), downsampled to about 200 points."""
    return _call("query_scada", {"kind": kind, "sensors": sensors, "start": start, "end": end})


if __name__ == "__main__":
    server.run()
