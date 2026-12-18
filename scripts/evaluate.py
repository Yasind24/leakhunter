"""Score LeakHunter on a year.

  python scripts/evaluate.py --year 2018 --who rules
  python scripts/evaluate.py --year 2019 --who agent --model claude-opus-5-5 --effort medium
  python scripts/evaluate.py --year 2019 --who agent --run-file reports/run_2019_claude-code_opus.json

2019 is the held-out exam: this script is the only code allowed to read data/locked/.
Results go to reports/results_<year>_<who>[_<model>_<effort>].json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from leakhunter import baseline, scoring
from leakhunter.data import ROOT
from leakhunter.toolbox import grounding_check

TRUTH = {"2018": ROOT / "data/answers/2018_leaks.csv", "2019": ROOT / "data/locked/2019_leaks.csv"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", required=True, choices=sorted(TRUTH))
    ap.add_argument("--who", required=True, choices=["rules", "agent"])
    ap.add_argument("--model", default="claude-opus-5-5")
    ap.add_argument("--effort", default="medium")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--budget", type=float, help="stop calling the model once this many USD are spent")
    ap.add_argument("--run-file", help="score a saved run (e.g. from scripts/run_claude_code.py) instead of running")
    a = ap.parse_args()

    extra = {}
    if a.who == "rules":
        detections = baseline.run(a.year)
        tag = f"{a.year}_rules"
    else:
        if a.run_file:
            run = json.loads(Path(a.run_file).read_text())
            a.model, a.effort = f"{run.get('runner', 'api')}-{run['model']}", run["effort"].replace(" ", "-")
        else:
            from leakhunter.agent import run_year
            run = run_year(a.year, model=a.model, effort=a.effort, start=a.start, end=a.end, budget_usd=a.budget)
        detections = [{"pipe": w["pipe"], "detected_at": w["issued"], "id": w["id"], "confidence": w["confidence"]}
                      for w in run["work_orders"]]
        log = run["tool_log"]
        grounding = []
        for w in run["work_orders"]:
            prior = [e for e in log if e["as_of"] <= w["issued"]]
            grounding.append({"id": w["id"], **grounding_check(w, prior)})
        extra = {"cost_usd": run["cost_usd"], "usage": run["usage"], "minutes": run["minutes"],
                 "reviews": len(run["reviews"]), "budget_usd": run["budget_usd"], "skipped_reviews": run["skipped_reviews"],
                 "grounded_work_orders": sum(g["grounded"] for g in grounding), "grounding": grounding,
                 "work_orders": run["work_orders"], "review_log": run["reviews"],
                 "acknowledgements": run["acknowledgements"],
                 **({"notional_cost_usd": run["notional_cost_usd"], "errors": run["errors"]}
                    if "notional_cost_usd" in run else {})}
        tag = f"{a.year}_agent_{a.model}_{a.effort}"
        (ROOT / "reports" / f"toollog_{tag}.json").write_text(json.dumps(log, default=str))

    truth = scoring.load_truth(TRUTH[a.year])
    if a.start or a.end:
        import pandas as pd
        lo, hi = pd.Timestamp(a.start or "1900-01-01"), pd.Timestamp(a.end or "2100-01-01")
        truth = truth[(truth.start <= hi) & (truth.end >= lo)]
    result = {"year": a.year, "who": a.who, **({"model": a.model, "effort": a.effort} if a.who == "agent" else {}),
              **scoring.score(detections, truth), **extra}
    out = ROOT / "reports" / f"results_{tag}.json"
    out.write_text(json.dumps(result, indent=1, default=str))
    keys = ["leaks", "found", "false_alarms", "duplicates", "median_days_to_detect", "median_location_error_m",
            "water_saved_pct", "cost_usd", "grounded_work_orders"]
    print(json.dumps({k: result.get(k) for k in keys}, indent=1))
    print("saved", out)


if __name__ == "__main__":
    main()
