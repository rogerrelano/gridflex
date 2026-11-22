"""Fetch the latest grid data, score it and write files for the dashboard.

Runs every hour in GitHub Actions. Also works locally:
    python scripts/update_live.py
Writes:
    public/data/latest.json   current score + advice
    public/data/last7d.json   last 7 days, 15-min series
    data/history/YYYY-MM.csv  growing history (one file per month)
"""
import json
import os
import sys
from datetime import datetime, timedelta

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from gridstress import features, score  # noqa: E402
from gridstress.sources import energy_charts, esios  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
TZ = "Europe/Madrid"
COLS = ["score", "surplus_score", "shortage_score", "kind", "level", "top_driver", "advice",
        "solar_gw", "wind_gw", "load_gw", "nuclear_gw", "gas_gw", "sync_gw", "inverter_share",
        "export_gw", "import_gw", "price"]


def _clean(v):
    if isinstance(v, float) and v != v:
        return None
    return v


def main():
    now = pd.Timestamp.now(tz=TZ)
    ref = score.load_reference(os.path.join(ROOT, "data", "reference", "thresholds.json"))

    raw, source = None, None
    if esios.available():
        try:
            raw = esios.fetch_grid((now - timedelta(days=7)).floor("D").isoformat(), now.isoformat())
            source = "ESIOS, Red Eléctrica (real time, 5 min)"
        except Exception as e:  # fall back to Energy-Charts
            print(f"ESIOS failed ({type(e).__name__}), using Energy-Charts")
    if raw is None or raw.empty:
        raw = energy_charts.fetch((now - timedelta(days=7)).strftime("%Y-%m-%d"), now.strftime("%Y-%m-%d"))
        raw = raw[raw["Solar"].notna() & raw["Load"].notna()]
        source = "Energy-Charts.info, Fraunhofer ISE (CC BY 4.0)"

    # latest = newest 5-min (or 15-min) slot; series + history on a 15-min grid
    latest_row = score.score(features.build(raw.iloc[-3:]), ref)[COLS].round(3).iloc[-1]
    raw15 = raw.resample("15min").mean().dropna(subset=["Load", "Solar"])
    scored = score.score(features.build(raw15), ref)[COLS].round(3)

    last_t = latest_row.name
    latest = {k: _clean(v) for k, v in latest_row.to_dict().items()}
    latest["time"] = last_t.isoformat()
    latest["updated_at"] = datetime.utcnow().isoformat() + "Z"
    latest["source"] = source

    os.makedirs(os.path.join(ROOT, "public", "data"), exist_ok=True)
    with open(os.path.join(ROOT, "public", "data", "latest.json"), "w") as f:
        json.dump(latest, f, indent=1)
    series = [{"t": t.isoformat(), **{c: _clean(v) for c, v in row.items()}}
              for t, row in scored.drop(columns=["advice"]).iterrows()]
    with open(os.path.join(ROOT, "public", "data", "last7d.json"), "w") as f:
        json.dump(series, f)

    # append to monthly history, no duplicates
    hist_dir = os.path.join(ROOT, "data", "history")
    os.makedirs(hist_dir, exist_ok=True)
    for month, part in scored.groupby(scored.index.strftime("%Y-%m")):
        path = os.path.join(hist_dir, f"{month}.csv")
        if os.path.exists(path):
            old = pd.read_csv(path, index_col=0)
            old.index = pd.to_datetime(old.index, utc=True).tz_convert(TZ)
            part = pd.concat([old, part])
            part = part[~part.index.duplicated(keep="last")].sort_index()
        part.to_csv(path)

    print(f"{last_t}: score {latest['score']} ({latest['level']}, {latest['kind']}) - {latest['advice']}")


if __name__ == "__main__":
    main()
