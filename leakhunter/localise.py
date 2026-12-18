"""Leak localisation by matching a residual shift against simulated leak signatures."""
from __future__ import annotations

from functools import lru_cache

import numpy as np
import pandas as pd

from . import hydraulics as h

NOISE_FLOOR_M = 0.01  # below 1 cm, model error dominates sensor noise


@lru_cache(maxsize=1)
def sensor_noise() -> pd.Series:
    """Robust day-to-day noise of each sensor's daily residual (from the 2018 development year)."""
    D = h.daily_residuals("2018")
    mad = (D.diff() - D.diff().median()).abs().median()
    return (1.4826 * mad / np.sqrt(2)).clip(lower=NOISE_FLOOR_M)


def rank_junctions(delta: pd.Series, top: int = 10) -> pd.DataFrame:
    """Rank junctions by how well a leak there explains the residual shift `delta` (sensor -> metres)."""
    sig = h.residual_signatures()
    w = 1 / sensor_noise()[sig.columns].values  # weight quiet sensors more
    X = sig.values * w
    d = delta[sig.columns].values * w
    a = np.clip((X @ d) / np.maximum((X * X).sum(1), 1e-12), 0, None)
    err = ((d[None, :] - a[:, None] * X) ** 2).sum(1)
    fit = 1 - err / max(float(d @ d), 1e-12)
    r = pd.DataFrame({"fit": fit, "est_leak_m3_per_h": a * h.LEAK_TEST_M3H}, index=sig.index)
    return r.sort_values("fit", ascending=False).head(top)


def candidate_pipes(delta: pd.Series, top: int = 5) -> list[dict]:
    """Top candidate pipes (pipes touching the best-fitting junctions), with fit and spread."""
    ranked = rank_junctions(delta, top=top * 3)
    best = ranked.index[0]
    out, seen = [], set()
    for node, row in ranked.iterrows():
        for p in h.pipes_at(node):
            if p in seen or not p.startswith("p"):
                continue
            seen.add(p)
            out.append({"pipe": p, "junction": node, "fit": round(float(row.fit), 3),
                        "est_leak_m3_per_h": round(float(row.est_leak_m3_per_h), 1),
                        "distance_from_best_m": round(h.node_distance(best, node))})
            break
        if len(out) >= top:
            break
    return out
