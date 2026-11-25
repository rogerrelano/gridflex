"""Forecast the Grid Stress Score for the next 7 days (run every evening).

    python scripts/forecast_live.py
Needs models/forecast.joblib (from scripts/train_forecast.py).
Writes public/data/forecast.json for the dashboard.
"""
import json
import os
import sys
from datetime import datetime

import joblib
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from gridstress import features, forecast, score  # noqa: E402
from gridstress.sources import energy_charts, open_meteo  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
TZ = "Europe/Madrid"
STRESSED, BUSY = 70, 40


def main():
    bundle = joblib.load(os.path.join(ROOT, "models", "forecast.joblib"))
    ref = score.load_reference(os.path.join(ROOT, "data", "reference", "thresholds.json"))
    now = pd.Timestamp.now(tz=TZ)
    today = now.normalize()

    # score history, last 15 days (same source as training)
    raw = energy_charts.fetch((today - pd.Timedelta(days=15)).strftime("%Y-%m-%d"), today.strftime("%Y-%m-%d"))
    raw = raw[raw["Solar"].notna() & raw["Load"].notna()]
    hist = forecast.hourly_scores(score.score(features.build(raw), ref))

    w = open_meteo.forecast(days=9)[open_meteo.weather_columns()]
    from gridstress.sources import esios
    cap = esios.installed_capacity((today - pd.Timedelta(days=95)).strftime("%Y-%m-%d"), today.strftime("%Y-%m-%d"))
    nuc = esios.nuclear_available((today - pd.Timedelta(days=2)).strftime("%Y-%m-%d"),
                                  (today + pd.Timedelta(days=9)).strftime("%Y-%m-%d"))
    try:
        fcr = esios.ree_forecasts((today - pd.Timedelta(days=1)).strftime("%Y-%m-%d"), (today + pd.Timedelta(days=9)).strftime("%Y-%m-%d"))
    except Exception as e:  # model still works without them (NaN)
        print("REE forecasts unavailable:", type(e).__name__)
        fcr = pd.DataFrame(columns=["dem_fc_mw", "wind_fc_mw"], dtype=float)
    idx = w.index.union(nuc.index).union(cap.index).union(fcr.index)
    extra = pd.concat([cap.reindex(idx).ffill(), nuc.reindex(idx), fcr.reindex(idx)], axis=1)
    extra[["solar_cap_gw", "wind_cap_gw", "nuclear_avail_gw"]] = extra[["solar_cap_gw", "wind_cap_gw", "nuclear_avail_gw"]].ffill().bfill()
    extra = extra[~extra.index.duplicated()]
    by_lead = {}
    for k in open_meteo.LEADS:
        day = today + pd.Timedelta(days=k)
        by_lead[k] = w[(w.index >= day) & (w.index < day + pd.Timedelta(days=1))]
    X = forecast.build_rows(hist, by_lead, extra=extra)[bundle["columns"]]
    p = forecast.predict(bundle["models"], X)
    p["lead"] = X["lead"].values
    p["level"] = np.select([p["score"] >= STRESSED, p["score"] >= BUSY], ["stressed", "busy"], "calm")
    p.loc[p["alarm"] & (p["level"] != "stressed"), "level"] = "stressed?"

    hourly = [{"t": t.isoformat(), "lead": int(r["lead"]), "score": round(float(r["score"]), 1),
               "surplus": round(float(r["surplus_score"]), 1), "shortage": round(float(r["shortage_score"]), 1),
               "kind": r["kind"], "level": r["level"], "p_stressed": round(float(r["p_stressed"]), 2)}
              for t, r in p.iterrows()]
    daily = []
    for d, g in p.groupby(p.index.date):
        best = g.assign(want=g["surplus_score"] - g["shortage_score"]).sort_values("want", ascending=False)
        daily.append({
            "date": d.isoformat(),
            "lead": int(g["lead"].iloc[0]),
            "max_score": round(float(g["score"].max()), 1),
            "alarm_hours": int(g["alarm"].sum()),
            "max_p_stressed": round(float(g["p_stressed"].max()), 2),
            "surplus_stressed_hours": int(((g["level"] == "stressed") & (g["kind"] == "surplus")).sum()),
            "shortage_stressed_hours": int(((g["level"] == "stressed") & (g["kind"] == "shortage")).sum()),
            "best_hours_to_run": sorted(int(t.hour) for t in best.index[:6]),
            "hours_to_avoid": sorted(int(t.hour) for t in g.index[g["shortage_score"] >= STRESSED]),
        })
    out = {"issued_at": datetime.utcnow().isoformat() + "Z", "model_trained_until": bundle["trained_until"],
           "daily": daily, "hourly": hourly,
           "source": "Model: gradient boosting on ESIOS/Energy-Charts history + Open-Meteo weather forecasts"}
    with open(os.path.join(ROOT, "public", "data", "forecast.json"), "w") as f:
        json.dump(out, f)
    for d in daily:
        print(d["date"], "max", d["max_score"], "alarm h", d["alarm_hours"], "p", d["max_p_stressed"],
              "best", d["best_hours_to_run"], "avoid", d["hours_to_avoid"])


if __name__ == "__main__":
    main()
