"""Grid Stress Score (0-100).

Two kinds of stress:
- SURPLUS: lots of solar/wind, few spinning plants, big exports, very low prices.
  This is the 28 April 2025 pattern (overvoltage). Data centers should ADD flexible
  load here (soak up spare power).
- SHORTAGE: high demand not covered by solar/wind, high prices, imports.
  Data centers should PAUSE heavy jobs here.

How it is computed:
1. Each signal -> its percentile (0-1) in the reference year (2024).
2. Weighted sum of the signals = raw side score.
3. Raw side score -> its percentile in the reference year (p), then mapped to 0-100
   so the levels mean the same thing every time:
       calm      0-40   = the usual 80% of 2024 hours
       busy     40-70   = the next 15% (top 20% to top 5%)
       stressed 70-100  = the most extreme 5% of 2024 hours
4. Score = the higher of the two sides.
"""
import json

import numpy as np
import pandas as pd

# feature: (weight, direction) +1 = high value means stress, -1 = low value means stress
SURPLUS = {
    "sync_gw": (0.35, -1),
    "inverter_share": (0.30, +1),
    "export_gw": (0.15, +1),
    "price": (0.10, -1),
    "pumping_gw": (0.10, +1),
}
SHORTAGE = {
    "residual_load_gw": (0.50, +1),
    "price": (0.30, +1),
    "import_gw": (0.20, +1),
}
LEVELS = [(40, "calm"), (70, "busy"), (101, "stressed")]
# reference percentile -> score. 80th pct = 40, 95th pct = 70, max = 100
CALIBRATION = ([0.0, 0.80, 0.95, 1.0], [0.0, 40.0, 70.0, 100.0])
QUANTILES = np.linspace(0, 1, 101)
SIDE_QUANTILES = np.linspace(0, 1, 1001)


def _rank(values, qvals, grid=QUANTILES):
    """Percentile (0..1) of each value within a reference distribution."""
    q = np.asarray(qvals, dtype=float)
    q = q + np.arange(len(q)) * 1e-9  # strictly increasing for interp
    return pd.Series(np.interp(values, q, grid), index=values.index)


def _raw_side(features, ref, spec):
    parts = {}
    for name, (w, direction) in spec.items():
        r = _rank(features[name].fillna(features[name].median()), ref[name])
        parts[name] = w * (r if direction > 0 else 1 - r)
    parts = pd.DataFrame(parts)
    return parts.sum(axis=1), parts


def build_reference(features):
    """Percentile tables from a reference period: each signal + each raw side score."""
    names = sorted(set(SURPLUS) | set(SHORTAGE))
    ref = {n: features[n].dropna().quantile(QUANTILES).round(4).tolist() for n in names}
    for side, spec in (("_surplus_raw", SURPLUS), ("_shortage_raw", SHORTAGE)):
        raw, _ = _raw_side(features, ref, spec)
        ref[side] = raw.quantile(SIDE_QUANTILES).round(5).tolist()
    return ref


def save_reference(ref, path, meta):
    with open(path, "w") as f:
        json.dump({"meta": meta, "quantiles": ref}, f, indent=1)


def load_reference(path):
    with open(path) as f:
        return json.load(f)["quantiles"]


def _calibrate(raw, ref_raw):
    p = _rank(raw, ref_raw, SIDE_QUANTILES)
    return pd.Series(np.interp(p, *CALIBRATION), index=raw.index), p


def level(score):
    for limit, name in LEVELS:
        if score < limit:
            return name
    return "stressed"


def advice(score, kind):
    lv = level(score)
    if lv == "calm":
        return "Grid calm: run any workload."
    if kind == "surplus":
        return "Spare power, few spinning plants: run heavy AI jobs now to soak up the surplus." if lv == "stressed" \
            else "Spare power building up: good time for flexible jobs."
    return "Grid short of power: pause heavy AI jobs." if lv == "stressed" \
        else "Demand high: run normal work only."


def score(features, ref):
    """Add score columns to the feature table."""
    s_raw, s_parts = _raw_side(features, ref, SURPLUS)
    h_raw, h_parts = _raw_side(features, ref, SHORTAGE)
    surplus, s_pct = _calibrate(s_raw, ref["_surplus_raw"])
    shortage, h_pct = _calibrate(h_raw, ref["_shortage_raw"])
    out = features.copy()
    out["surplus_score"] = surplus.round(1)
    out["shortage_score"] = shortage.round(1)
    out["surplus_pct"] = s_pct.round(4)    # share of 2024 hours with a lower surplus raw score
    out["shortage_pct"] = h_pct.round(4)
    out["score"] = np.maximum(surplus, shortage).round(1)
    out["kind"] = np.where(surplus >= shortage, "surplus", "shortage")
    out["level"] = out["score"].map(level)
    out["advice"] = [advice(s, k) for s, k in zip(out["score"], out["kind"])]
    top = []
    for t in out.index:
        parts = s_parts.loc[t] if out.at[t, "kind"] == "surplus" else h_parts.loc[t]
        top.append(parts.idxmax())
    out["top_driver"] = top
    return out
