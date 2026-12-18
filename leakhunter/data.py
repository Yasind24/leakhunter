"""DuckDB access to the SCADA Parquet files.

Layout: data/scada/<year>/{pressures_m,flows_m3_per_h,levels_m,demands_l_per_h}.parquet
Each file is wide (timestamp + one column per sensor). We expose long views:
  readings(year, kind, sensor, ts, value)
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
SCADA_DIR = Path(os.environ.get("LEAKHUNTER_SCADA_DIR", ROOT / "data" / "scada"))

KINDS = {
    "pressure": ("pressures_m", "m"),
    "flow": ("flows_m3_per_h", "m3/h"),
    "level": ("levels_m", "m"),
    "demand": ("demands_l_per_h", "L/h"),
}

# Water enters L-Town only through these two pipes (from reservoirs R1, R2).
INLET_PIPES = ("p227", "p235")


def available_years(scada_dir: Path = SCADA_DIR) -> list[str]:
    return sorted(p.name for p in scada_dir.glob("*") if (p / "flows_m3_per_h.parquet").exists())


@lru_cache(maxsize=4)
def connect(scada_dir: str = str(SCADA_DIR)) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    parts = []
    for year in available_years(Path(scada_dir)):
        for kind, (stem, _unit) in KINDS.items():
            f = Path(scada_dir) / year / f"{stem}.parquet"
            if not f.exists():
                continue
            parts.append(
                f"""SELECT '{year}' AS year, '{kind}' AS kind, sensor, timestamp AS ts, value
                    FROM (UNPIVOT read_parquet('{f.as_posix()}') ON COLUMNS(* EXCLUDE (timestamp))
                          INTO NAME sensor VALUE value)"""
            )
    if not parts:
        raise FileNotFoundError(f"No SCADA parquet files under {scada_dir}. Run scripts/generate_all.sh")
    con.execute("CREATE TABLE readings AS " + " UNION ALL ".join(parts))
    return con
