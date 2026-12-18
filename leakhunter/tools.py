"""Deterministic analysis tools. The agent calls these; it never eyeballs raw series.

Every tool returns a small JSON-able dict: summaries, not raw time series,
so token cost stays low and every number in a work order traces to a tool call.
"""
from __future__ import annotations

import math
from datetime import timedelta

import pandas as pd

from .data import KINDS, connect

MAX_POINTS = 200


def _resample_rule(start: pd.Timestamp, end: pd.Timestamp) -> str:
    span_h = (end - start).total_seconds() / 3600
    for rule, hours in (("5min", 1 / 12), ("1h", 1), ("6h", 6), ("1D", 24), ("7D", 168)):
        if span_h / hours <= MAX_POINTS:
            return rule
    return "30D"


def query_scada(kind: str, sensors: list[str], start: str, end: str, year: str | None = None) -> dict:
    """Readings for some sensors over a window, downsampled to at most ~200 points per sensor.

    kind: pressure | flow | level | demand. start/end: ISO timestamps.
    """
    if kind not in KINDS:
        return {"error": f"kind must be one of {sorted(KINDS)}"}
    start_ts, end_ts = pd.Timestamp(start), pd.Timestamp(end)
    year = year or str(start_ts.year)
    con = connect()
    df = con.execute(
        """SELECT sensor, ts, value FROM readings
           WHERE year = ? AND kind = ? AND sensor IN (SELECT unnest(?)) AND ts BETWEEN ? AND ?""",
        [year, kind, sensors, start_ts, end_ts],
    ).df()
    if df.empty:
        return {"error": "no data for that selection", "kind": kind, "sensors": sensors}
    rule = _resample_rule(start_ts, end_ts)
    wide = df.pivot(index="ts", columns="sensor", values="value").resample(rule).mean().round(2)
    return {
        "kind": kind,
        "unit": KINDS[kind][1],
        "resolution": rule,
        "start": str(start_ts),
        "end": str(end_ts),
        "summary": {
            s: {"mean": round(float(wide[s].mean()), 2), "min": round(float(wide[s].min()), 2),
                "max": round(float(wide[s].max()), 2)}
            for s in wide.columns
        },
        "series": {s: wide[s].dropna().tolist() for s in wide.columns},
        "timestamps": [t.isoformat() for t in wide.index],
    }


TANK_AREA_M2 = math.pi * 8.0 ** 2  # tank T1, 16 m diameter (from L-TOWN model)


def net_inflow(year: str) -> pd.Series:
    """System consumption + losses at 5-min resolution (m3/h).

    Water in through the two inlet pipes, minus what went into storage in tank T1.
    Without the tank correction, night flow jumps around with the pump's refill cycle.
    """
    con = connect()
    wide = con.execute(
        """PIVOT (SELECT ts, sensor, value FROM readings
                  WHERE year = ? AND ((kind = 'flow' AND sensor IN ('p227', 'p235')) OR (kind = 'level' AND sensor = 'T1')))
           ON sensor IN ('p227', 'p235', 'T1') USING first(value) ORDER BY ts""",
        [year],
    ).df().set_index("ts")
    fill = wide["T1"].diff().shift(-1).fillna(0) * TANK_AREA_M2 * 12  # m/5min -> m3/h
    return (wide["p227"] + wide["p235"] - fill).rename("net_inflow_m3_per_h")


def night_flow_series(year: str, night_start: int = 2, night_end: int = 4) -> pd.Series:
    """Daily minimum-night-flow proxy: mean net inflow (m3/h) between night_start and night_end."""
    s = net_inflow(year)
    s = s[(s.index.hour >= night_start) & (s.index.hour < night_end)]
    return s.resample("1D").mean().rename("mnf")


def night_flow_check(start: str, end: str, baseline_days: int = 28, threshold_m3_per_h: float = 3.0) -> dict:
    """Compare minimum night flow (2-4 AM system inflow) in a window against the preceding baseline.

    A sustained rise in night flow, when customers are asleep, is the classic sign of a new leak.
    Returns the baseline, the window level, the change, and the first day the rise crossed the threshold.
    """
    s_ts, e_ts = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
    year = str(s_ts.year)
    mnf = night_flow_series(year)
    base = mnf[(mnf.index >= s_ts - timedelta(days=baseline_days)) & (mnf.index < s_ts)]
    win = mnf[(mnf.index >= s_ts) & (mnf.index <= e_ts)]
    if win.empty:
        return {"error": "no data in window"}
    if len(base) < 7:
        # Start of the year: fall back to the first week of the window as its own baseline.
        base = win.iloc[:7]
    b = float(base.median())
    excess = win - b
    over = excess[excess > threshold_m3_per_h]
    first = None
    if not over.empty:
        # first day of a run of at least 3 consecutive days above threshold
        flags = (excess > threshold_m3_per_h).astype(int)
        run = flags.groupby((flags != flags.shift()).cumsum()).transform("sum") * flags
        sustained = run[run >= 3]
        first = sustained.index[0].date().isoformat() if not sustained.empty else None
    return {
        "metric": "minimum night flow: mean net inflow (inlets minus tank filling), 02:00-04:00",
        "unit": "m3/h",
        "baseline_m3_per_h": round(b, 2),
        "baseline_days": int(len(base)),
        "window_mean_m3_per_h": round(float(win.mean()), 2),
        "window_last_m3_per_h": round(float(win.iloc[-1]), 2),
        "excess_last_m3_per_h": round(float(excess.iloc[-1]), 2),
        "threshold_m3_per_h": threshold_m3_per_h,
        "sustained_rise_from": first,
        "verdict": "suspicious rise" if first else "within normal range",
        "daily": {d.date().isoformat(): round(float(v), 2) for d, v in win.items()},
    }
