#!/usr/bin/env bash
# Fetch the L-Town models (Git LFS files) and leak configs from the official BattLeDIM repo.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p data/raw data/locked
BASE=https://media.githubusercontent.com/media/KIOS-Research/BattLeDIM/master
RAW=https://raw.githubusercontent.com/KIOS-Research/BattLeDIM/master
curl -fsSL -o data/raw/L-TOWN_v2_Real.inp  "$BASE/Dataset%20Generator/L-TOWN_v2_Real.inp"
curl -fsSL -o data/raw/L-TOWN_v2_Model.inp "$BASE/Dataset%20Generator/L-TOWN_v2_Model.inp"
curl -fsSL -o data/raw/config_2018.yalm "$RAW/Dataset%20Generator/dataset_configuration_historical.yalm"
# The 2019 config IS the answer key for the held-out year. Only the eval harness may read data/locked/.
curl -fsSL -o data/locked/config_2019.yalm "$RAW/Dataset%20Generator/dataset_configuration_evaluation.yalm"
echo "Fetched. Next: scripts/generate_all.sh (about 1-2 hours for both years)."
