#!/usr/bin/env bash
# Regenerate both years. 2018 = development year; 2019 = held-out exam (answers go to data/locked/).
set -euo pipefail
cd "$(dirname "$0")/.."
python3 scripts/generate_scada.py --config data/raw/config_2018.yalm --inp data/raw/L-TOWN_v2_Real.inp \
  --out data/scada/2018 --answers data/answers/2018_leaks.csv
python3 scripts/generate_scada.py --config data/locked/config_2019.yalm --inp data/raw/L-TOWN_v2_Real.inp \
  --out data/scada/2019 --answers data/locked/2019_leaks.csv
