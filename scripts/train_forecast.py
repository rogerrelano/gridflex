"""Train and test the 1-7 day Grid Stress Score forecast.

    python scripts/train_forecast.py
Steps:
1. Hourly scores 2024 -> yesterday (Energy-Charts, same data as the reference year).
2. Past weather forecasts for the same hours, 1..7 days ahead (Open-Meteo Previous Runs).
3. Train on hours before TEST_START, test on the last 12+ months. Compare with baselines.
4. Re-train on everything and save models/forecast.joblib for the daily forecast.
Writes public/data/forecast_eval.json (test results for the dashboard and slides).
"""
import json
import os
import sys

import joblib
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from gridstress import features, forecast, score  # noqa: E402
from gridstress.sources import energy_charts, open_meteo  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
CACHE = os.path.join(ROOT, ".cache")
START = "2024-01-01"
TEST_START = "2025-11-01"
FOLDS = ["2025-11-01", "2026-02-01", "2026-05-01", "2026-08-01"]  # rolling test quarters
STRESSED = 70


def grid_history(end):
    os.makedirs(CACHE, exist_ok=True)
    ref = score.load_reference(os.path.join(ROOT, "data", "reference", "thresholds.json"))
    parts = []
    for y in range(int(START[:4]), int(end[:4]) + 1):
        e = f"{y}-12-31" if y < int(end[:4]) else end
        path = os.path.join(CACHE, f"grid_{y}_{e}.pkl")
        if os.path.exists(path):
            raw = pd.read_pickle(path)
        else:
            raw = energy_charts.fetch(f"{y}-01-01", e)
            raw.to_pickle(path)
        raw = raw[raw["Solar"].notna() & raw["Load"].notna()]
        parts.append(forecast.hourly_scores(score.score(features.build(raw), ref)))
        print(f"  grid {y}: {len(parts[-1])} hours")
    h = pd.concat(parts)
    return h[~h.index.duplicated()].sort_index()


def load_extras(start, end, refresh=False):
    """Installed solar/wind (monthly) + available nuclear (hourly, incl. plan ahead) from ESIOS."""
    from gridstress.sources import esios
    path = os.path.join(CACHE, f"extras_{start}_{end}.pkl")
    if os.path.exists(path) and not refresh:
        return pd.read_pickle(path)
    cap = esios.installed_capacity(start, end)
    nuc = esios.nuclear_available(start, end)
    idx = nuc.index.union(cap.index)
    ex = pd.concat([cap.reindex(idx).ffill(), nuc.reindex(idx)], axis=1).ffill().bfill()
    ex = ex[~ex.index.duplicated()]
    ex.to_pickle(path)
    return ex


def dataset(hist, past, extra=None, use_extras=True):
    X = forecast.build_rows(hist, {k: forecast.weather_for_lead(past, k) for k in open_meteo.LEADS},
                            extra=extra, use_extras=use_extras)
    y = pd.concat([hist[forecast.TARGETS + ["score"]].reindex(X.index[X["lead"] == k]) for k in open_meteo.LEADS])
    y.index = X.index
    ok = y["score"].notna().values
    return X[ok], y[ok]


def _detect(actual, pred):
    a, p = actual >= STRESSED, pred >= STRESSED
    tp = int((a & p).sum())
    prec = tp / max(int(p.sum()), 1)
    rec = tp / max(int(a.sum()), 1)
    return {"precision": round(prec, 3), "recall": round(rec, 3),
            "f1": round(2 * prec * rec / max(prec + rec, 1e-9), 3)}


def _day_rank(actual, pred, index):
    """How well the forecast orders the hours inside each target day (Spearman, mean over days).
    This is what the scheduler needs: pick the best hours."""
    df = pd.DataFrame({"a": actual, "p": pred}, index=index)
    corr = df.groupby(df.index.date).apply(lambda g: g["a"].rank().corr(g["p"].rank()) if len(g) > 12 else np.nan)
    return round(float(corr.mean()), 3)


def evaluate(X, y, pred):
    rows = []
    for k in open_meteo.LEADS:
        m = (X["lead"] == k).values
        a = y["score"].values[m]
        cands = {
            "model": pred["score"].values[m],
            "same_as_today": np.maximum(X["surplus_score_yday"].values[m], X["shortage_score_yday"].values[m]),
            "last_7_days": np.maximum(X["surplus_score_7d_samehour"].values[m], X["shortage_score_7d_samehour"].values[m]),
        }
        row = {"lead_days": k, "hours": int(m.sum()), "actual_stressed_pct": round(float((a >= STRESSED).mean() * 100), 1)}
        if "alarm" in pred:
            row["alarm"] = _detect(a, pred["alarm"].values[m] * 100)
        for name, p in cands.items():
            ok = ~np.isnan(p)
            row[name] = {"mae": round(float(np.abs(a[ok] - p[ok]).mean()), 2),
                         "stressed": _detect(a[ok], p[ok]),
                         "within_day_rank": _day_rank(a[ok], p[ok], X.index[m][ok])}
        rows.append(row)
    return rows


def main():
    tz = "Europe/Madrid"
    yesterday = (pd.Timestamp.now(tz=tz) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    print("Grid history...")
    hist = grid_history(yesterday)
    print("Past weather forecasts (slow the first time, then cached)...")
    past = open_meteo.past_forecasts(START, yesterday)
    print("Installed capacity + nuclear availability (ESIOS)...")
    extra = load_extras(START, yesterday)
    X, y = dataset(hist, past, extra=extra)
    cols = list(X.columns)
    print(f"Rows: {len(X)}  features: {len(cols)}")

    # Rolling test: for each quarter, train on everything before it, test on it.
    parts, test = [], np.zeros(len(X), dtype=bool)
    end_ts = pd.Timestamp(yesterday, tz=tz) + pd.Timedelta(days=1)
    for i, fs in enumerate(FOLDS):
        f_start = pd.Timestamp(fs, tz=tz)
        f_end = pd.Timestamp(FOLDS[i + 1], tz=tz) if i + 1 < len(FOLDS) else end_ts
        tr = X.index < f_start
        te = (X.index >= f_start) & (X.index < f_end)
        m = forecast.fit_all(X[tr], y[tr], X.index[tr] >= f_start - pd.Timedelta(days=92))
        p = forecast.predict(m, X[te])
        p["_pos"] = np.flatnonzero(te)  # keep row positions: the index repeats across leads
        parts.append(p)
        test |= te
        print(f"  fold {fs}: tested {int(te.sum())} rows", flush=True)
    pred = pd.concat(parts).sort_values("_pos")
    Xt, yt = X.iloc[pred["_pos"].values], y.iloc[pred["_pos"].values]
    # keep the out-of-sample predictions for the data center simulation
    pd.DataFrame({"lead": Xt["lead"].values, "surplus_pred": pred["surplus_score"].values,
                  "shortage_pred": pred["shortage_score"].values, "score_pred": pred["score"].values},
                 index=Xt.index).to_pickle(os.path.join(CACHE, "rolling_preds.pkl"))
    results = evaluate(Xt, yt, pred)
    for r in results:
        print(r["lead_days"], "MAE model", r["model"]["mae"], "| today", r["same_as_today"]["mae"],
              "| 7d", r["last_7_days"]["mae"], "| F1 alarm", r["alarm"]["f1"], "today",
              r["same_as_today"]["stressed"]["f1"], "7d", r["last_7_days"]["stressed"]["f1"],
              "| rank", r["model"]["within_day_rank"], r["last_7_days"]["within_day_rank"])

    final = forecast.fit_all(X, y, X.index >= end_ts - pd.Timedelta(days=92))
    os.makedirs(os.path.join(ROOT, "models"), exist_ok=True)
    joblib.dump({"models": final, "columns": cols, "trained_until": yesterday},
                os.path.join(ROOT, "models", "forecast.joblib"), compress=3)

    out = {"train": {"start": START, "end": FOLDS[0], "rows": int((X.index < pd.Timestamp(FOLDS[0], tz=tz)).sum())},
           "test": {"start": FOLDS[0], "end": yesterday, "rows": int(test.sum()), "method": "rolling, retrained every quarter"},
           "stressed_threshold": STRESSED, "by_lead": results,
           "inputs": {"score_models": final["reg_cols"], "alarm_model": final["alarm_cols"]},
           "note": "Test on hours the model never saw. Weather = forecasts really issued k days before."}
    with open(os.path.join(ROOT, "public", "data", "forecast_eval.json"), "w") as f:
        json.dump(out, f, indent=1)
    print("Saved models/forecast.joblib and public/data/forecast_eval.json")


if __name__ == "__main__":
    main()
