"""Hydraulic helpers on the *operator's* model of L-Town (L-TOWN_v2_Model.inp).

The model is what a utility would have: right layout, approximate roughness and demand patterns.
It never sees the "real" network used to generate the SCADA data.

- sensitivity(): pressure change at each sensor when a 20 m3/h leak is added at each junction (EPANET).
- reference_weights(): leave-one-out linear models that predict each pressure sensor from the others,
  fitted on 2018-01-01..07, a week with no leaks (from the 2018 answer key, which is development data).
- distances(): shortest path distance in metres between junctions along pipes.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd
import wntr

from .data import ROOT, SCADA_DIR

MODEL_INP = ROOT / "data" / "raw" / "L-TOWN_v2_Model.inp"
DERIVED = ROOT / "data" / "derived"
LEAK_TEST_M3H = 20.0
REFERENCE = ("2018-01-01", "2018-01-07 23:59")  # leak-free week (first 2018 leak starts 8 Jan)
NIGHT = (1, 5)  # hours used for residuals: low demand, steady hydraulics


@lru_cache(maxsize=1)
def model() -> wntr.network.WaterNetworkModel:
    return wntr.network.WaterNetworkModel(str(MODEL_INP))


@lru_cache(maxsize=1)
def sensors() -> list[str]:
    p = pd.read_parquet(SCADA_DIR / "2018" / "pressures_m.parquet")
    return list(p.columns)


def _snapshot(wn, hour: int, prefix: str) -> pd.Series:
    wn.options.time.duration = 0
    wn.options.time.pattern_start = hour * 3600
    r = wntr.sim.EpanetSimulator(wn).run_sim(file_prefix=prefix)
    return r.node["pressure"].iloc[0]


@lru_cache(maxsize=1)
def sensitivity() -> pd.DataFrame:
    """rows = junction, cols = sensor, value = pressure change (m) for a 20 m3/h leak at that junction, 3 AM."""
    f = DERIVED / "sensitivity.parquet"
    if f.exists():
        return pd.read_parquet(f)
    DERIVED.mkdir(parents=True, exist_ok=True)
    wn = wntr.network.WaterNetworkModel(str(MODEL_INP))
    sens = sensors()
    base = _snapshot(wn, 3, "/tmp/lh_base")[sens]
    rows = {}
    q = LEAK_TEST_M3H / 3600
    for name, j in list(wn.junctions()):
        j.add_demand(q, None, "leaktest")
        p = _snapshot(wn, 3, "/tmp/lh_sens")[sens]
        rows[name] = (p - base).astype(float)
        del j.demand_timeseries_list[-1]
    S = pd.DataFrame(rows).T
    S.index.name = "junction"
    S.to_parquet(f)
    return S


def _night_hourly(year: str) -> pd.DataFrame:
    p = pd.read_parquet(SCADA_DIR / year / "pressures_m.parquet")
    h = p.resample("1h").mean()
    return h[(h.index.hour >= NIGHT[0]) & (h.index.hour < NIGHT[1])]


@lru_cache(maxsize=1)
def reference_weights() -> dict:
    """Per sensor: ridge weights predicting it from all other sensors (night hours, reference week)."""
    f = DERIVED / "reference_weights.json"
    if f.exists():
        return json.loads(f.read_text())
    DERIVED.mkdir(parents=True, exist_ok=True)
    ref = _night_hourly("2018")[REFERENCE[0]:REFERENCE[1]]
    out = {}
    for s in ref.columns:
        others = [c for c in ref.columns if c != s]
        X = np.c_[ref[others].values, np.ones(len(ref))]
        w = np.linalg.solve(X.T @ X + 1.0 * np.eye(X.shape[1]), X.T @ ref[s].values)
        out[s] = {"others": others, "w": w.tolist()}
    f.write_text(json.dumps(out))
    return out


def residualise(frame: pd.DataFrame) -> pd.DataFrame:
    """Apply the leave-one-out models: residual = measured - predicted-from-other-sensors."""
    W = reference_weights()
    res = {}
    for s, m in W.items():
        w = np.asarray(m["w"])
        res[s] = frame[s].values - (np.c_[frame[m["others"]].values, np.ones(len(frame))] @ w)
    return pd.DataFrame(res, index=frame.index)


@lru_cache(maxsize=2)
def daily_residuals(year: str) -> pd.DataFrame:
    """Daily mean night-time residual per sensor (m). A leak pushes nearby sensors negative."""
    return residualise(_night_hourly(year)).resample("1D").mean()


@lru_cache(maxsize=1)
def residual_signatures() -> pd.DataFrame:
    """Sensitivity matrix pushed through the same leave-one-out models (no intercept)."""
    S = sensitivity()
    W = reference_weights()
    out = {}
    for s, m in W.items():
        w = np.asarray(m["w"][:-1])
        out[s] = S[s].values - S[m["others"]].values @ w
    return pd.DataFrame(out, index=S.index)


@lru_cache(maxsize=1)
def graph() -> nx.Graph:
    wn = model()
    G = nx.Graph()
    for name, link in wn.links():
        length = getattr(link, "length", 1.0) or 1.0
        G.add_edge(link.start_node_name, link.end_node_name, name=name, length=float(length))
    return G


def node_distance(a: str, b: str) -> float:
    try:
        return float(nx.shortest_path_length(graph(), a, b, weight="length"))
    except nx.NetworkXNoPath:
        return float("inf")


def pipe_nodes(pipe: str) -> tuple[str, str]:
    link = model().get_link(pipe)
    return link.start_node_name, link.end_node_name


def pipe_distance(pipe_a: str, pipe_b: str) -> float:
    """Network distance between two pipes: shortest node-to-node distance between their ends."""
    if pipe_a == pipe_b:
        return 0.0
    return min(node_distance(x, y) for x in pipe_nodes(pipe_a) for y in pipe_nodes(pipe_b))


def pipes_at(node: str) -> list[str]:
    G = graph()
    return [d["name"] for _, _, d in G.edges(node, data=True)]
