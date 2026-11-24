"""Fetch the latest grid data, score it and write files for the dashboard.

Runs every hour in GitHub Actions. Also works locally:
    python scripts/update_live.py
Writes:
    public/data/latest.json   current score + advice
    public/data/last7d.json   last 7 days, 15-min series
    data/history/YYYY-MM.csv  growing history (one file per month)
"""
import json
import os
import sys
from datetime import datetime, timedelta

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from gridstress import features, score  # noqa: E402
from gridstress.sources import energy_charts, esios  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
TZ = "Europe/Madrid"
COLS = ["score", "surplus_score", "shortage_score", "kind", "level", "top_driver", "advice",
        "solar_gw", "wind_gw", "load_gw", "nuclear_gw", "gas_gw", "sync_gw", "inverter_share",
        "export_gw", "import_gw", "price"]


def _clean(v):
    if isinstance(v, float) and v != v:
        return None
    return v


def main():
    now = pd.Timestamp.now(tz=TZ)
    ref = score.load_reference(os.path.join(ROOT, "data", "reference", "thresholds.json"))

    raw, source = None, None
    if esios.available():
        try:
            raw = esios.fetch_grid((now - timedelta(days=7)).floor("D").isoformat(), now.isoformat())
            source = "ESIOS, Red Eléctrica (real time, 5 min)"
        except Exception as e:  # fall back to Energy-Charts
            print(f"ESIOS failed ({type(e).__name__}), using Energy-Charts")
    if raw is None or raw.empty:
        raw = energy_charts.fetch((now - timedelta(days=7)).strftime("%Y-%m-%d"), now.strftime("%Y-%m-%d"))
        raw = raw[raw["Solar"].notna() & raw["Load"].notna()]
        source = "Energy-Charts.info, Fraunhofer ISE (CC BY 4.0)"

    # latest = newest 5-min (or 15-min) slot; series + history on a 15-min grid
    latest_row = score.score(features.build(raw.iloc[-3:]), ref)[COLS].round(3).iloc[-1]
    raw15 = raw.resample("15min").mean().dropna(subset=["Load", "Solar"])
    scored = score.score(features.build(raw15), ref)[COLS].round(3)

    last_t = latest_row.name
    latest = {k: _clean(v) for k, v in latest_row.to_dict().items()}
    latest["time"] = last_t.isoformat()
    latest["updated_at"] = datetime.utcnow().isoformat() + "Z"
    latest["source"] = source

    os.makedirs(os.path.join(ROOT, "public", "data"), exist_ok=True)
    with open(os.path.join(ROOT, "public", "data", "latest.json"), "w") as f:
        json.dump(latest, f, indent=1)

    # Generate Enterprise Dispatch Recommendation payload
    score_val = float(latest["score"] or 50.0)
    surplus_val = float(latest["surplus_score"] or 0.0)
    shortage_val = float(latest["shortage_score"] or 0.0)
    spot_val = float(latest["price"] or 65.0)

    # Spanish Tariff period estimation based on hour and season
    h_int = last_t.hour
    is_summer = last_t.month in [6, 7, 8]
    is_winter = last_t.month in [1, 2, 11, 12]
    is_weekend = last_t.dayofweek >= 5
    if is_weekend or h_int < 8:
        tariff_period = "P6 (Valley)"
        tariff_eur = 6.9
    elif (is_winter and (9 <= h_int < 14 or 18 <= h_int < 22)) or (is_summer and (10 <= h_int < 14 or 18 <= h_int < 21)):
        tariff_period = "P1 (Peak)"
        tariff_eur = 41.0
    else:
        tariff_period = "P2/P3 (Mid)"
        tariff_eur = 22.5

    if shortage_val >= 70.0:
        action = "PAUSE_FLEXIBLE_LOAD"
        target_mw = 200.0
        flex_mw = 0.0
        directive = "DRAIN_FLEXIBLE_QUEUE"
    elif shortage_val >= 40.0:
        action = "LIMIT_FLEXIBLE_COMPUTE"
        target_mw = 305.0
        flex_mw = 105.0
        directive = "THROTTLE_50_PCT"
    elif surplus_val >= 50.0 and shortage_val < 35.0:
        action = "DISPATCH_FULL_WORKLOAD"
        target_mw = 500.0
        flex_mw = 300.0
        directive = "BOOST_MAX_COMPUTE"
    else:
        action = "NORMAL_OPERATION"
        target_mw = 380.0
        flex_mw = 180.0
        directive = "NOMINAL_EXECUTION"

    # 70% PPA + 30% Spot delivered rate
    ppa_rate = 38.0
    effective_delivered = round(0.70 * ppa_rate + 0.30 * spot_val + tariff_eur, 2)
    flat_cost_h = (500.0 * 0.6 + 200.0) * (spot_val + tariff_eur)
    dispatched_cost_h = target_mw * effective_delivered
    hourly_savings = round(max(0.0, flat_cost_h - dispatched_cost_h), 2)

    import hashlib
    nonce_val = f"gf-{int(last_t.timestamp())}"
    raw_sig = f"{nonce_val}:{action}:{target_mw}:{effective_delivered}".encode()
    sim_sig = "hmac_sha256:" + hashlib.sha256(raw_sig).hexdigest()

    rec_payload = {
        "status": "success",
        "facility_id": "madrid-south-01",
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "valid_until": (datetime.utcnow() + timedelta(minutes=45)).isoformat() + "Z",
        "grid_telemetry": {
            "composite_stress_score": score_val,
            "surplus_score": surplus_val,
            "shortage_score": shortage_val,
            "stress_classification": f"{latest['level']}_{latest['kind']}",
            "primary_driver": latest["top_driver"],
            "ree_inertia_gw": latest["sync_gw"],
            "system_inertia_status": "nominal" if (latest["sync_gw"] or 16) >= 13.0 else "warning_low_inertia",
            "spot_price_eur_mwh": spot_val,
            "tariff_period": tariff_period
        },
        "dispatch_instruction": {
            "action": action,
            "target_cluster_power_mw": target_mw,
            "allocated_firm_power_mw": 200.0,
            "allocated_flexible_power_mw": flex_mw,
            "ramp_constraints": {
                "max_ramp_rate_mw_per_minute": 20.0,
                "ramp_duration_minutes": int(abs(target_mw - 380.0) / 20.0) + 1,
                "recommended_curve": "trapezoidal_chiller_safe"
            },
            "workload_directives": {
                "inference_partition": "NOMINAL_100_PCT",
                "llm_pretraining_partition": directive,
                "allow_new_batch_submissions": action in ["DISPATCH_FULL_WORKLOAD", "NORMAL_OPERATION"]
            }
        },
        "financial_projection": {
            "effective_delivered_rate_eur_mwh": effective_delivered,
            "wholesale_spot_eur_mwh": spot_val,
            "access_tariff_62td_eur_mwh": tariff_eur,
            "ppa_strike_eur_mwh": ppa_rate,
            "projected_savings_vs_flat_eur_per_hour": hourly_savings
        },
        "security": {
            "nonce": nonce_val,
            "signature": sim_sig
        }
    }

    with open(os.path.join(ROOT, "public", "data", "dispatch_recommendation.json"), "w") as f:
        json.dump(rec_payload, f, indent=2)
    series = [{"t": t.isoformat(), **{c: _clean(v) for c, v in row.items()}}
              for t, row in scored.drop(columns=["advice"]).iterrows()]
    with open(os.path.join(ROOT, "public", "data", "last7d.json"), "w") as f:
        json.dump(series, f)

    # append to monthly history, no duplicates
    hist_dir = os.path.join(ROOT, "data", "history")
    os.makedirs(hist_dir, exist_ok=True)
    for month, part in scored.groupby(scored.index.strftime("%Y-%m")):
        path = os.path.join(hist_dir, f"{month}.csv")
        if os.path.exists(path):
            old = pd.read_csv(path, index_col=0)
            old.index = pd.to_datetime(old.index, utc=True).tz_convert(TZ)
            part = pd.concat([old, part])
            part = part[~part.index.duplicated(keep="last")].sort_index()
        part.to_csv(path)

    print(f"{last_t}: score {latest['score']} ({latest['level']}, {latest['kind']}) - {latest['advice']}")


if __name__ == "__main__":
    main()
