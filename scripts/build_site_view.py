"""Data for the campus overview: actual hourly national solar/wind (proxy for a PPA portfolio shape)
and a 7-day forecast of the same shape from weather forecasts.

    python scripts/build_site_view.py
Writes public/data/site_view.json. Runs hourly in GitHub Actions after update_live.py.
Forecast values are normalised national output (mean 1) after an isotonic calibration stored in data/reference/site_shape.json,\nwhich also holds the validation by lead time.
"""
import json
import os
import sys
from datetime import datetime

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from gridstress.sources import energy_charts, open_meteo  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
TZ = "Europe/Madrid"
SOLAR_PTS = ["badajoz", "sevilla", "madrid", "albacete"]
WIND_PTS = ["albacete", "zaragoza", "burgos", "coruna"]


def actuals(now):
    start = (now.normalize() - pd.Timedelta(days=45)).strftime("%Y-%m-%d")
    raw = None
    try:
        raw = energy_charts.fetch(start, now.strftime("%Y-%m-%d"))
        raw = raw[raw["Solar"].notna()]
    except Exception as e:  # fall back to the repo history (15-min CSVs written by update_live.py)
        print("Energy-Charts failed:", type(e).__name__, "- using data/history")
    if raw is None or raw.empty:
        parts = []
        hist = os.path.join(ROOT, "data", "history")
        for f in sorted(os.listdir(hist)):
            parts.append(pd.read_csv(os.path.join(hist, f), index_col=0))
        h = pd.concat(parts)
        h.index = pd.to_datetime(h.index, utc=True).tz_convert(TZ)
        h = h[~h.index.duplicated(keep="last")]
        out = pd.DataFrame({"s": h["solar_gw"], "w": h["wind_gw"]}).resample("h").mean().dropna()
    else:
        wcols = [c for c in raw.columns if c.startswith("Wind")]
        out = pd.DataFrame({"s": raw["Solar"].resample("h").mean() / 1000,
                            "w": raw[wcols].sum(axis=1).resample("h").mean() / 1000}).dropna()
    return out


def forecast_idx(now):
    w = open_meteo.forecast(days=9)[open_meteo.weather_columns()]
    s = w[[f"rad_{p}" for p in SOLAR_PTS]].mean(axis=1) / 1000
    wi = (w[[f"wind_{p}" for p in WIND_PTS]].clip(0, 45) ** 3).mean(axis=1) / 45 ** 3
    f = pd.DataFrame({"s_idx": s, "w_idx": wi})
    f = f[(f.index >= now.floor("h")) & (f.index < now.floor("h") + pd.Timedelta(days=7))]
    return f


def main():
    now = pd.Timestamp.now(tz=TZ)
    ref = json.load(open(os.path.join(ROOT, "data", "reference", "site_shape.json")))
    a = actuals(now)
    f = forecast_idx(now)
    # map raw weather indices to normalised national output (long-run mean = 1)
    for col, kind in (("s_idx", "solar"), ("w_idx", "wind")):
        f[col] = np.interp(f[col], ref["maps"][kind]["x"], ref["maps"][kind]["y"])
    out = {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "means": ref["means"],
        "quality": ref["by_lead"],
        "validation": ref["validation"],
        "note": ref["note"],
        "actual": [{"t": t.isoformat(), "s": round(float(r["s"]), 3), "w": round(float(r["w"]), 3)} for t, r in a.iterrows()],
        "forecast": [{"t": t.isoformat(), "s": round(float(r["s_idx"]), 4), "w": round(float(r["w_idx"]), 4)} for t, r in f.iterrows()],
    }
    with open(os.path.join(ROOT, "public", "data", "site_view.json"), "w") as fh:
        json.dump(out, fh, separators=(",", ":"))
    print("site_view:", len(out["actual"]), "actual hours,", len(out["forecast"]), "forecast hours, last actual", a.index.max())


if __name__ == "__main__":
    main()
