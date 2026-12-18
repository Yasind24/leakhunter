"""First look: does night flow rise when the known 2018 leaks start?

Development year only. Never point this at 2019.
"""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd

from leakhunter.tools import night_flow_series

ROOT = Path(__file__).resolve().parent.parent
leaks = pd.read_csv(ROOT / "data/answers/2018_leaks.csv", parse_dates=["start", "end", "peak"])
mnf = night_flow_series("2018")
trend = mnf.rolling(7, center=True, min_periods=4).median()

fig, (ax, ax2) = plt.subplots(2, 1, figsize=(12, 7), sharex=True, gridspec_kw={"height_ratios": [3, 2]})
ax.plot(mnf.index, mnf.values, color="#9aa5b1", lw=0.8, label="daily night flow (02:00-04:00)")
ax.plot(trend.index, trend.values, color="#1f4e79", lw=2, label="7-day median")
ax.set_ylabel("net inflow, m³/h")
ax.set_title("L-Town 2018: night flow vs the 14 known leaks")
ax.legend(loc="upper left", frameon=False)
for spine in ("top", "right"):
    ax.spines[spine].set_visible(False)
    ax2.spines[spine].set_visible(False)

leaks = leaks.sort_values("start").reset_index(drop=True)
for i, lk in leaks.iterrows():
    c = "#c0392b" if lk["kind"] == "abrupt" else "#e67e22"
    ax2.plot([lk.start, lk.end], [i, i], color=c, lw=5, solid_capstyle="butt")
    ax2.text(lk.end + pd.Timedelta(days=2), i, f"{lk["pipe"]} ({lk.peak_m3_per_h:.0f} m³/h peak)", va="center", fontsize=8)
ax2.set_yticks([])
ax2.set_ylim(-1, len(leaks))
ax2.invert_yaxis()
ax2.set_title("leaks: red = abrupt burst, orange = slowly growing", fontsize=10, loc="left")
ax2.xaxis.set_major_formatter(mdates.DateFormatter("%b"))
fig.tight_layout()
out = ROOT / "reports/2018_night_flow_vs_leaks.png"
out.parent.mkdir(exist_ok=True)
fig.savefig(out, dpi=150)
print("saved", out)

# Numbers to sanity-check: night flow in the 7 days before vs 7-14 days after each abrupt leak.
rows = []
for _, lk in leaks.iterrows():
    before = mnf[(mnf.index >= lk.start - pd.Timedelta(days=8)) & (mnf.index < lk.start.normalize())].median()
    after = mnf[(mnf.index >= lk.start.normalize() + pd.Timedelta(days=7)) & (mnf.index < lk.start.normalize() + pd.Timedelta(days=14))].median()
    rows.append(dict(pipe=lk["pipe"], kind=lk["kind"], start=lk.start.date(), peak_m3h=lk.peak_m3_per_h,
                     mnf_before=round(before, 1), mnf_after=round(after, 1), change=round(after - before, 1)))
print(pd.DataFrame(rows).to_string(index=False))
