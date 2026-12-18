"""Tools tests on a tiny synthetic SCADA set (no simulation needed)."""
import importlib
import math

import numpy as np
import pandas as pd
import pytest


@pytest.fixture()
def tools(tmp_path, monkeypatch):
    days = 40
    idx = pd.date_range("2018-01-01", periods=days * 288, freq="5min", name="timestamp")
    hours = np.asarray(idx.hour + idx.minute / 60)
    base = 60 + 40 * np.sin((hours - 6) / 24 * 2 * math.pi).clip(min=0)
    leak = np.where(idx >= pd.Timestamp("2018-01-30"), 8.0, 0.0)  # +8 m3/h from day 30
    flows = pd.DataFrame({"PUMP_1": 0.0, "p227": (base + leak) / 2, "p235": (base + leak) / 2}, index=idx)
    levels = pd.DataFrame({"T1": 3.0}, index=idx)
    pres = pd.DataFrame({"n1": 30.0, "n54": 37.0}, index=idx)
    d = tmp_path / "2018"
    d.mkdir()
    flows.to_parquet(d / "flows_m3_per_h.parquet")
    levels.to_parquet(d / "levels_m.parquet")
    pres.to_parquet(d / "pressures_m.parquet")
    monkeypatch.setenv("LEAKHUNTER_SCADA_DIR", str(tmp_path))
    import leakhunter.data as data
    import leakhunter.tools as tools
    importlib.reload(data)
    data.connect.cache_clear()
    return importlib.reload(tools)


def test_query_scada_downsamples(tools):
    r = tools.query_scada("pressure", ["n1", "n54"], "2018-01-01", "2018-01-31")
    assert len(r["timestamps"]) <= tools.MAX_POINTS
    assert r["summary"]["n54"]["mean"] == 37.0


def test_query_scada_rejects_bad_kind(tools):
    assert "error" in tools.query_scada("vibes", ["n1"], "2018-01-01", "2018-01-02")


def test_night_flow_flags_new_leak(tools):
    r = tools.night_flow_check("2018-01-25", "2018-02-09")
    assert r["verdict"] == "suspicious rise"
    assert r["sustained_rise_from"] == "2018-01-30"
    assert 7 < r["excess_last_m3_per_h"] < 9


def test_night_flow_quiet_period(tools):
    r = tools.night_flow_check("2018-01-10", "2018-01-25")
    assert r["verdict"] == "within normal range"
