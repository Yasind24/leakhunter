"""Watch the agent work one case: the March 2018 burst on pipe p673 (development year).

  python scripts/demo.py                      # Claude Opus 5.5, one reactive review on 9 Mar 2018
  python scripts/demo.py --date 2018-05-20    # another day
Costs a few cents. Needs `ant auth login` or ANTHROPIC_API_KEY.
"""
import argparse
import json

import pandas as pd

from leakhunter.agent import Agent
from leakhunter.toolbox import Toolbox, grounding_check

ap = argparse.ArgumentParser()
ap.add_argument("--date", default="2018-03-09")
ap.add_argument("--model", default="claude-opus-5-5")
ap.add_argument("--effort", default="medium")
a = ap.parse_args()

box = Toolbox(year=a.date[:4], as_of=pd.Timestamp(a.date))
agent = Agent(model=a.model, effort=a.effort)
r = agent.review(box, "reactive alarm: a pressure sensor has been more than 6 sigma off baseline for 3 days")

for e in box.log:
    print(f"\n> {e['tool']}({json.dumps(e['args'])})")
    print("  " + json.dumps(e["result"])[:400])
print("\nVERDICT:", r["verdict"])
for w in r["work_orders"]:
    print("\nWORK ORDER", json.dumps(w, indent=1))
    print("grounding:", grounding_check(w, box.log))
print(f"\ncost ${agent.usage.cost(a.model):.3f}, {agent.usage.requests} requests")
