"""Which inputs make the forecast better? Rolling test over the last 12 months.

    python scripts/compare_features.py
For each test quarter, train on everything before it (expanding window), test on the quarter.
Variants:
  A  weather + calendar + past scores (current model)
  B  A + post-blackout flag + installed solar/wind + expected solar/wind GW
  C  B + available nuclear power (planned outages)
Writes public/data/feature_comparison.json.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import train_forecast as tf  # noqa: E402
from gridstress import forecast  # noqa: E402
from gridstress.sources import open_meteo  # noqa: E402

TZ = "Europe/Madrid"
FOLDS = ["2025-11-01", "2026-02-01", "2026-05-01", "2026-08-01"]
NUC = "nuclear_avail_gw"
B_COLS = ["post_blackout", "solar_cap_gw", "wind_cap_gw", "exp_solar_gw", "exp_wind_gw"]


def run(X, y, cols, end):
    preds = []
    for i, fs in enumerate(FOLDS):
        f_start = pd.Timestamp(fs, tz=TZ)
        f_end = pd.Timestamp(FOLDS[i + 1], tz=TZ) if i + 1 < len(FOLDS) else pd.Timestamp(end, tz=TZ) + pd.Timedelta(days=1)
        tr = X.index < f_start
        te = (X.index >= f_start) & (X.index < f_end)
        valid = X.index[tr] >= f_start - pd.Timedelta(days=92)
        m = forecast.fit(X.loc[tr, cols], y[tr])
        m["alarm"], m["alarm_threshold"] = forecast.fit_alarm(X.loc[tr, cols], y[tr], valid)
        p = forecast.predict(m, X.loc[te, cols])
        p["lead"] = X.loc[te, "lead"].values
        p["actual"] = y.loc[te, "score"].values
        preds.append(p)
        print(f"    fold {fs}: {te.sum()} rows", flush=True)
    return pd.concat(preds)


def metrics(p):
    out = {}
    for k in [1, 3, 5, 7, "all"]:
        q = p if k == "all" else p[p["lead"] == k]
        a = q["actual"].values
        out[str(k)] = {"mae": round(float(np.abs(a - q["score"].values).mean()), 2),
                       "alarm": tf._detect(a, q["alarm"].values * 100),
                       "within_day_rank": tf._day_rank(a, q["score"].values, q.index)}
    return out


def main():
    end = (pd.Timestamp.now(tz=TZ) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    hist = tf.grid_history(end)
    past = open_meteo.past_forecasts(tf.START, end)
    extra = tf.load_extras(tf.START, end)
    X, y = tf.dataset(hist, past, extra=extra, use_extras=True)
    base = [c for c in X.columns if c not in B_COLS + [NUC]]
    variants = {"A_current": base,
                "B_capacity_blackout": base + B_COLS,
                "C_plus_nuclear": base + B_COLS + [NUC],
                "D_expected_gw_only": base + ["exp_solar_gw", "exp_wind_gw"],
                "E_nuclear_only": base + [NUC],
                "F_blackout_flag_only": base + ["post_blackout"]}
    only = os.environ.get("VARIANTS")
    if only:
        variants = {k: v for k, v in variants.items() if k[0] in only}
    results = {}
    for name, cols in variants.items():
        print(name, len(cols), "features", flush=True)
        results[name] = metrics(run(X, y, cols, end))
        r = results[name]
        print("  ", {k: (v["mae"], v["alarm"]["f1"], v["within_day_rank"]) for k, v in r.items()}, flush=True)
    with open(os.path.join(tf.ROOT, "public", "data", "feature_comparison.json"), "w") as f:
        json.dump({"folds": FOLDS, "end": end, "variants": {k: len(v) for k, v in variants.items()},
                   "results": results}, f, indent=1)


if __name__ == "__main__":
    main()
