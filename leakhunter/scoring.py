"""Score leak detections against an answer key.

A detection is a true positive when it lands on a leak that is running at the detection time and the
reported pipe is within MATCH_RADIUS_M of the leaking pipe along the network. Each true leak can be
matched once; extra hits on the same leak count as duplicates (not false alarms, not credit).

Water saved follows the BattLeDIM idea: water that would not have leaked had the leak been fixed at
detection time. Leak flow is approximated from the answer key: constant for abrupt bursts, growing with
area (time squared) up to the peak for slowly growing leaks.
"""
from __future__ import annotations

import pandas as pd

from .hydraulics import pipe_distance

MATCH_RADIUS_M = 300.0


def leak_flow(lk: pd.Series, t: pd.Timestamp) -> float:
    if t < lk.start or t > lk.end:
        return 0.0
    if lk.kind == "abrupt" or lk.peak <= lk.start:
        return float(lk.peak_m3_per_h)
    if t >= lk.peak:
        return float(lk.peak_m3_per_h)
    frac = (t - lk.start) / (lk.peak - lk.start)
    return float(lk.peak_m3_per_h) * frac**2


def leak_volume(lk: pd.Series, t0: pd.Timestamp, t1: pd.Timestamp) -> float:
    t0, t1 = max(t0, lk.start), min(t1, lk.end)
    if t1 <= t0:
        return 0.0
    hours = pd.date_range(t0, t1, freq="1h")
    return float(sum(leak_flow(lk, t) for t in hours))


def load_truth(path) -> pd.DataFrame:
    return pd.read_csv(path, parse_dates=["start", "end", "peak"])


def score(detections: list[dict], truth: pd.DataFrame, radius_m: float = MATCH_RADIUS_M) -> dict:
    """detections: [{"pipe": "p123", "detected_at": "2019-03-01", ...}]"""
    truth = truth.reset_index(drop=True)
    year_end = truth.end.max()
    matched: dict[int, dict] = {}
    rows = []
    for d in sorted(detections, key=lambda d: pd.Timestamp(d["detected_at"])):
        t = pd.Timestamp(d["detected_at"])
        active = truth[(truth.start <= t) & (truth.end >= t)]
        best, best_dist = None, float("inf")
        for i, lk in active.iterrows():
            dist = pipe_distance(d["pipe"], lk["pipe"])
            if dist < best_dist:
                best, best_dist = i, dist
        if best is not None and best_dist <= radius_m:
            if best in matched:
                outcome = "duplicate"
            else:
                outcome = "true_positive"
                matched[best] = {"detected_at": t, "distance_m": best_dist, "pipe": d["pipe"], "id": d.get("id")}
        else:
            outcome = "false_alarm"
        rows.append({**d, "outcome": outcome,
                     "nearest_active_leak": truth.loc[best, "pipe"] if best is not None else None,
                     "distance_m": round(best_dist, 0) if best is not None else None})
    total_lost = sum(leak_volume(lk, lk.start, year_end) for _, lk in truth.iterrows())
    saved = sum(leak_volume(truth.loc[i], m["detected_at"], year_end) for i, m in matched.items())
    tp = len(matched)
    fa = sum(r["outcome"] == "false_alarm" for r in rows)
    per_leak = []
    for i, lk in truth.iterrows():
        m = matched.get(i)
        per_leak.append({"pipe": lk["pipe"], "kind": lk["kind"], "start": lk.start.date().isoformat(),
                         "found": m is not None,
                         "days_to_detect": round((m["detected_at"] - lk.start).total_seconds() / 86400, 1) if m else None,
                         "distance_m": round(m["distance_m"]) if m else None,
                         "end": lk.end.date().isoformat(),
                         "peak_m3_per_h": float(lk["peak_m3_per_h"]) if "peak_m3_per_h" in lk else None,
                         "total_m3": float(lk["total_m3"]) if "total_m3" in lk else None,
                         "detected_pipe": m["pipe"] if m else None, "detection_id": m.get("id") if m else None})
    found = [p for p in per_leak if p["found"]]
    return {
        "leaks": len(truth),
        "found": tp,
        "recall": round(tp / len(truth), 3) if len(truth) else 0.0,
        "false_alarms": fa,
        "precision": round(tp / (tp + fa), 3) if tp + fa else 0.0,
        "duplicates": sum(r["outcome"] == "duplicate" for r in rows),
        "median_days_to_detect": round(float(pd.Series([p["days_to_detect"] for p in found]).median()), 1) if found else None,
        "median_location_error_m": round(float(pd.Series([p["distance_m"] for p in found]).median())) if found else None,
        "water_lost_m3": round(total_lost),
        "water_saved_m3": round(saved),
        "water_saved_pct": round(100 * saved / total_lost, 1) if total_lost else 0.0,
        "per_leak": per_leak,
        "detections": rows,
    }
