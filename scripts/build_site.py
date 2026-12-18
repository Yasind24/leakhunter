"""Build docs/data/*.json for the GitHub Pages site (docs/index.html).

  python scripts/build_site.py

Reads the L-Town model and the scored results in reports/. For each year it uses the best agent run:
2018 = the tuned API run (v2), 2019 = the frozen agent via Claude Code. Leak truth comes from each results
file's per_leak table (written by evaluate.py), so this script never reads data/locked/.
"""
from __future__ import annotations

import json
from pathlib import Path

from leakhunter import hydraulics as h
from leakhunter.data import ROOT

OUT = ROOT / "docs" / "data"
AGENT_RUNS = {"2018": ["results_2018_agent_v2_opus-5-5_medium.json"],
              "2019": ["results_2019_agent_claude-code-opus_claude-code-default.json"]}
METRICS = ["leaks", "found", "recall", "false_alarms", "precision", "duplicates", "median_days_to_detect",
           "median_location_error_m", "water_lost_m3", "water_saved_m3", "water_saved_pct"]


def network() -> dict:
    wn = h.model()
    nodes = {n: [round(c, 1) for c in wn.get_node(n).coordinates] for n in wn.node_name_list}
    links = []
    for name in wn.link_name_list:
        l = wn.get_link(name)
        links.append([name, l.start_node_name, l.end_node_name,
                      round(getattr(l, "diameter", 0) * 1000), l.link_type])
    return {"nodes": nodes, "links": links, "sensors": h.sensors(),
            "flow_sensors": ["PUMP_1", "p227", "p235"], "reservoirs": wn.reservoir_name_list,
            "tanks": wn.tank_name_list}


def system(res: dict, kind: str) -> dict:
    out = {"kind": kind, **{k: res.get(k) for k in METRICS},
           "per_leak": res["per_leak"],
           "detections": [{k: d.get(k) for k in ("pipe", "detected_at", "id", "outcome", "nearest_active_leak",
                                                  "distance_m", "fit", "est_leak_m3_per_h", "confidence")}
                          for d in res["detections"]]}
    if kind == "agent":
        out |= {"model": res.get("model"), "effort": res.get("effort"), "reviews": res.get("reviews"),
                "grounded_work_orders": res.get("grounded_work_orders"), "cost_usd": res.get("cost_usd"),
                "notional_cost_usd": res.get("notional_cost_usd"), "minutes": res.get("minutes"),
                "work_orders": res.get("work_orders", []),
                "acknowledgements": res.get("acknowledgements", []),
                "review_log": [{k: r.get(k) for k in ("date", "trigger", "verdict", "work_orders")}
                               for r in res.get("review_log", [])]}
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "network.json").write_text(json.dumps(network(), separators=(",", ":")))
    years = {}
    for year, names in AGENT_RUNS.items():
        rules = ROOT / "reports" / f"results_{year}_rules.json"
        agent = next((ROOT / "reports" / n for n in names if (ROOT / "reports" / n).exists()), None)
        if not rules.exists() or agent is None:
            print(f"{year}: results missing, skipped")
            continue
        r, a = json.loads(rules.read_text()), json.loads(agent.read_text())
        years[year] = {"rules": system(r, "rules"), "agent": system(a, "agent"),
                       "held_out": year == "2019"}
        print(f"{year}: rules {r['found']}/{r['leaks']}, agent {a['found']}/{a['leaks']}")
    (OUT / "results.json").write_text(json.dumps(years, separators=(",", ":"), default=str))
    print("wrote", OUT)


if __name__ == "__main__":
    main()
