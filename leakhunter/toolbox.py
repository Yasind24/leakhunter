"""The agent's toolbox: every tool the Claude agent (or an MCP client) can call.

A Toolbox is bound to a year and a clock (`as_of`). Tools never return data after `as_of`, so the
agent cannot peek into the future during an evaluation replay. The toolbox also keeps the operator
state between sweeps: the acknowledged pressure baseline and the work orders already issued.

Every tool returns a small JSON-able dict. Numbers in work orders must come from these results
(checked by `grounding_check`).
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import hydraulics as h
from .localise import candidate_pipes, sensor_noise
from .tools import night_flow_series, query_scada as _query_scada

CONFIDENCE = ("low", "medium", "high")
URGENCY = ("routine", "this_week", "immediate")


def _day(s: str | pd.Timestamp) -> pd.Timestamp:
    return pd.Timestamp(s).normalize()


@dataclass
class Toolbox:
    year: str
    as_of: pd.Timestamp = None
    baseline: pd.Series = None  # acknowledged residual level per sensor
    baseline_set_on: str = "reference week (leak-free)"
    work_orders: list = field(default_factory=list)
    acknowledgements: list = field(default_factory=list)
    log: list = field(default_factory=list)  # every tool call and result, for grounding checks

    def __post_init__(self):
        self.D = h.daily_residuals(self.year)
        self.mnf = night_flow_series(self.year)
        self.sigma = sensor_noise()[self.D.columns]
        if self.baseline is None:
            self.baseline = pd.Series(0.0, index=self.D.columns)
        if self.as_of is None:
            self.as_of = self.D.index[-1]

    # ---------- helpers ----------
    def _clip(self, end) -> pd.Timestamp:
        return min(_day(end), _day(self.as_of))

    def _window(self, start, end) -> pd.DataFrame:
        return self.D[_day(start):self._clip(end)]

    def _recent(self, days: int) -> pd.Series:
        return self.D[:_day(self.as_of)].iloc[-days:].mean()

    # ---------- tools ----------
    def system_overview(self) -> dict:
        """Briefing for today: night flow trend, biggest pressure shifts vs the acknowledged baseline,
        open work orders. Start every review here."""
        now = _day(self.as_of)
        cur3 = self._recent(3)
        z = ((cur3 - self.baseline) / (self.sigma / math.sqrt(3))).round(1)
        mnf = self.mnf[:now]
        last7 = float(mnf.iloc[-7:].mean())
        prev28 = float(mnf.iloc[-35:-7].mean()) if len(mnf) > 14 else float("nan")
        cur14 = self._recent(14)
        z14 = ((cur14 - self.baseline) / (self.sigma / math.sqrt(14))).round(1)
        return {
            "as_of": now.date().isoformat(),
            "night_flow_m3_per_h": {"last_7_days": round(last7, 1), "previous_28_days": round(prev28, 1),
                                    "change": round(last7 - prev28, 1)},
            "pressure_baseline_set": self.baseline_set_on,
            "largest_drops_last_3_days": [
                {"sensor": s, "shift_m": round(float(cur3[s] - self.baseline[s]), 3), "z": float(z[s])}
                for s in z.sort_values().index[:5]],
            "largest_rises_last_3_days": [
                {"sensor": s, "shift_m": round(float(cur3[s] - self.baseline[s]), 3), "z": float(z[s])}
                for s in z.sort_values(ascending=False).index[:3]],
            "largest_drops_last_14_days": [
                {"sensor": s, "shift_m": round(float(cur14[s] - self.baseline[s]), 3), "z": float(z14[s])}
                for s in z14.sort_values().index[:5]],
            "open_work_orders": [{k: w[k] for k in ("id", "pipe", "issued", "est_leak_m3_per_h")} for w in self.work_orders],
            "guide": "z is the shift divided by normal day-to-day noise. |z| above about 6 on recent days is unusual; "
                     "a slow leak shows as a 14-day drift. Negative = pressure dropped (leak-like).",
        }

    def night_flow_check(self, start: str, end: str, baseline_days: int = 28) -> dict:
        """Minimum night flow (02:00-04:00 net inflow, m3/h) in a window vs the preceding baseline.
        A sustained rise while customers sleep is the classic sign of a new leak."""
        s, e = _day(start), self._clip(end)
        m = self.mnf[:_day(self.as_of)]
        base = m[(m.index >= s - pd.Timedelta(days=baseline_days)) & (m.index < s)]
        win = m[(m.index >= s) & (m.index <= e)]
        if win.empty:
            return {"error": "no data in window (dates must be on or before as_of)"}
        b = float(base.median()) if len(base) >= 7 else float(win.iloc[:7].median())
        return {
            "baseline_m3_per_h": round(b, 1),
            "window_mean_m3_per_h": round(float(win.mean()), 1),
            "change_m3_per_h": round(float(win.mean()) - b, 1),
            "weekly_means": {str(k.date()): round(float(v), 1) for k, v in win.resample("7D").mean().items()},
        }

    def pressure_residuals(self, start: str, end: str, compare_start: str | None = None,
                           compare_end: str | None = None) -> dict:
        """Mean night-time pressure residual per sensor in [start, end] minus a comparison window
        (default: the acknowledged baseline). Residual = measured minus what the other sensors predict."""
        win = self._window(start, end)
        if win.empty:
            return {"error": "no data in window (dates must be on or before as_of)"}
        if compare_start:
            ref = self._window(compare_start, compare_end or compare_start).mean()
            ref_name = f"{compare_start} to {compare_end}"
        else:
            ref, ref_name = self.baseline, self.baseline_set_on
        shift = win.mean() - ref
        z = shift / (self.sigma / math.sqrt(len(win)))
        order = z.sort_values().index
        return {
            "window": f"{win.index[0].date()} to {win.index[-1].date()} ({len(win)} days)",
            "compared_with": ref_name,
            "sensors": [{"sensor": s, "shift_m": round(float(shift[s]), 3), "z": round(float(z[s]), 1)} for s in order],
        }

    def find_changepoints(self, sensor: str, start: str, end: str) -> dict:
        """When did a series shift? sensor = a pressure sensor id (e.g. n229) or 'night_flow'.
        Returns the single most likely change date and the level before and after it."""
        if sensor == "night_flow":
            s = self.mnf[_day(start):self._clip(end)]
            unit = "m3/h"
        elif sensor in self.D.columns:
            s = self._window(start, end)[sensor]
            unit = "m"
        else:
            return {"error": f"unknown sensor {sensor}"}
        s = s.dropna()
        if len(s) < 6:
            return {"error": "need at least 6 days"}
        x = s.values
        best, best_k = None, None
        for k in range(3, len(x) - 2):
            a, b = x[:k], x[k:]
            cost = ((a - a.mean()) ** 2).sum() + ((b - b.mean()) ** 2).sum()
            if best is None or cost < best:
                best, best_k = cost, k
        before, after = float(x[:best_k].mean()), float(x[best_k:].mean())
        noise = float(np.std(np.diff(x))) / math.sqrt(2) or 1e-6
        return {"sensor": sensor, "unit": unit, "change_date": str(s.index[best_k].date()),
                "level_before": round(before, 3), "level_after": round(after, 3),
                "change": round(after - before, 3), "change_in_noise_units": round((after - before) / noise, 1)}

    def localise_leak(self, after_start: str, after_end: str, before_start: str | None = None,
                      before_end: str | None = None) -> dict:
        """Which pipes best explain the pressure change between a 'before' window (default: the
        acknowledged baseline) and an 'after' window? Matches the change against simulated leaks at
        every junction of the network model. fit = share of the change explained (0-1)."""
        after = self._window(after_start, after_end)
        if after.empty:
            return {"error": "no data in window (dates must be on or before as_of)"}
        before = self._window(before_start, before_end).mean() if before_start else self.baseline
        delta = after.mean() - before
        cands = candidate_pipes(delta, top=5)
        spread = max(c["distance_from_best_m"] for c in cands) if cands else None
        return {"candidates": cands, "spread_of_top5_m": spread,
                "note": "fit above 0.8 with a tight spread (under ~300 m) is a confident location. "
                        "est_leak_m3_per_h is a rough size from the model."}

    def network_context(self, pipe: str) -> dict:
        """Facts about a pipe: size, length, ends, nearest pressure sensors, open work orders nearby."""
        try:
            link = h.model().get_link(pipe)
        except KeyError:
            return {"error": f"unknown pipe {pipe}"}
        a, b = link.start_node_name, link.end_node_name
        dists = sorted(((min(h.node_distance(a, s), h.node_distance(b, s)), s) for s in self.D.columns))[:3]
        near = [w["id"] for w in self.work_orders if h.pipe_distance(pipe, w["pipe"]) <= 500]
        return {"pipe": pipe, "diameter_mm": round(float(getattr(link, "diameter", 0)) * 1000),
                "length_m": round(float(getattr(link, "length", 0))), "ends": [a, b],
                "nearest_sensors": [{"sensor": s, "distance_m": round(d)} for d, s in dists],
                "open_work_orders_within_500m": near}

    def list_work_orders(self) -> dict:
        """Work orders already issued (do not re-issue for the same leak)."""
        return {"work_orders": self.work_orders}

    def acknowledge_shift(self, reason: str) -> dict:
        """Accept the current pressure state as the new normal (e.g. after a repair, or a change you
        judged harmless). Future comparisons use it as the baseline."""
        self.baseline = self._recent(3)
        self.baseline_set_on = f"acknowledged on {_day(self.as_of).date()}: {reason[:120]}"
        self.acknowledgements.append({"date": str(_day(self.as_of).date()), "reason": reason})
        return {"ok": True, "baseline_set": self.baseline_set_on}

    def draft_work_order(self, pipe: str, suspected_start: str, est_leak_m3_per_h: float,
                         confidence: str, urgency: str, evidence: list[str], summary: str) -> dict:
        """Issue a work order for a field crew. Use only numbers and dates that came from tool results.
        Issuing also acknowledges the current pressure state (the leak is now known)."""
        if confidence not in CONFIDENCE or urgency not in URGENCY:
            return {"error": f"confidence must be one of {CONFIDENCE}, urgency one of {URGENCY}"}
        try:
            h.model().get_link(pipe)
        except KeyError:
            return {"error": f"unknown pipe {pipe}"}
        wo = {"id": f"WO-{self.year}-{len(self.work_orders) + 1:03d}", "pipe": pipe,
              "issued": str(_day(self.as_of).date()), "suspected_start": suspected_start,
              "est_leak_m3_per_h": est_leak_m3_per_h, "confidence": confidence, "urgency": urgency,
              "evidence": evidence, "summary": summary}
        self.work_orders.append(wo)
        self.baseline = self._recent(3)
        self.baseline_set_on = f"after {wo['id']} on {wo['issued']}"
        return {"ok": True, "work_order": wo}

    def query_scada(self, kind: str, sensors: list[str], start: str, end: str) -> dict:
        """Raw sensor readings (pressure | flow | level | demand), downsampled to about 200 points."""
        end_c = min(pd.Timestamp(end), _day(self.as_of) + pd.Timedelta(hours=23, minutes=55))
        return _query_scada(kind, sensors, start, str(end_c), year=self.year)

    # ---------- state (so separate processes, e.g. one MCP server per review, share one run) ----------
    def save_state(self, path) -> None:
        state = {"baseline": self.baseline.to_dict(), "baseline_set_on": self.baseline_set_on,
                 "work_orders": self.work_orders, "acknowledgements": self.acknowledgements, "log": self.log}
        tmp = Path(str(path) + ".tmp")
        tmp.write_text(json.dumps(state, default=str))
        tmp.replace(path)

    def load_state(self, path) -> None:
        if not Path(path).exists():
            return
        state = json.loads(Path(path).read_text())
        self.baseline = pd.Series(state["baseline"]).reindex(self.D.columns).fillna(0.0)
        self.baseline_set_on = state["baseline_set_on"]
        self.work_orders, self.acknowledgements, self.log = (state["work_orders"], state["acknowledgements"],
                                                             state["log"])

    # ---------- dispatch ----------
    TOOL_NAMES = ("system_overview", "night_flow_check", "pressure_residuals", "find_changepoints",
                  "localise_leak", "network_context", "list_work_orders", "acknowledge_shift",
                  "draft_work_order", "query_scada")

    def call(self, name: str, args: dict) -> dict:
        if name not in self.TOOL_NAMES:
            out = {"error": f"unknown tool {name}"}
        else:
            try:
                out = getattr(self, name)(**args)
            except TypeError as e:
                out = {"error": f"bad arguments: {e}"}
            except Exception as e:  # tool errors go back to the model, not up the stack
                out = {"error": f"{type(e).__name__}: {e}"}
        self.log.append({"as_of": str(_day(self.as_of).date()), "tool": name, "args": args, "result": out})
        return out


NUM = re.compile(r"-?\d+(?:\.\d+)?")


def _matches(token: str, seen: set[float]) -> bool:
    """A number written in a work order matches a tool number if it equals that number rounded to the
    same decimals (0.7 matches 0.723), or is within 2%. Absolute values count (a 'drop of 0.7 m')."""
    n = abs(float(token))
    dec = len(token.split(".")[1]) if "." in token else 0
    for m in seen:
        m = abs(m)
        if round(m, dec) == n or abs(n - m) <= 0.02 * max(m, 1e-9):
            return True
    return False


def grounding_check(work_order: dict, tool_log: list[dict]) -> dict:
    """Is every number and date in a work order traceable to a tool result logged before it?"""
    seen_nums, seen_text = set(), []
    for entry in tool_log:
        if entry["tool"] == "draft_work_order":
            continue
        txt = json.dumps(entry["result"])
        seen_text.append(txt)
        seen_nums.update(float(x) for x in NUM.findall(txt))
    blob = " ".join(seen_text)
    checks = {
        "pipe_from_tools": work_order["pipe"] in blob,
        "size_from_tools": _matches(str(work_order["est_leak_m3_per_h"]), seen_nums),
        "start_date_from_tools": str(work_order["suspected_start"])[:10] in blob,
    }
    text = " ".join(work_order.get("evidence", [])) + " " + work_order.get("summary", "")
    text = re.sub(r"\d{4}-\d{2}-\d{2}", lambda m: m.group(0) if m.group(0) in blob else "9999.123", text)
    text = re.sub(r"\b[pn]\d+\b", "", text)  # pipe and sensor ids are names, not measurements
    tokens = [t for t in NUM.findall(text)]
    ungrounded = [t for t in tokens
                  if t not in ("2018", "2019") and not (t.isdigit() and int(t) <= 31) and not _matches(t, seen_nums)]
    checks["evidence_numbers_from_tools"] = not ungrounded
    return {"grounded": all(checks.values()), "checks": checks, "ungrounded_numbers": ungrounded[:10]}
