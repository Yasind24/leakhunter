"""LeakHunter agent: Claude reviews the network with the toolbox and issues work orders.

Two modes, like a real non-revenue water team:
- reactive: a cheap deterministic alarm (a pressure sensor more than ALARM_Z sigma off the acknowledged
  baseline for 3 days running) wakes the agent the same day;
- proactive: a weekly sweep every Sunday looks for slow, quiet leaks below the alarm level.

The loop is a manual Messages API tool loop so the harness controls the clock, logs every tool call
for the grounding check, and caps turns per review.
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field

import anthropic
import pandas as pd

from .toolbox import Toolbox

DEFAULT_MODEL = "claude-opus-5-5"
MAX_TURNS = 14
ALARM_Z = 6.0

# USD per million tokens (input, output, cache read, cache write 5m). Used for the cost report only.
PRICES = {
    "claude-opus-5-5": (4.0, 20.0, 0.20, 5.0),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10, 2.5),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
}
SERVER_FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}

SYSTEM = """You are LeakHunter, a non-revenue water analyst for L-Town's water utility.
You review sensor data with your tools and decide whether to send a field crew to a pipe.

How the network is instrumented: two reservoir inlets (flow), one tank, 33 pressure sensors.
Your evidence comes from three tools that summarise those sensors:
- night flow (02:00-04:00 net inflow): a sustained rise while customers sleep means water is escaping somewhere;
- pressure residuals: each sensor compared with what the other sensors predict. A leak pulls nearby sensors down
  (negative shift). A repair or valve change pushes them back up;
- localise_leak: matches a pressure change against simulated leaks at every junction and ranks pipes.

How to work a review:
1. Call system_overview first.
2. If nothing stands out (no recent |z| above about 6, no 14-day drift beyond about -8, no night-flow rise),
   say so in one line and stop. Quiet weeks are the norm.
3. If something stands out, find when it started (find_changepoints), check it against night flow, and localise it
   with an 'after' window that starts after the change. Always pass an explicit 'before' window too: the
   3-7 days just before the change, after any earlier repair or step. The default baseline can be weeks old
   and still contain a repaired or ongoing leak, which drags the location towards the old site.
   Check network_context and open work orders so you
   do not send a crew twice for the same leak (a slow leak keeps drifting after its work order).
   If the top pipe is at or near an earlier work order whose leak has since been repaired, or the top-5 spread
   is over about 300 m, re-localise with a cleaner before window before deciding where to send the crew.
4. Issue a work order only when the evidence is coherent: a clear pressure drop, a localisation with good fit
   (above about 0.8), and ideally a night-flow rise. Otherwise either acknowledge the shift with a reason
   (repairs, harmless changes) or leave it and watch it next week.
5. In a work order, use only numbers and dates that appear in tool results. Never invent figures.
   Evidence = 2-4 short bullet strings, each citing a tool result. Summary = one plain sentence a crew lead understands.

A false alarm costs a crew a day of digging. A missed leak loses water every hour. Balance the two.
End each review with a one-line verdict."""


def tool_schemas() -> list[dict]:
    s, n = {"type": "string"}, {"type": "number"}
    date = {"type": "string", "description": "YYYY-MM-DD, on or before today"}

    def tool(name, desc, props, req):
        return {"name": name, "description": desc,
                "input_schema": {"type": "object", "properties": props, "required": req, "additionalProperties": False}}

    return [
        tool("system_overview", Toolbox.system_overview.__doc__, {}, []),
        tool("night_flow_check", Toolbox.night_flow_check.__doc__,
             {"start": date, "end": date, "baseline_days": {"type": "integer"}}, ["start", "end"]),
        tool("pressure_residuals", Toolbox.pressure_residuals.__doc__,
             {"start": date, "end": date, "compare_start": date, "compare_end": date}, ["start", "end"]),
        tool("find_changepoints", Toolbox.find_changepoints.__doc__,
             {"sensor": s, "start": date, "end": date}, ["sensor", "start", "end"]),
        tool("localise_leak", Toolbox.localise_leak.__doc__,
             {"after_start": date, "after_end": date, "before_start": date, "before_end": date},
             ["after_start", "after_end"]),
        tool("network_context", Toolbox.network_context.__doc__, {"pipe": s}, ["pipe"]),
        tool("list_work_orders", Toolbox.list_work_orders.__doc__, {}, []),
        tool("acknowledge_shift", Toolbox.acknowledge_shift.__doc__, {"reason": s}, ["reason"]),
        tool("draft_work_order", Toolbox.draft_work_order.__doc__,
             {"pipe": s, "suspected_start": date, "est_leak_m3_per_h": n,
              "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
              "urgency": {"type": "string", "enum": ["routine", "this_week", "immediate"]},
              "evidence": {"type": "array", "items": s}, "summary": s},
             ["pipe", "suspected_start", "est_leak_m3_per_h", "confidence", "urgency", "evidence", "summary"]),
        tool("query_scada", Toolbox.query_scada.__doc__,
             {"kind": {"type": "string", "enum": ["pressure", "flow", "level", "demand"]},
              "sensors": {"type": "array", "items": s}, "start": date, "end": date},
             ["kind", "sensors", "start", "end"]),
    ]


@dataclass
class Usage:
    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0
    requests: int = 0

    def add(self, u):
        self.input += u.input_tokens or 0
        self.output += u.output_tokens or 0
        self.cache_read += getattr(u, "cache_read_input_tokens", 0) or 0
        self.cache_write += getattr(u, "cache_creation_input_tokens", 0) or 0
        self.requests += 1

    def cost(self, model: str) -> float:
        pi, po, pr, pw = PRICES.get(model, PRICES[DEFAULT_MODEL])
        return (self.input * pi + self.output * po + self.cache_read * pr + self.cache_write * pw) / 1e6


@dataclass
class Agent:
    model: str = DEFAULT_MODEL
    effort: str = "medium"
    client: anthropic.Anthropic = field(default_factory=anthropic.Anthropic)
    usage: Usage = field(default_factory=Usage)
    transcripts: list = field(default_factory=list)

    def _create(self, messages):
        kwargs = dict(model=self.model, max_tokens=16000, system=SYSTEM, tools=tool_schemas(),
                      messages=messages, output_config={"effort": self.effort},
                      cache_control={"type": "ephemeral"})
        if self.model in SERVER_FALLBACK_MODELS:
            return self.client.beta.messages.create(betas=["server-side-fallback-2026-07-01"],
                                                    fallbacks="default", **kwargs)
        return self.client.messages.create(**kwargs)

    def review(self, box: Toolbox, trigger: str) -> dict:
        """One review session at box.as_of. Returns the verdict text and the work orders it issued."""
        before = len(box.work_orders)
        messages = [{"role": "user", "content":
                     f"Today is {box.as_of.date()}. Trigger: {trigger}. Review the network and act."}]
        verdict = ""
        for _ in range(MAX_TURNS):
            resp = self._create(messages)
            self.usage.add(resp.usage)
            messages.append({"role": "assistant", "content": resp.content})
            if resp.stop_reason == "refusal":
                verdict = "(review declined by the model)"
                break
            calls = [b for b in resp.content if b.type == "tool_use"]
            if not calls:
                verdict = " ".join(b.text for b in resp.content if b.type == "text").strip()
                break
            results = []
            for c in calls:
                out = box.call(c.name, c.input if isinstance(c.input, dict) else json.loads(c.input))
                results.append({"type": "tool_result", "tool_use_id": c.id, "content": json.dumps(out),
                                "is_error": "error" in out})
            messages.append({"role": "user", "content": results})
        else:
            verdict = "(turn limit reached)"
        issued = box.work_orders[before:]
        self.transcripts.append({"date": str(box.as_of.date()), "trigger": trigger, "verdict": verdict,
                                 "work_orders": [w["id"] for w in issued]})
        return {"verdict": verdict, "work_orders": issued}


def alarm_today(box: Toolbox, streak: dict) -> bool:
    """Deterministic reactive trigger: any sensor beyond ALARM_Z for 3 days running (either sign)."""
    cur = box._recent(3)
    z = (cur - box.baseline) / (box.sigma / math.sqrt(3))
    hot = float(z.abs().max()) > ALARM_Z
    streak["n"] = streak.get("n", 0) + 1 if hot else 0
    if streak["n"] >= 3:
        streak["n"] = 0
        return True
    return False


def run_year(year: str, model: str = DEFAULT_MODEL, effort: str = "medium", start: str | None = None,
             end: str | None = None, sweep_weekday: int = 6, budget_usd: float | None = None,
             progress=print) -> dict:
    """Replay a year day by day: reactive reviews on alarms, proactive sweeps weekly."""
    box = Toolbox(year=year)
    agent = Agent(model=model, effort=effort)
    days = box.D.index
    days = days[(days >= pd.Timestamp(start or days[7])) & (days <= pd.Timestamp(end or days[-1]))]
    streak: dict = {}
    skipped: list[str] = []
    t0 = time.time()
    for day in days:
        box.as_of = day
        trigger = None
        if alarm_today(box, streak):
            trigger = "reactive alarm: a pressure sensor has been more than 6 sigma off baseline for 3 days"
        elif day.weekday() == sweep_weekday:
            trigger = "proactive weekly sweep"
        if trigger and budget_usd is not None and agent.usage.cost(model) >= budget_usd:
            skipped.append(str(day.date()))  # budget spent: keep replaying alarms, but no more model calls
            continue
        if trigger:
            r = agent.review(box, trigger)
            progress(f"{day.date()} {trigger.split(':')[0]:<22} -> {len(r['work_orders'])} WO | {r['verdict'][:110]}")
    return {"year": year, "model": model, "effort": effort, "work_orders": box.work_orders,
            "acknowledgements": box.acknowledgements, "reviews": agent.transcripts, "tool_log": box.log,
            "usage": agent.usage.__dict__, "cost_usd": round(agent.usage.cost(model), 2),
            "minutes": round((time.time() - t0) / 60, 1), "budget_usd": budget_usd,
            "skipped_reviews": skipped}
