"""Grid Stress Score (0-100).

Two kinds of stress:
- SURPLUS: lots of solar/wind, few spinning plants, big exports, very low prices.
  This is the 28 April 2025 pattern (overvoltage). Data centers should ADD flexible
  load here (soak up spare solar).
- SHORTAGE: high demand not covered by solar/wind, high prices, imports.
  Data centers should PAUSE heavy jobs here.

Each feature is turned into a 0-1 value by its percentile in a reference year
(default 2024). The score is the weighted sum x 100. Score = max(surplus, shortage).
"""
import json

import numpy as np
import pandas as pd

# feature: (weight, direction) direction +1 = high value means stress, -1 = low value means stress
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
QUANTILES = np.linspace(0, 1, 101)


def build_reference(features):
    """Percentile table (0..100) for every feature, from a reference period."""
    names = sorted(set(SURPLUS) | set(SHORTAGE))
    return {n: features[n].dropna().quantile(QUANTILES).round(4).tolist() for n in names}


def save_reference(ref, path, meta):
    with open(path, "w") as f:
        json.dump({"meta": meta, "quantiles": ref}, f, indent=1)


def load_reference(path):
    with open(path) as f:
        return json.load(f)["quantiles"]


def _rank(values, qvals):
    # percentile of each value within the reference distribution, 0..1
    q = np.asarray(qvals)
    q = q + np.arange(len(q)) * 1e-9  # make strictly increasing for interp
    return pd.Series(np.interp(values, q, QUANTILES), index=values.index)


def _side(features, ref, spec):
    parts = {}
    for name, (w, direction) in spec.items():
        r = _rank(features[name].fillna(features[name].median()), ref[name])
        parts[name] = w * (r if direction > 0 else 1 - r)
    parts = pd.DataFrame(parts)
    return parts.sum(axis=1) * 100, parts * 100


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
    surplus, s_parts = _side(features, ref, SURPLUS)
    shortage, h_parts = _side(features, ref, SHORTAGE)
    out = features.copy()
    out["surplus_score"] = surplus.round(1)
    out["shortage_score"] = shortage.round(1)
    out["score"] = np.maximum(surplus, shortage).round(1)
    out["kind"] = np.where(surplus >= shortage, "surplus", "shortage")
    out["level"] = out["score"].map(level)
    out["advice"] = [advice(s, k) for s, k in zip(out["score"], out["kind"])]
    # top driver = feature adding the most to the winning side
    top = []
    for t in out.index:
        parts = s_parts.loc[t] if out.at[t, "kind"] == "surplus" else h_parts.loc[t]
        top.append(parts.idxmax())
    out["top_driver"] = top
    return out
