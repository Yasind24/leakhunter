"""Rules-only baseline: the same tools in a fixed pipeline, no LLM.

Walks day by day through a year. Alarms when the 7-day mean pressure residual moves away from the
current baseline (at least one sensor beyond Z sigma, sustained for PERSIST days), localises the shift,
then absorbs it into the baseline. Shifts led by a pressure rise (a repair) are absorbed silently.
A new alarm within DEDUPE_M of an earlier, still-plausible detection is treated as the same leak growing.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import hydraulics as h
from .localise import candidate_pipes, sensor_noise

Z = 6.0
PERSIST = 3
WINDOW = 3
DEDUPE_M = 300.0
MIN_FIT = 0.8


def run(year: str, z: float = Z, persist: int = PERSIST, window: int = WINDOW,
        dedupe_m: float = DEDUPE_M, min_fit: float = MIN_FIT) -> list[dict]:
    D = h.daily_residuals(year)
    sigma = sensor_noise()[D.columns] / np.sqrt(window)
    baseline = pd.Series(0.0, index=D.columns)
    streak = 0
    detections: list[dict] = []
    for i in range(window, len(D)):
        day = D.index[i]
        cur = D.iloc[i - window + 1:i + 1].mean()
        delta = cur - baseline
        zs = delta / sigma
        if zs.min() < -z:
            streak += 1
        else:
            streak = 0
            continue
        if streak < persist:
            continue
        streak = 0
        if zs.max() > -zs.min():
            baseline = cur  # strongest change is a pressure recovery (a repair): absorb, no alarm
            continue
        cands = candidate_pipes(delta, top=5)
        baseline = cur
        if not cands or cands[0]["fit"] < min_fit:
            continue
        best = cands[0]
        if any(h.pipe_distance(best["pipe"], d["pipe"]) <= dedupe_m for d in detections):
            continue  # same leak growing
        detections.append({"pipe": best["pipe"], "detected_at": day.isoformat(),
                           "est_leak_m3_per_h": best["est_leak_m3_per_h"], "fit": best["fit"],
                           "candidates": [c["pipe"] for c in cands]})
    return detections
