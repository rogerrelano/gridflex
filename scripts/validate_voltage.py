"""Does a high surplus score match real grid trouble? Check against Red Eléctrica's own actions.

    python scripts/validate_voltage.py
Red Eléctrica fixes grid-security problems day-ahead by ordering extra plants on
("technical constraints, phase I, up"). Since the blackout it does this mainly for voltage control.
ESIOS series used:
  1794  energy ordered up for VOLTAGE CONTROL (control de tensión, CT)
  701   all energy ordered up for technical constraints
If the score measures real risk, Red Eléctrica should order more of this when our surplus score is high.
Note: the score is computed on the REAL mix, which already includes the plants Red Eléctrica added.
That pushes the score down exactly when the fix is large, so the test is, if anything, too hard on the score.
Writes public/data/validation.json.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

import train_forecast as tf  # noqa: E402
from gridstress.sources import esios  # noqa: E402

TZ = "Europe/Madrid"
SERIES = {"voltage_fix_mw": 1794, "all_fixes_mw": 701}
BLACKOUT = pd.Timestamp("2025-04-28 12:33", tz=TZ)
# Market schedule (PBF) = the mix BEFORE Red Eléctrica adds plants. ESIOS ids.
PBF = {"solar_pv": 14, "solar_th": 15, "wind": 10073, "nuclear": 4, "ccgt": 9, "hydro": 10064, "coal": 10167,
       "cogen": 10086, "biomass": 21, "pumping": 25,
       "saldo_fr": 10104, "saldo_pt": 10113, "saldo_ma": 10122, "saldo_ad": 10131}


def pbf_surplus(start, end, ref, price):
    """Surplus score on the market schedule: what the grid would look like without the fixes."""
    from gridstress import score as sc
    cols = {k: fetch_series(i, start, end) for k, i in PBF.items()}
    p = pd.DataFrame(cols).fillna(0)
    sync = p[["nuclear", "ccgt", "hydro", "coal", "cogen", "biomass", "solar_th"]].clip(lower=0).sum(axis=1)
    inv = p[["solar_pv", "wind"]].clip(lower=0).sum(axis=1)
    trade = p[["saldo_fr", "saldo_pt", "saldo_ma", "saldo_ad"]].sum(axis=1)
    f = pd.DataFrame(index=p.index)
    f["sync_gw"] = sync / 1000
    f["inverter_share"] = inv / (sync + inv).replace(0, np.nan)
    f["export_gw"] = (-trade).clip(lower=0) / 1000 if trade.median() <= 0 else trade.clip(lower=0) / 1000
    f["pumping_gw"] = p["pumping"].abs() / 1000
    f["price"] = price.reindex(f.index)
    raw, _ = sc._raw_side(f, ref, sc.SURPLUS)
    s, _ = sc._calibrate(raw, ref["_surplus_raw"])
    return s.rename("surplus_score_pbf"), trade


def fetch_series(ind, start, end):
    path = os.path.join(tf.CACHE, f"esios_{ind}_{start}_{end}.pkl")
    if os.path.exists(path):
        return pd.read_pickle(path)
    parts = []
    s, e = pd.Timestamp(start), pd.Timestamp(end)
    while s <= e:
        ce = min(s + pd.DateOffset(months=1) - pd.Timedelta(days=1), e)
        v = esios._values(ind, s.strftime("%Y-%m-%dT00:00"), ce.strftime("%Y-%m-%dT23:59"))
        if not v.empty:
            parts.append(v.groupby("t")["value"].sum())
        s = ce + pd.Timedelta(days=1)
        print(f"  {ind} {ce.date()}", flush=True)
    out = pd.concat(parts).sort_index()
    out = out[~out.index.duplicated()].resample("h").mean()
    out.to_pickle(path)
    return out


def spearman(a, b):
    return round(float(a.rank().corr(b.rank())), 3)


def within_hour(df, x, y):
    """Mean correlation inside each clock hour: removes the 'both peak at noon' effect."""
    c = [spearman(g[x], g[y]) for _, g in df.groupby(df.index.hour) if len(g) > 100 and g[y].std() > 0]
    return round(float(np.nanmean(c)), 3)


def block(df):
    out = {"hours": int(len(df))}
    for col in SERIES:
        out[col] = {
            "spearman_vs_surplus": spearman(df["surplus_score"], df[col]),
            "within_hour_spearman": within_hour(df, "surplus_score", col),
            "mean_by_level": {lv: round(float(df.loc[m, col].mean()), 1) for lv, m in {
                "calm": df["surplus_score"] < 40,
                "busy": (df["surplus_score"] >= 40) & (df["surplus_score"] < 70),
                "stressed": df["surplus_score"] >= 70}.items()},
        }
    d = df.resample("D").agg({"surplus_score": "max", "voltage_fix_mw": "mean"}).dropna()
    out["daily_spearman_max_surplus_vs_voltage_fix"] = spearman(d["surplus_score"], d["voltage_fix_mw"])
    return out


def main():
    end = (pd.Timestamp.now(tz=TZ) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    hist = tf.grid_history(end)
    df = hist[["surplus_score", "shortage_score", "score"]].copy()
    for col, ind in SERIES.items():
        df[col] = fetch_series(ind, tf.START, end).reindex(df.index)
    df = df.dropna()
    # second version of the test: score on the market schedule, before Red Eléctrica's fixes
    from gridstress import score as sc
    ref = sc.load_reference(os.path.join(tf.ROOT, "data", "reference", "thresholds.json"))
    price = pd.concat([pd.read_pickle(p)["price"] for p in sorted(
        __import__("glob").glob(os.path.join(tf.CACHE, "grid_20*.pkl")))]).resample("h").mean()
    price = price[~price.index.duplicated()]
    s_pbf, trade = pbf_surplus(tf.START, end, ref, price)
    print("PBF trade median (MW):", round(float(trade.median())), flush=True)
    df["surplus_score_pbf"] = s_pbf.reindex(df.index)
    df = df.dropna()
    res_pbf = {}
    for name, part in {"all": df, "before_blackout": df[df.index < BLACKOUT],
                       "after_blackout": df[df.index >= BLACKOUT]}.items():
        q = part.rename(columns={"surplus_score": "_real", "surplus_score_pbf": "surplus_score"})
        res_pbf[name] = block(q)
    res = {"period": {"start": df.index[0].isoformat(), "end": df.index[-1].isoformat()},
           "all": block(df), "before_blackout": block(df[df.index < BLACKOUT]),
           "after_blackout": block(df[df.index >= BLACKOUT]),
           "on_market_schedule": res_pbf}
    with open(os.path.join(tf.ROOT, "public", "data", "validation.json"), "w") as f:
        json.dump(res, f, indent=1)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
