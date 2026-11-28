"""Build the BRP nomination delta schedule from the 7-day forecast (no network calls).

    python scripts/build_nomination.py [--facility-mw 500 --firm-mw 250 --contracted-mw 500]
Writes public/data/nomination.json: per delivery hour, the MWh the trader nominated
day-ahead (flat profile), the MWh GridFlex plans, the delta to re-trade on the intraday
market before gate closure, and the imbalance (desvio) exposure if it is not traded.
Runs every hour in GitHub Actions right after update_live.py.
"""
import argparse
import json
import os
import sys
from datetime import datetime

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from gridstress import scheduler  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--facility-mw", type=float, default=500.0)
    a.add_argument("--firm-mw", type=float, default=375.0)
    a.add_argument("--contracted-mw", type=float, default=500.0)
    a.add_argument("--hours", type=int, default=48)
    args = a.parse_args()

    fc = json.load(open(os.path.join(ROOT, "public", "data", "forecast.json")))
    h = pd.DataFrame(fc["hourly"])
    h.index = pd.to_datetime(h["t"], utc=True).dt.tz_convert("Europe/Madrid")
    h = h.rename(columns={"surplus": "surplus_score", "shortage": "shortage_score"})
    now = pd.Timestamp.now(tz="Europe/Madrid").floor("h")
    h = h[h.index > now].iloc[: args.hours]
    if h.empty:
        print("Forecast has no future hours; nothing to nominate")
        return
    h["price"] = 0.0  # no price forecast: rank on stress + regulated tariff only

    dc = scheduler.DataCenter(connection_mw=args.facility_mw, firm_mw=args.firm_mw,
                              flex_max_mw=args.facility_mw - args.firm_mw, contracted_mw=args.contracted_mw)
    p = scheduler.plan(h[["score", "surplus_score", "shortage_score", "price"]], dc)
    rows = scheduler.nomination_deltas(p, dc)
    up = [r for r in rows if r["delta_mwh"] > 0]
    down = [r for r in rows if r["delta_mwh"] < 0]
    out = {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "forecast_issued_at": fc.get("issued_at"),
        "facility": {"connection_mw": dc.connection_mw, "firm_mw": dc.firm_mw, "contracted_mw": dc.contracted_mw},
        "assumptions": {
            "day_ahead_nomination": "flat profile = firm + 60% of flexible capacity every hour",
            "gate_closure": "intraday continuous (MIC), 60 min before delivery",
            "imbalance_buffer_eur_mwh": dc.balancing_buffer_eur_mwh,
        },
        "totals": {
            "buy_mwh": round(sum(r["delta_mwh"] for r in up), 1),
            "sell_mwh": round(-sum(r["delta_mwh"] for r in down), 1),
            "net_mwh": round(sum(r["delta_mwh"] for r in rows), 1),
            "untraded_exposure_eur": round(sum(r["deviation_cost_if_untraded_eur"] for r in rows), 0),
            "peak_planned_mw": round(float(p["smart_mw"].max()), 1),
        },
        "hours": rows,
    }
    with open(os.path.join(ROOT, "public", "data", "nomination.json"), "w") as f:
        json.dump(out, f, indent=1)
    print("nomination:", out["totals"])


if __name__ == "__main__":
    main()
