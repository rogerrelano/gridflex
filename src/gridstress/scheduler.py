"""Schedule a made-up AI data center's flexible jobs around grid stress.

Data center (assumptions, change in DataCenter):
- 500 MW grid connection.
- Firm load: inference and cooling, always on.
- Flexible load: AI training. Needs a fixed amount of energy each day,
  but can choose the hours, up to its flexible capacity.

Two plans for the same daily energy:
- baseline: flexible load spread flat across all 24 hours.
- smart: fill the "best" hours first. Best = grid in surplus (spare solar),
  low price. Never use hours where the grid is short of power, if avoidable.
"""
from dataclasses import dataclass, asdict

import numpy as np
import pandas as pd


@dataclass
class DataCenter:
    connection_mw: float = 500.0
    firm_mw: float = 250.0          # always-on inference + cooling
    flex_max_mw: float = 250.0      # extra training load it can switch on
    flex_utilisation: float = 0.6   # daily training energy = 60% of flex capacity x 24 h
    shortage_block: float = 70.0    # avoid hours with shortage score >= this


def hourly(scored):
    """15-min scored table -> hourly means."""
    cols = ["score", "surplus_score", "shortage_score", "price", "renew_share", "co2_g_kwh",
            "export_gw", "solar_gw"]
    return scored[cols].resample("h").mean().dropna(subset=["price", "score"])


def _desirability(day, dc):
    # higher = better hour to run flexible jobs
    d = day["surplus_score"] - day["shortage_score"] - day["price"].rank(pct=True) * 50
    d[day["shortage_score"] >= dc.shortage_block] -= 1000
    return d


def plan(h, dc=DataCenter()):
    """Return hourly table with baseline and smart flexible load (MW)."""
    out = h.copy()
    out["base_flex_mw"] = dc.flex_max_mw * dc.flex_utilisation
    out["smart_flex_mw"] = 0.0
    for _, day in out.groupby(out.index.date):
        need_mwh = dc.flex_max_mw * dc.flex_utilisation * len(day)
        order = _desirability(day, dc).sort_values(ascending=False).index
        for t in order:
            if need_mwh <= 0:
                break
            mw = min(dc.flex_max_mw, need_mwh)
            out.at[t, "smart_flex_mw"] = mw
            need_mwh -= mw
    out["base_mw"] = dc.firm_mw + out["base_flex_mw"]
    out["smart_mw"] = dc.firm_mw + out["smart_flex_mw"]
    return out


def _metrics(p, col):
    mwh = p[col]  # hourly rows: MW for 1 h = MWh
    total = mwh.sum()
    return {
        "energy_gwh": round(total / 1000, 1),
        "cost_eur_m": round((mwh * p["price"]).sum() / 1e6, 2),
        "avg_price_eur_mwh": round((mwh * p["price"]).sum() / total, 1),
        "co2_kt": round((mwh * p["co2_g_kwh"]).sum() / 1e6, 1),  # MWh * g/kWh = kg; /1e6 = kt
        "renewable_share": round(float((mwh * p["renew_share"]).sum() / total), 3),
        "gwh_in_shortage_stress": round(mwh[p["shortage_score"] >= 70].sum() / 1000, 2),
        "gwh_soaking_surplus": round(mwh[(p["surplus_score"] >= 70) & (p["export_gw"] > 0)].sum() / 1000, 1),
    }


def summary(p, dc=DataCenter()):
    base, smart = _metrics(p, "base_mw"), _metrics(p, "smart_mw")
    flex_base = _metrics(p, "base_flex_mw")
    flex_smart = _metrics(p, "smart_flex_mw")
    return {
        "data_center": asdict(dc),
        "period": {"start": p.index[0].isoformat(), "end": p.index[-1].isoformat(), "hours": int(len(p))},
        "baseline": base,
        "smart": smart,
        "flexible_only": {"baseline": flex_base, "smart": flex_smart},
        "savings": {
            "cost_eur_m": round(base["cost_eur_m"] - smart["cost_eur_m"], 2),
            "cost_pct": round(1 - smart["cost_eur_m"] / base["cost_eur_m"], 3),
            "co2_kt": round(base["co2_kt"] - smart["co2_kt"], 1),
            "co2_pct": round(1 - smart["co2_kt"] / base["co2_kt"], 3),
            "renewable_share_pts": round((smart["renewable_share"] - base["renewable_share"]) * 100, 1),
            "shortage_gwh_avoided": round(base["gwh_in_shortage_stress"] - smart["gwh_in_shortage_stress"], 2),
            "extra_surplus_gwh_soaked": round(smart["gwh_soaking_surplus"] - base["gwh_soaking_surplus"], 1),
        },
    }
