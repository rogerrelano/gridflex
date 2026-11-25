"""Train and test the 1-7 day Grid Stress Score forecast.

    python scripts/train_forecast.py                # full: rolling weekly backtest + gate + save (monthly)
    python scripts/train_forecast.py --mode weekly  # weekly: gate + save, no backtest (fast)
    python scripts/train_forecast.py --force        # save even if the gate fails
Retraining cadence: weekly. In a backtest over Nov 2025-Nov 2026 weekly retraining beat monthly
(next-day MAE 9.4 vs 9.9, stressed hours caught 46% vs 42%) and quarterly (10.0, 37%); see README.
Safety gate: before a new model replaces the live one, a copy trained without the last 28 days is
scored on them. It must produce sane predictions and an error in line with previous retrains
(models/retrain_log.csv), otherwise the old model is kept and the job fails loudly.
Steps:
1. Hourly scores 2024 -> yesterday (Energy-Charts, same data as the reference year).
2. Past weather forecasts for the same hours, 1..7 days ahead (Open-Meteo Previous Runs).
3. Train on hours before TEST_START, test on the last 12+ months. Compare with baselines.
4. Re-train on everything and save models/forecast.joblib for the daily forecast.
Writes public/data/forecast_eval.json (test results for the dashboard and slides).
"""
import argparse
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
CACHE = os.path.join(ROOT, ".cache")
START = "2024-01-01"
TEST_START = "2025-11-01"
FOLD_FREQ = "7D"     # rolling test: retrain every week, as in production
STRESSED = 70
HOLDOUT_DAYS = 28    # safety gate window
GATE_MAE_CEILING = 16.0
RETRAIN_LOG = os.path.join(ROOT, "models", "retrain_log.csv")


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
    path = os.path.join(CACHE, f"extras2_{start}_{end}.pkl")
    if os.path.exists(path) and not refresh:
        return pd.read_pickle(path)
    cap = esios.installed_capacity(start, end)
    nuc = esios.nuclear_available(start, end)
    fc = esios.ree_forecasts(start, end)
    idx = nuc.index.union(cap.index).union(fc.index)
    ex = pd.concat([cap.reindex(idx).ffill(), nuc.reindex(idx), fc.reindex(idx)], axis=1)
    ex[["solar_cap_gw", "wind_cap_gw", "nuclear_avail_gw"]] = ex[["solar_cap_gw", "wind_cap_gw", "nuclear_avail_gw"]].ffill().bfill()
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


def gate(X, y, cols, end_ts):
    """Score a candidate trained without the last HOLDOUT_DAYS on those days. Returns (ok, metrics, reasons)."""
    h0 = end_ts - pd.Timedelta(days=HOLDOUT_DAYS)
    tr, te = X.index < h0, X.index >= h0
    reasons = []
    if te.sum() < 0.8 * HOLDOUT_DAYS * 24 * len(open_meteo.LEADS):
        reasons.append(f"holdout has only {int(te.sum())} rows: data feed incomplete")
    m = forecast.fit_all(X[tr], y[tr], X.index[tr] >= h0 - pd.Timedelta(days=92))
    p = forecast.predict(m, X[te])
    a = y["score"].values[te]
    d1 = (X.loc[te, "lead"] == 1).values
    mae = float(np.abs(p["score"].values - a).mean())
    mae1 = float(np.abs(p["score"].values[d1] - a[d1]).mean())
    met = {"holdout_start": h0.strftime("%Y-%m-%d"), "holdout_rows": int(te.sum()), "mae_all_leads": round(mae, 2),
           "mae_d1": round(mae1, 2), "rank_d1": _day_rank(a[d1], p["score"].values[d1], X.index[te][d1]),
           "pred_std": round(float(p["score"].std()), 2), "actual_stressed_hours_d1": int((a[d1] >= STRESSED).sum())}
    if not np.isfinite(p["score"].values).all():
        reasons.append("non-finite predictions")
    if met["pred_std"] < 2:
        reasons.append(f"predictions nearly constant (std {met['pred_std']})")
    if mae1 > GATE_MAE_CEILING:
        reasons.append(f"next-day error {mae1:.1f} above ceiling {GATE_MAE_CEILING}")
    if os.path.exists(RETRAIN_LOG):
        prev = pd.read_csv(RETRAIN_LOG)
        prev = prev[prev["status"] == "saved"]["mae_d1"].tail(8)
        if len(prev) >= 3:
            limit = max(1.25 * prev.median(), prev.median() + 3)
            met["gate_limit_d1"] = round(float(limit), 2)
            if mae1 > limit:
                reasons.append(f"next-day error {mae1:.1f} vs usual {prev.median():.1f} (limit {limit:.1f})")
    return not reasons, met, reasons


def log_retrain(mode, trained_until, met, status, reasons):
    row = pd.DataFrame([{"run_at": datetime.utcnow().strftime("%Y-%m-%dT%H:%MZ"), "mode": mode,
                         "trained_until": trained_until, "status": status, **met, "reasons": "; ".join(reasons)}])
    if os.path.exists(RETRAIN_LOG):
        row = pd.concat([pd.read_csv(RETRAIN_LOG), row])
    os.makedirs(os.path.dirname(RETRAIN_LOG), exist_ok=True)
    row.to_csv(RETRAIN_LOG, index=False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["full", "weekly"], default="full")
    ap.add_argument("--force", action="store_true", help="save the model even if the safety gate fails")
    args = ap.parse_args()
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
    end_ts = pd.Timestamp(yesterday, tz=tz) + pd.Timedelta(days=1)
    print(f"Rows: {len(X)}  features: {len(cols)}")

    eval_path = os.path.join(ROOT, "public", "data", "forecast_eval.json")
    out = json.load(open(eval_path)) if os.path.exists(eval_path) else {}
    if args.mode == "full":
        # Rolling test: every week, train on everything before it and forecast that week.
        folds = list(pd.date_range(pd.Timestamp(TEST_START, tz=tz), end_ts, freq=FOLD_FREQ))
        parts, test = [], np.zeros(len(X), dtype=bool)
        for i, f_start in enumerate(folds):
            f_end = folds[i + 1] if i + 1 < len(folds) else end_ts
            tr = X.index < f_start
            te = (X.index >= f_start) & (X.index < f_end)
            if not te.any():
                continue
            m = forecast.fit_all(X[tr], y[tr], X.index[tr] >= f_start - pd.Timedelta(days=92))
            p = forecast.predict(m, X[te])
            p["_pos"] = np.flatnonzero(te)  # keep row positions: the index repeats across leads
            parts.append(p)
            test |= te
            print(f"  fold {f_start:%Y-%m-%d}: tested {int(te.sum())} rows", flush=True)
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
        out.update({"train": {"start": START, "end": TEST_START, "rows": int((X.index < pd.Timestamp(TEST_START, tz=tz)).sum())},
                    "test": {"start": TEST_START, "end": yesterday, "rows": int(test.sum()), "method": "rolling, retrained every week"},
                    "stressed_threshold": STRESSED, "by_lead": results,
                    "note": "Test on hours the model never saw. Weather = forecasts really issued k days before."})

    print(f"Safety gate on the last {HOLDOUT_DAYS} days...")
    ok, met, reasons = gate(X, y, cols, end_ts)
    print("  ", met, "OK" if ok else f"FAILED: {reasons}")
    if not ok and not args.force:
        log_retrain(args.mode, yesterday, met, "rejected", reasons)
        print("Gate failed: keeping the current model. Use --force to override after checking the data.")
        sys.exit(2)

    final = forecast.fit_all(X, y, X.index >= end_ts - pd.Timedelta(days=92))
    os.makedirs(os.path.join(ROOT, "models"), exist_ok=True)
    joblib.dump({"models": final, "columns": cols, "trained_until": yesterday},
                os.path.join(ROOT, "models", "forecast.joblib"), compress=3)
    log_retrain(args.mode, yesterday, met, "saved" if ok else "forced", reasons)

    out["inputs"] = {"score_models": final["reg_cols"], "alarm_model": final["alarm_cols"]}
    out["latest_retrain"] = {"mode": args.mode, "trained_until": yesterday, "gate": met,
                             "status": "saved" if ok else "forced", "cadence": "weekly"}
    with open(eval_path, "w") as f:
        json.dump(out, f, indent=1)
    print("Saved models/forecast.joblib and public/data/forecast_eval.json")


if __name__ == "__main__":
    main()
