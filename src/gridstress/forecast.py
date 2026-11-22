"""Forecast the Grid Stress Score 1-7 days ahead.

Set-up (like a real user would have it):
- Issue time: every evening (end of day D), for days D+1 .. D+7.
- Known at issue time: weather forecasts made during day D, the calendar,
  and the score up to the end of day D. Training uses the forecast Open-Meteo really
  issued k days before each hour (Previous Runs API), so the test is not too kind.
- Model: gradient-boosted trees (scikit-learn), one for the surplus side and one for the
  shortage side, with "lead" (days ahead) as an input. Score = max of the two.
- Baselines it must beat: "same as yesterday" and "average of the last 7 days" (same hour).
"""
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from gridstress.sources import open_meteo

TARGETS = ["surplus_score", "shortage_score"]
# fixed national holidays in Spain (month, day)
HOLIDAYS = {(1, 1), (1, 6), (5, 1), (8, 15), (10, 12), (11, 1), (12, 6), (12, 8), (12, 25)}


def hourly_scores(scored):
    """15-min scored table -> hourly surplus/shortage/score."""
    h = scored[TARGETS + ["score"]].resample("h").mean()
    return h.dropna()


def _calendar(idx):
    doy = idx.dayofyear
    return pd.DataFrame({
        "hour": idx.hour,
        "dow": idx.dayofweek,
        "holiday": [int((t.month, t.day) in HOLIDAYS) for t in idx],
        "doy_sin": np.sin(2 * np.pi * doy / 365.25),
        "doy_cos": np.cos(2 * np.pi * doy / 365.25),
    }, index=idx)


def _history_feats(hist, target_idx, lead):
    """Score history known at issue time (end of day D, D = target day - lead)."""
    out = {}
    for t in TARGETS:
        s = hist[t]
        y1 = s.shift(freq=pd.Timedelta(days=lead))                       # same hour, day D
        m7 = s.rolling("7D").mean().shift(freq=pd.Timedelta(days=lead))  # last 7 days, all hours
        # same hour, mean over days D-6..D
        same = pd.concat([s.shift(freq=pd.Timedelta(days=lead + k)) for k in range(0, 7)], axis=1).mean(axis=1)
        out[f"{t}_yday"] = y1.reindex(target_idx)
        out[f"{t}_7d_mean"] = m7.reindex(target_idx)
        out[f"{t}_7d_samehour"] = same.reindex(target_idx)
    return pd.DataFrame(out, index=target_idx)


def build_rows(hist, weather_by_lead, leads=range(1, 8)):
    """One row per (target hour, lead). weather_by_lead[lead] has columns like 'rad_madrid'."""
    rows = []
    for lead in leads:
        w = weather_by_lead[lead]
        idx = w.index
        X = pd.concat([_calendar(idx), w, _history_feats(hist, idx, lead)], axis=1)
        X["lead"] = lead
        rows.append(X)
    return pd.concat(rows)


def weather_for_lead(past, lead):
    cols = [c for c in past.columns if c.endswith(f"_d{lead}")]
    w = past[cols].copy()
    w.columns = [c.rsplit("_d", 1)[0] for c in cols]
    return w[open_meteo.weather_columns()]


def fit(X, y):
    models = {}
    for t in TARGETS:
        ok = y[t].notna()
        m = HistGradientBoostingRegressor(max_iter=400, learning_rate=0.05, max_leaf_nodes=31,
                                          min_samples_leaf=40, l2_regularization=1.0, random_state=0)
        m.fit(X[ok], y.loc[ok, t])
        models[t] = m
    return models


def predict(models, X):
    p = pd.DataFrame({t: np.clip(models[t].predict(X), 0, 100) for t in TARGETS}, index=X.index)
    p["score"] = p[TARGETS].max(axis=1)
    p["kind"] = np.where(p["surplus_score"] >= p["shortage_score"], "surplus", "shortage")
    if "alarm" in models:
        p["p_stressed"] = models["alarm"].predict_proba(X)[:, 1]
        p["alarm"] = p["p_stressed"] >= models["alarm_threshold"]
    return p


def fit_alarm(X, y, valid_mask, stressed=70):
    """Classifier for 'will this hour be stressed?'. The regressors aim at the average and
    miss extremes; this one is tuned (on a validation period) to catch them."""
    from sklearn.ensemble import HistGradientBoostingClassifier

    lab = (y["score"] >= stressed).astype(int)

    def make():
        return HistGradientBoostingClassifier(max_iter=400, learning_rate=0.05, min_samples_leaf=40,
                                              l2_regularization=1.0, random_state=0)
    clf = make().fit(X[~valid_mask], lab[~valid_mask])
    pv = clf.predict_proba(X[valid_mask])[:, 1]
    a = lab[valid_mask].values.astype(bool)

    def f1(th):
        p = pv >= th
        tp = (a & p).sum()
        return 2 * tp / max(a.sum() + p.sum(), 1)
    th = float(max(np.arange(0.1, 0.9, 0.05), key=f1))
    return make().fit(X, lab), round(th, 2)
