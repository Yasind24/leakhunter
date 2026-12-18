"""Regenerate BattLeDIM SCADA data for one year with WNTR.

Clean-room port of the logic in KIOS-Research/BattLeDIM's dataset_generator.py
(EUPL-1.2): same network, same leak configs, same sensor set, rewritten for
current WNTR and Parquet output.

Usage:
  python scripts/generate_scada.py --config <dataset_configuration_*.yalm> \
      --inp data/raw/L-TOWN_v2_Real.inp --out data/scada/2018 --answers data/answers/2018_leaks.csv
  add --days 7 for a quick smoke test.
"""
from __future__ import annotations

import argparse
import math
import time
from pathlib import Path

import numpy as np
import pandas as pd
import wntr
import yaml

STEP_S = 300  # 5-minute SCADA interval
CD = 0.75  # discharge coefficient used by BattLeDIM


def parse_leaks(cfg: dict) -> pd.DataFrame:
    rows = []
    for line in cfg["leakages"][1:]:
        pipe, start, end, diam, kind, peak = [x.strip() for x in line.split(",")]
        rows.append(dict(pipe=pipe, start=pd.Timestamp(start), end=pd.Timestamp(end),
                         diameter_m=float(diam), kind=kind, peak=pd.Timestamp(peak)))
    return pd.DataFrame(rows)


def build_model(inp: Path, leaks: pd.DataFrame, stamps: pd.DatetimeIndex):
    wn = wntr.network.WaterNetworkModel(str(inp))
    wn.options.hydraulic.demand_model = "PDD"
    for _, j in wn.junctions():
        j.required_pressure = 25
        j.minimum_pressure = 0
    n = len(stamps)
    wn.options.time.duration = (n - 1) * STEP_S
    leak_nodes = {}
    abrupt = []  # (node_name, area, start_step, end_step)
    for i, lk in leaks.iterrows():
        st = stamps.get_indexer([lk.start])[0]
        et = stamps.get_indexer([lk.end])[0]
        if st < 0:
            continue  # leak starts after the simulated window (smoke tests)
        et = n - 1 if et < 0 else et
        node_name = f"{lk["pipe"]}_leaknode"
        wn = wntr.morph.split_pipe(wn, lk["pipe"], f"{lk["pipe"]}_Bleak", node_name)
        node = wn.get_node(node_name)
        area = math.pi * (lk.diameter_m / 2) ** 2
        if lk.kind == "incipient":
            # Leak grows linearly in diameter from start to peak, then holds.
            pt = stamps.get_indexer([lk.peak])[0]
            pt = n - 1 if pt < 0 else pt
            k = CD * math.sqrt(2 / 1000) * 990.27  # BattLeDIM's emitter-style constant
            mult = np.zeros(n)
            ramp_len = max(pt - st, 1)
            d = np.linspace(lk.diameter_m / ramp_len, lk.diameter_m, ramp_len)
            mult[st:st + ramp_len] = k * math.pi * (d / 2) ** 2
            mult[st + ramp_len:et + 1] = k * area
            wn.add_pattern(node_name, mult.tolist())
            node.demand_timeseries_list[0].base_value = 1
            node.demand_timeseries_list[0].pattern_name = node_name
            node.required_pressure = 100
            node.minimum_pressure = 0
            leak_nodes[node_name] = "demand"
        else:
            # Abrupt leaks are added per chunk (see simulate_chunked), with chunk-relative times.
            abrupt.append((node_name, area, st, et + 1))
            leak_nodes[node_name] = "leak_demand"
    return wn, leak_nodes, abrupt


def simulate_chunked(wn, abrupt, n_steps: int, chunk_steps: int, fields: dict) -> dict:
    """Simulate n_steps in chunks to bound memory.

    Each chunk gets the slice of every demand pattern for its window, abrupt leaks with
    chunk-relative start/end, and the tank level + pump status where the previous chunk ended.
    fields: {"node": {"pressure": [...], "demand": [...], "leak_demand": [...]}, "link": {"flowrate": [...]}}
    Returns {(table, field): DataFrame indexed by absolute step}.
    """
    full = {name: np.asarray(pat.multipliers, dtype=float) for name, pat in wn.patterns.items()}
    tank = wn.get_node("T1")
    pump = wn.get_link("PUMP_1")
    out = {}
    s0 = 0
    while s0 < n_steps:
        n = min(chunk_steps, n_steps - s0)
        idx = (np.arange(n + 1) + s0)
        for name, mult in full.items():
            wn.get_pattern(name).multipliers = mult[idx % len(mult)].tolist()
        for node_name, area, st, et in abrupt:
            node = wn.get_node(node_name)
            node.remove_leak(wn)
            a, b = max(st - s0, 0), min(et - s0, n + 1)
            if a < b:
                node.add_leak(wn, discharge_coeff=CD, area=area, start_time=a * STEP_S,
                              end_time=None if et - s0 > n else b * STEP_S)
        wn.options.time.duration = n * STEP_S
        wn.reset_initial_values()
        res = wntr.sim.WNTRSimulator(wn).run_sim()
        for table, names in fields.items():
            src = getattr(res, table)
            for field, cols in names.items():
                f = src[field][[c for c in cols if c in src[field].columns]].iloc[:n].copy()
                f.index = np.arange(s0, s0 + n)
                out.setdefault((table, field), []).append(f)
        tank.init_level = float(res.node["pressure"]["T1"].iloc[n])
        pump.initial_status = res.link["status"]["PUMP_1"].iloc[n]
        s0 += n
        print(f"  steps {s0}/{n_steps}", flush=True)
    return {k: pd.concat(v) for k, v in out.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--inp", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--answers", required=True, help="where to write the leak answer key")
    ap.add_argument("--days", type=int, default=None)
    ap.add_argument("--chunk-days", type=int, default=7)
    a = ap.parse_args()

    cfg = yaml.safe_load(Path(a.config).read_text())
    start = pd.Timestamp(cfg["times"]["StartTime"])
    end = pd.Timestamp(cfg["times"]["EndTime"])
    if a.days:
        end = start + pd.Timedelta(days=a.days) - pd.Timedelta(seconds=STEP_S)
    stamps = pd.date_range(start, end, freq=f"{STEP_S}s")
    leaks = parse_leaks(cfg)

    t0 = time.time()
    wn, leak_nodes, abrupt = build_model(Path(a.inp), leaks, stamps)
    n = len(stamps)
    print(f"model built: {n} steps, {len(leak_nodes)} active leaks", flush=True)
    sensors = lambda key: [str(x) for x in cfg[key]]
    fields = {
        "node": {"pressure": sensors("pressure_sensors") + sensors("level_sensors"),
                 "demand": sensors("amrs") + [k for k, v in leak_nodes.items() if v == "demand"],
                 "leak_demand": [k for k, v in leak_nodes.items() if v == "leak_demand"]},
        "link": {"flowrate": sensors("flow_sensors")},
    }
    r = simulate_chunked(wn, abrupt, n, a.chunk_days * 288, fields)
    print(f"simulated in {time.time() - t0:.0f}s", flush=True)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    def frame(df, cols, scale):
        f = df[cols] * scale
        f.index = stamps
        f.index.name = "timestamp"
        return f.round(2)

    frame(r[("node", "pressure")], sensors("pressure_sensors"), 1).to_parquet(out / "pressures_m.parquet")
    frame(r[("node", "demand")], sensors("amrs"), 3600 * 1000).to_parquet(out / "demands_l_per_h.parquet")
    frame(r[("link", "flowrate")], sensors("flow_sensors"), 3600).to_parquet(out / "flows_m3_per_h.parquet")
    frame(r[("node", "pressure")], sensors("level_sensors"), 1).to_parquet(out / "levels_m.parquet")

    # Answer key: config rows plus simulated leak outflow summary.
    ans = leaks.copy()
    flows = []
    for _, lk in ans.iterrows():
        name = f"{lk["pipe"]}_leaknode"
        if name in leak_nodes:
            s = r[("node", leak_nodes[name])][name] * 3600
            flows.append((round(float(s.max()), 2), round(float(s.sum() * STEP_S / 3600), 1)))
        else:
            flows.append((None, None))
    ans["peak_m3_per_h"], ans["total_m3"] = zip(*flows)
    Path(a.answers).parent.mkdir(parents=True, exist_ok=True)
    ans.to_csv(a.answers, index=False)
    print(f"done in {time.time() - t0:.0f}s -> {out}", flush=True)


if __name__ == "__main__":
    main()
