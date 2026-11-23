"""Data center scheduler with the forecast: move AI training within a day or within a week.

    python scripts/train_forecast.py     # first: saves out-of-sample forecasts in .cache/
    python scripts/simulate_week.py
Same 500 MW data center as scripts/simulate_datacenter.py, same energy in every plan.
Plans:
  flat                 training spread evenly
  day_forecast         each evening, plan tomorrow with the 1-day forecast
  week_forecast        each Sunday evening, plan Mon-Sun with the 1-7 day forecast
  day_perfect          plan each day knowing the real outcome (upper bound)
  week_perfect         plan each week knowing the real outcome (upper bound)
Forecast plans only see forecast scores (no price forecast); costs use real prices.
Period = the forecast's test period (hours the model never trained on).
Writes public/data/scheduler_week.json.
"""
import glob
import json
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from gridstress import features, scheduler, score  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
CACHE = os.path.join(ROOT, ".cache")
DC = scheduler.DataCenter()


def actual_hourly():
    ref = score.load_reference(os.path.join(ROOT, "data", "reference", "thresholds.json"))
    parts = []
    for path in sorted(glob.glob(os.path.join(CACHE, "grid_202[5-9]_*.pkl"))):
        raw = pd.read_pickle(path)
        raw = raw[raw["Solar"].notna() & raw["Load"].notna()]
        parts.append(scheduler.hourly(score.score(features.build(raw), ref)))
    h = pd.concat(parts)
    return h[~h.index.duplicated(keep="last")].sort_index()


def fill(desire, groups, need_per_hour):
    """Put the flexible energy of each group (day or week) into its most wanted hours."""
    flex = pd.Series(0.0, index=desire.index)
    for _, d in desire.groupby(groups):
        need = need_per_hour * len(d)
        for t in d.sort_values(ascending=False).index:
            if need <= 0:
                break
            mw = min(DC.flex_max_mw, need)
            flex[t] = mw
            need -= mw
    return flex


def forecast_desire(preds, h, lead_of):
    """Wanted-ness from forecasts: surplus minus shortage; avoid predicted shortage stress."""
    p = preds.copy()
    p["want_lead"] = lead_of(p.index)
    p = p[p["lead"] == p["want_lead"]]
    p = p[~p.index.duplicated()].reindex(h.index)
    d = p["surplus_pred"] - p["shortage_pred"]
    d[p["shortage_pred"] >= DC.shortage_block] -= 1000
    return d.fillna(-500)  # no forecast -> last choice


def perfect_desire(h):
    return scheduler._desirability(h, DC)


def main():
    preds = pd.read_pickle(os.path.join(CACHE, "rolling_preds.pkl"))
    h = actual_hourly()
    start = preds.index.min().normalize() + pd.Timedelta(days=7 - preds.index.min().dayofweek)  # first Monday
    h = h[(h.index >= start) & (h.index <= preds.index.max())]
    weeks = h.index.normalize() - pd.to_timedelta(h.index.dayofweek, unit="D")
    days = h.index.normalize()
    need = DC.flex_max_mw * DC.flex_utilisation

    plans = {"flat": pd.Series(need, index=h.index)}
    plans["day_forecast"] = fill(forecast_desire(preds, h, lambda idx: [1] * len(idx)), days, need)
    plans["week_forecast"] = fill(forecast_desire(preds, h, lambda idx: list(idx.dayofweek + 1)), weeks, need)
    plans["day_perfect"] = fill(perfect_desire(h), days, need)
    plans["week_perfect"] = fill(perfect_desire(h), weeks, need)

    out = {"period": {"start": h.index[0].isoformat(), "end": h.index[-1].isoformat(), "hours": int(len(h))},
           "data_center": DC.__dict__, "plans": {}}
    base = None
    for name, flex in plans.items():
        p = h.copy()
        p["mw"] = DC.firm_mw + flex
        m = scheduler._metrics(p, "mw")
        if base is None:
            base = m
        m["saving_vs_flat_eur_m"] = round(base["cost_eur_m"] - m["cost_eur_m"], 2)
        m["saving_vs_flat_pct"] = round(1 - m["cost_eur_m"] / base["cost_eur_m"], 3)
        m["co2_saving_pct"] = round(1 - m["co2_kt"] / base["co2_kt"], 3)
        m["shortage_use_cut_pct"] = round(1 - m["gwh_in_shortage_stress"] / max(base["gwh_in_shortage_stress"], 1e-9), 3)
        out["plans"][name] = m
        print(f"{name:14s} cost €{m['cost_eur_m']:7.1f}M  saving {m['saving_vs_flat_pct']:6.1%}  "
              f"CO2 {m['co2_saving_pct']:6.1%}  renew {m['renewable_share']:.1%}  "
              f"grid-short use cut {m['shortage_use_cut_pct']:6.1%}")
    with open(os.path.join(ROOT, "public", "data", "scheduler_week.json"), "w") as f:
        json.dump(out, f, indent=1)


if __name__ == "__main__":
    main()
