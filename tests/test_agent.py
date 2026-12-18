"""Agent loop, clock and grounding tests. No API calls: a fake client plays the model.

Needs the generated 2018 SCADA data (scripts/generate_all.sh); skipped otherwise.
"""
import json
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from leakhunter.data import SCADA_DIR

pytestmark = pytest.mark.skipif(not (SCADA_DIR / "2018" / "pressures_m.parquet").exists(),
                                reason="needs generated 2018 data")


def _usage():
    return NS(input_tokens=100, output_tokens=20, cache_read_input_tokens=0, cache_creation_input_tokens=0)


class FakeClient:
    """Scripted model: overview -> localise -> work order -> verdict."""

    def __init__(self):
        self.turn = 0
        self.messages = NS(create=self.create)
        self.beta = NS(messages=NS(create=self.create))

    def create(self, **kw):
        self.turn += 1
        if self.turn == 1:
            return NS(stop_reason="tool_use", usage=_usage(),
                      content=[NS(type="tool_use", id="t1", name="system_overview", input={})])
        if self.turn == 2:
            return NS(stop_reason="tool_use", usage=_usage(),
                      content=[NS(type="tool_use", id="t2", name="localise_leak",
                                  input={"after_start": "2018-03-06", "after_end": "2018-03-09"})])
        if self.turn == 3:
            loc = json.loads(kw["messages"][-1]["content"][0]["content"])
            best = loc["candidates"][0]
            return NS(stop_reason="tool_use", usage=_usage(),
                      content=[NS(type="tool_use", id="t3", name="draft_work_order",
                                  input={"pipe": best["pipe"], "suspected_start": "2018-03-09",
                                         "est_leak_m3_per_h": best["est_leak_m3_per_h"], "confidence": "high",
                                         "urgency": "immediate", "evidence": ["localise_leak fit high"],
                                         "summary": "Burst."})])
        return NS(stop_reason="end_turn", usage=_usage(), content=[NS(type="text", text="Issued one work order.")])


def test_review_loop_issues_grounded_work_order():
    from leakhunter.agent import Agent
    from leakhunter.toolbox import Toolbox, grounding_check
    box = Toolbox(year="2018", as_of=pd.Timestamp("2018-03-09"))
    agent = Agent(model="claude-haiku-5-5", client=FakeClient())
    r = agent.review(box, "test")
    assert r["verdict"] == "Issued one work order."
    assert len(r["work_orders"]) == 1
    assert r["work_orders"][0]["pipe"] == "p673"  # the real March 2018 burst
    g = grounding_check(r["work_orders"][0], box.log)
    assert g["grounded"], g
    assert agent.usage.requests == 4


def test_tools_never_see_the_future():
    from leakhunter.toolbox import Toolbox
    box = Toolbox(year="2018", as_of=pd.Timestamp("2018-03-09"))
    r = box.pressure_residuals("2018-03-01", "2018-12-31")
    assert r["window"].startswith("2018-03-01 to 2018-03-09")
    assert "error" in box.localise_leak("2018-04-01", "2018-04-10")


def test_grounding_catches_invented_numbers():
    from leakhunter.toolbox import grounding_check
    log = [{"tool": "x", "result": {"a": -0.723, "d": "2018-03-05", "pipe": "p673", "est": 32.4}}]
    ok = dict(pipe="p673", suspected_start="2018-03-05", est_leak_m3_per_h=32.4,
              evidence=["n229 dropped 0.7 m"], summary="Burst on p673.")
    assert grounding_check(ok, log)["grounded"]
    bad = dict(ok, evidence=["night flow up 55 m3/h"])
    assert grounding_check(bad, log)["ungrounded_numbers"] == ["55"]
    assert not grounding_check(dict(ok, est_leak_m3_per_h=40), log)["grounded"]


def test_state_survives_between_toolboxes(tmp_path):
    """run_claude_code.py runs one MCP server per review; work orders and baseline must carry over."""
    from leakhunter.toolbox import Toolbox
    state = tmp_path / "state.json"
    a = Toolbox(year="2018", as_of=pd.Timestamp("2018-03-09"))
    a.call("acknowledge_shift", {"reason": "test"})
    a.call("draft_work_order", {"pipe": "p673", "suspected_start": "2018-03-09", "est_leak_m3_per_h": 1.0,
                                "confidence": "low", "urgency": "routine", "evidence": ["x"], "summary": "y"})
    a.save_state(state)
    b = Toolbox(year="2018", as_of=pd.Timestamp("2018-03-10"))
    b.load_state(state)
    assert [w["pipe"] for w in b.work_orders] == ["p673"]
    assert b.call("list_work_orders", {})["work_orders"][0]["id"] == "WO-2018-001"
    assert (b.baseline - a.baseline).abs().max() < 1e-12
    assert len(b.log) == len(a.log) + 1
