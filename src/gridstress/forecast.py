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
    try:
        import holidays as hol
        es = hol.Spain(years=range(idx.min().year, idx.max().year + 1))  # national incl. Good Friday
        is_hol = [int(t.date() in es) for t in idx]
    except ImportError:
        is_hol = [int((t.month, t.day) in HOLIDAYS) for t in idx]
    return pd.DataFrame({
        "hour": idx.hour,
        "dow": idx.dayofweek,
        "holiday": is_hol,
        "doy_sin": np.sin(2 * np.pi * doy / 365.25),
        "doy_cos": np.cos(2 * np.pi * doy / 365.25),
    }, index=idx)


SOLAR_PTS = ["badajoz", "sevilla", "madrid", "albacete"]
WIND_PTS = ["albacete", "zaragoza", "burgos", "coruna"]
BLACKOUT = pd.Timestamp("2025-04-28 12:33", tz="Europe/Madrid")


def _extras(w, extra, idx, lead=1):
    """Capacity-aware inputs: expected solar/wind GW, nuclear available, post-blackout flag."""
    e = extra.reindex(idx, method="ffill") if extra is not None else pd.DataFrame(index=idx)
    out = pd.DataFrame(index=idx)
    out["post_blackout"] = (idx >= BLACKOUT).astype(int)
    if "solar_cap_gw" in e:
        rad = w[[f"rad_{p}" for p in SOLAR_PTS]].mean(axis=1)
        wind = (w[[f"wind_{p}" for p in WIND_PTS]].clip(0, 45) ** 3).mean(axis=1) / 45 ** 3
        out["solar_cap_gw"] = e["solar_cap_gw"].values
        out["wind_cap_gw"] = e["wind_cap_gw"].values
        out["exp_solar_gw"] = rad.values / 1000 * e["solar_cap_gw"].values
        out["exp_wind_gw"] = wind.values * e["wind_cap_gw"].values
    if "nuclear_avail_gw" in e:
        out["nuclear_avail_gw"] = e["nuclear_avail_gw"].values
    if "dem_fc_mw" in e:  # REE day-ahead forecasts: only meaningful for the next day (NaN otherwise)
        ok = lead == 1
        ex = extra.reindex(idx)  # exact hours only: never forward-fill a forecast that was not published yet
        dem, wind = ex["dem_fc_mw"].values, ex["wind_fc_mw"].values
        out["dem_fc"] = dem if ok else np.nan
        out["wind_fc"] = wind if ok else np.nan
        sol = out["exp_solar_gw"].values * 1000 if "exp_solar_gw" in out else 0.0
        out["net_fc"] = (dem - wind - sol) if ok else np.nan
    return out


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


def build_rows(hist, weather_by_lead, leads=range(1, 8), extra=None, use_extras=True):
    """One row per (target hour, lead). weather_by_lead[lead] has columns like 'rad_madrid'.
    extra: hourly/monthly table with solar_cap_gw, wind_cap_gw, nuclear_avail_gw (optional)."""
    rows = []
    for lead in leads:
        w = weather_by_lead[lead]
        idx = w.index
        blocks = [_calendar(idx), w, _history_feats(hist, idx, lead)]
        if use_extras:
            blocks.append(_extras(w, extra, idx, lead))
        X = pd.concat(blocks, axis=1)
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


EXTRA_REG = ["exp_solar_gw", "exp_wind_gw", "dem_fc", "wind_fc", "net_fc"]  # helped the score models in scripts/compare_features.py
ALL_EXTRAS = ["post_blackout", "solar_cap_gw", "wind_cap_gw", "exp_solar_gw", "exp_wind_gw", "nuclear_avail_gw", "dem_fc", "wind_fc", "net_fc"]


def split_columns(columns):
    """Score models: base + expected solar/wind GW. Alarm: base only (extras made it worse)."""
    base = [c for c in columns if c not in ALL_EXTRAS]
    return base + [c for c in EXTRA_REG if c in columns], base


def fit_all(X, y, valid_mask):
    reg_cols, alarm_cols = split_columns(list(X.columns))
    m = fit(X[reg_cols], y)
    m["alarm"], m["alarm_threshold"] = fit_alarm(X[alarm_cols], y, valid_mask)
    m["reg_cols"], m["alarm_cols"] = reg_cols, alarm_cols
    return m


def predict(models, X):
    rc = models.get("reg_cols", list(X.columns))
    p = pd.DataFrame({t: np.clip(models[t].predict(X[rc]), 0, 100) for t in TARGETS}, index=X.index)
    p["score"] = p[TARGETS].max(axis=1)
    p["kind"] = np.where(p["surplus_score"] >= p["shortage_score"], "surplus", "shortage")
    if "alarm" in models:
        ac = models.get("alarm_cols", list(X.columns))
        p["p_stressed"] = models["alarm"].predict_proba(X[ac])[:, 1]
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
