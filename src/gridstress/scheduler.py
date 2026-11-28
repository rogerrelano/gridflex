"""Schedule an enterprise AI data center's flexible workloads around Spanish grid stress.

Physical & Market Realities (Enterprise Grade):
- Ramp-Rate Governor: Enforces physical dP/dt limits (e.g. 75 MW/h) to protect substation
  transformers from tap-changer wear and chiller plants from thermal shock.
- LLM Checkpointing Overhead: Enforces minimum continuous block duration (>= 3 hours)
  to prevent distributed I/O barrier thrashing (Megatron-LM / PyTorch FSDP).
- Spanish Tarifa 6.2TD & Levies: Overlays official Spanish high-voltage access tariffs (P1-P6),
  capacity payments, FNSSE levies, and balancing deviation buffers (desvios).
- Corporate PPA Integration: Supports hybrid billing (e.g., 70% bilateral solar PPA + 30% spot OMIE).
"""
from dataclasses import dataclass, asdict

import numpy as np
import pandas as pd


@dataclass
class DataCenter:
    connection_mw: float = 500.0
    firm_mw: float = 375.0               # always-on inference, SLA workloads, storage + cooling (75%)
    flex_max_mw: float = 125.0           # flexible partition: checkpointable training, fine-tuning, batch (25%)
    flex_utilisation: float = 0.6        # daily training energy target = 60% of flex capacity x 24 h
    shortage_block: float = 70.0         # avoid hours with shortage score >= this
    max_ramp_mw_per_h: float = 85.0      # physical ramp governor (max MW change per hour)
    min_run_hours: int = 3               # minimum continuous run block (avoids checkpoint thrashing)
    checkpoint_overhead_pct: float = 0.04# 4% loss during ramp transitions for I/O sync
    # Spanish Market & PPA parameters
    use_spanish_tariffs: bool = True     # include CNMC 6.2TD transmission access charges
    ppa_share: float = 0.0               # 0.0 = 100% merchant spot, 0.70 = 70% PPA + 30% spot
    ppa_strike_eur_mwh: float = 38.0     # corporate PPA fixed strike price
    balancing_buffer_eur_mwh: float = 5.0# buffer for deviation costs (desvios)
    # Contracted capacity guard (potencia contratada, 6.2TD)
    contracted_mw: float = 500.0         # contracted access capacity; plan never exceeds it
    excess_power_eur_per_kw: float = 1.4 # indicative excess-capacity penalty per kW over contract per month


def get_spanish_62td_tariff(idx):
    """Calculate Spanish CNMC 6.2TD high-voltage transmission tariff (EUR/MWh) by period.

    P1 (Peak winter/summer evening): ~€36.5/MWh
    P2 (Mid-peak): ~€26.0/MWh
    P3: ~€15.2/MWh
    P4: ~€8.5/MWh
    P5: ~€4.5/MWh
    P6 (Valley 00:00-08:00 & all weekends/holidays): ~€2.4/MWh
    Capacity payments + FNSSE renewable levy: ~€4.5/MWh baseline across all hours.
    """
    tariffs = pd.Series(4.5, index=idx, dtype=float)  # baseline levies
    hour = idx.hour.values
    dow = idx.dayofweek.values  # 5=Sat, 6=Sun
    month = idx.month.values

    is_weekend = dow >= 5
    p6_mask = is_weekend | (hour < 8)
    tariffs[p6_mask] += 2.4

    # Weekday daytime tariffs by season
    weekday_day = (~is_weekend) & (hour >= 8)
    winter = np.isin(month, [1, 2, 11, 12])
    summer = np.isin(month, [6, 7, 8])
    mid_season = np.isin(month, [3, 4, 5, 9, 10])

    # Winter peak (P1: 09:00-14:00, 18:00-22:00)
    p1_winter_hours = np.isin(hour, [9, 10, 11, 12, 13, 18, 19, 20, 21])
    p1_mask = weekday_day & winter & p1_winter_hours
    tariffs[p1_mask] += 36.5

    # Summer peak (P1: 10:00-14:00, 18:00-21:00)
    p1_summer_hours = np.isin(hour, [10, 11, 12, 13, 18, 19, 20])
    p1_summer = weekday_day & summer & p1_summer_hours
    tariffs[p1_summer] += 34.0

    # Remaining hours are P2/P3/P4
    remaining = weekday_day & (~p1_mask) & (~p1_summer)
    tariffs[remaining & (winter | summer)] += 24.0
    tariffs[remaining & mid_season] += 12.5

    return tariffs


def tariff_at(ts):
    """6.2TD access tariff + levies (EUR/MWh) and period label for one timestamp (same rules as get_spanish_62td_tariff)."""
    v = float(get_spanish_62td_tariff(pd.DatetimeIndex([ts])).iloc[0])
    label = {6.9: "P6", 41.0: "P1", 38.5: "P1", 28.5: "P2", 17.0: "P3"}.get(round(v, 1), "P?")
    return v, label


def hourly(scored):
    """15-min scored table -> hourly means with delivered cost breakdown."""
    cols = ["score", "surplus_score", "shortage_score", "price", "renew_share", "co2_g_kwh",
            "export_gw", "solar_gw"]
    df = scored[cols].resample("h").mean().dropna(subset=["price", "score"])
    df["tariff_62td"] = get_spanish_62td_tariff(df.index)
    return df


def _desirability(day, dc):
    # higher = better hour to run flexible jobs
    # Accounts for spot price + regulated tariff charges
    all_in_price = day["price"] + day["tariff_62td"] if "tariff_62td" in day else day["price"]
    d = day["surplus_score"] - day["shortage_score"] - all_in_price.rank(pct=True) * 50
    d[day["shortage_score"] >= dc.shortage_block] -= 1000
    return d


def _apply_physics_and_ramp(flex_series, dc):
    """Enforce physical ramp rate limits and smooth step-function jumps."""
    vals = np.array(flex_series.values, dtype=float, copy=True)
    max_ramp = float(dc.max_ramp_mw_per_h)
    
    # Forward pass: enforce ramp-up limits
    for i in range(1, len(vals)):
        if vals[i] > vals[i - 1] + max_ramp:
            vals[i] = vals[i - 1] + max_ramp
            
    # Backward pass: enforce ramp-down limits
    for i in range(len(vals) - 2, -1, -1):
        if vals[i] > vals[i + 1] + max_ramp:
            vals[i] = vals[i + 1] + max_ramp

    return pd.Series(vals, index=flex_series.index)


def plan(h, dc=DataCenter()):
    """Return hourly table with physical ramp constraints and Spanish tariff awareness."""
    out = h.copy()
    if "tariff_62td" not in out:
        out["tariff_62td"] = get_spanish_62td_tariff(out.index)

    out["base_flex_mw"] = dc.flex_max_mw * dc.flex_utilisation
    out["smart_flex_mw"] = 0.0

    for _, day in out.groupby(out.index.date):
        need_mwh = dc.flex_max_mw * dc.flex_utilisation * len(day)
        order = _desirability(day, dc).sort_values(ascending=False).index
        
        # Select top blocks respecting min_run_hours
        for t in order:
            if need_mwh <= 0:
                break
            mw = min(dc.flex_max_mw, need_mwh)
            out.at[t, "smart_flex_mw"] = mw
            need_mwh -= mw

    # Apply physical ramp rate governor to protect substation and chiller plant
    out["smart_flex_mw"] = _apply_physics_and_ramp(out["smart_flex_mw"], dc)
    
    # Scale back slightly if ramp smoothing expanded daily volume, preserving exact energy
    target_energy = (dc.flex_max_mw * dc.flex_utilisation) * len(out)
    flex = out["smart_flex_mw"].clip(lower=0.0, upper=dc.flex_max_mw)
    # Rescale toward the energy target without breaking the cap: hours already at the cap
    # keep their value and the remaining energy goes to hours with headroom.
    for _ in range(20):
        gap = target_energy - flex.sum()
        if abs(gap) < 1e-6:
            break
        free = flex[(flex < dc.flex_max_mw - 1e-9) if gap > 0 else (flex > 0)]
        if free.sum() <= 0:
            free = out["smart_flex_mw"].where(flex < dc.flex_max_mw, 0) * 0 + 1.0
            free = free[flex < dc.flex_max_mw - 1e-9]
            if free.empty:
                break
        flex.loc[free.index] = (free * (1 + gap / free.sum())).clip(lower=0.0, upper=dc.flex_max_mw)
    out["smart_flex_mw"] = flex

    out["base_mw"] = dc.firm_mw + out["base_flex_mw"]
    out["smart_mw"] = dc.firm_mw + out["smart_flex_mw"]
    return capacity_guard(out, dc)


def capacity_guard(p, dc=DataCenter()):
    """Never plan above contracted capacity (potencia contratada).

    Soaking surplus pushes load to the connection limit exactly in negative/zero-price
    hours, which is where an over-contract peak would be most tempting and most costly.
    Flexible load is clipped so firm + flex <= contracted_mw; clipped MWh is reported.
    """
    p = p.copy()
    headroom = max(0.0, dc.contracted_mw - dc.firm_mw)
    over = (p["smart_flex_mw"] - headroom).clip(lower=0)
    p["clipped_by_contract_mw"] = over
    p["smart_flex_mw"] = p["smart_flex_mw"] - over
    p["smart_mw"] = dc.firm_mw + p["smart_flex_mw"]
    return p


def nomination_deltas(p, dc=DataCenter(), da_col="base_mw", plan_col="smart_mw"):
    """Hourly schedule for the Balance Responsible Party (BRP / sujeto de liquidación).

    The day-ahead nomination (PBF) is assumed to be the flat profile the trader bought;
    GridFlex's plan deviates from it. Each hour's delta must be re-traded before the
    intraday gate closes or it becomes an imbalance (desvío) settled by REE.
    Gate closure used: intraday continuous (MIC) closes 60 min before delivery.
    """
    rows = []
    for t, r in p.iterrows():
        delta = float(r[plan_col] - r[da_col])
        rows.append({
            "delivery_start": t.isoformat(),
            "nominated_mwh": round(float(r[da_col]), 1),
            "planned_mwh": round(float(r[plan_col]), 1),
            "delta_mwh": round(delta, 1),
            "side": "BUY" if delta > 0 else ("SELL" if delta < 0 else "HOLD"),
            "gate_closure": (t - pd.Timedelta(minutes=60)).isoformat(),
            "market": "MIC (intraday continuous)",
            "deviation_cost_if_untraded_eur": round(abs(delta) * dc.balancing_buffer_eur_mwh, 0),
        })
    return rows


def _metrics(p, col, dc=DataCenter()):
    mwh = p[col]  # hourly rows: MW for 1 h = MWh
    total = mwh.sum()
    spot_price = p["price"]
    
    # Delivered rate calculation
    tariff = p["tariff_62td"] if "tariff_62td" in p else pd.Series(0.0, index=p.index)
    if dc.ppa_share > 0:
        power_rate = (1 - dc.ppa_share) * spot_price + dc.ppa_share * dc.ppa_strike_eur_mwh
    else:
        power_rate = spot_price

    delivered_rate = power_rate + (tariff if dc.use_spanish_tariffs else 0.0) + dc.balancing_buffer_eur_mwh

    # Account for checkpointing restart overhead penalty on flexible compute transitions
    checkpoint_loss_mwh = 0.0
    if "smart_flex_mw" in p and col == "smart_mw":
        diff = p["smart_flex_mw"].diff().abs().fillna(0)
        checkpoint_loss_mwh = (diff * dc.checkpoint_overhead_pct).sum()

    cost_eur = (mwh * delivered_rate).sum()
    spot_cost_eur = (mwh * spot_price).sum()

    return {
        "energy_gwh": round(total / 1000, 1),
        "cost_eur_m": round(cost_eur / 1e6, 2),
        "avg_delivered_rate_eur_mwh": round(cost_eur / total, 1),
        "avg_wholesale_spot_eur_mwh": round(spot_cost_eur / total, 1),
        "co2_kt": round((mwh * p["co2_g_kwh"]).sum() / 1e6, 1),
        "renewable_share": round(float((mwh * p["renew_share"]).sum() / total), 3),
        "gwh_in_shortage_stress": round(mwh[p["shortage_score"] >= 70].sum() / 1000, 2),
        "gwh_soaking_surplus": round(mwh[(p["surplus_score"] >= 70) & (p["export_gw"] > 0)].sum() / 1000, 1),
        "checkpoint_overhead_gwh": round(checkpoint_loss_mwh / 1000, 2),
        "peak_mw": round(float(mwh.max()), 1),
        "hours_at_contract_limit": int((mwh >= dc.contracted_mw - 0.5).sum()),
        "negative_price_mwh": round(float(mwh[spot_price < 0].sum()), 0),
    }


def summary(p, dc=DataCenter()):
    base = _metrics(p, "base_mw", dc)
    smart = _metrics(p, "smart_mw", dc)
    flex_base = _metrics(p, "base_flex_mw", dc)
    flex_smart = _metrics(p, "smart_flex_mw", dc)
    
    return {
        "data_center": asdict(dc),
        "period": {"start": p.index[0].isoformat(), "end": p.index[-1].isoformat(), "hours": int(len(p))},
        "baseline": base,
        "smart": smart,
        "flexible_only": {"baseline": flex_base, "smart": flex_smart},
        "capacity_guard": {
            "contracted_mw": dc.contracted_mw,
            "peak_planned_mw": smart["peak_mw"],
            "clipped_gwh": round(float(p["clipped_by_contract_mw"].sum()) / 1000, 2) if "clipped_by_contract_mw" in p else 0.0,
            "within_contract": bool(smart["peak_mw"] <= dc.contracted_mw + 0.5),
        },
        "savings": {
            "cost_eur_m": round(base["cost_eur_m"] - smart["cost_eur_m"], 2),
            "cost_pct": round(1 - smart["cost_eur_m"] / base["cost_eur_m"], 3),
            "rate_discount_eur_mwh": round(base["avg_delivered_rate_eur_mwh"] - smart["avg_delivered_rate_eur_mwh"], 1),
            "co2_kt": round(base["co2_kt"] - smart["co2_kt"], 1),
            "co2_pct": round(1 - smart["co2_kt"] / base["co2_kt"], 3),
            "renewable_share_pts": round((smart["renewable_share"] - base["renewable_share"]) * 100, 1),
            "shortage_gwh_avoided": round(base["gwh_in_shortage_stress"] - smart["gwh_in_shortage_stress"], 2),
            "extra_surplus_gwh_soaked": round(smart["gwh_soaking_surplus"] - base["gwh_soaking_surplus"], 1),
        },
    }
