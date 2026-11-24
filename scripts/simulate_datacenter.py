"""Simulate a 500 MW AI data center over the last 12 months.

    python scripts/simulate_datacenter.py            # last 365 days
    python scripts/simulate_datacenter.py --days 90
Writes public/data/scheduler.json for the dashboard.
"""
import argparse
import json
import os
import sys
from datetime import timedelta

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from gridstress import features, scheduler, score  # noqa: E402
from gridstress.sources import energy_charts  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--days", type=int, default=365)
    args = a.parse_args()

    end = pd.Timestamp.now(tz="Europe/Madrid").normalize() - timedelta(days=1)
    start = end - timedelta(days=args.days - 1)
    ref = score.load_reference(os.path.join(ROOT, "data", "reference", "thresholds.json"))
    raw = energy_charts.fetch(start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))
    raw = raw[raw["Solar"].notna() & raw["Load"].notna()]
    h = scheduler.hourly(score.score(features.build(raw), ref))

    # 1. Spot market model
    dc_spot = scheduler.DataCenter(use_spanish_tariffs=False, ppa_share=0.0)
    p_spot = scheduler.plan(h, dc_spot)
    s = scheduler.summary(p_spot, dc_spot)

    # 2. Enterprise PPA + Spanish Tarifa 6.2TD model (70% PPA @ 38 EUR/MWh + 30% Spot + 6.2TD)
    dc_enterprise = scheduler.DataCenter(use_spanish_tariffs=True, ppa_share=0.70, ppa_strike_eur_mwh=38.0)
    p_enterprise = scheduler.plan(h, dc_enterprise)
    s_enterprise = scheduler.summary(p_enterprise, dc_enterprise)
    s["enterprise_ppa"] = s_enterprise

    # one sample week for the chart: the last full 7 days
    wk = p_spot.iloc[-24 * 7:][["base_mw", "smart_mw", "score", "surplus_score", "shortage_score", "price", "solar_gw"]]
    s["sample_week"] = [{"t": t.isoformat(), **{k: round(float(v), 2) for k, v in r.items()}}
                        for t, r in wk.iterrows()]
    path = os.path.join(ROOT, "public", "data", "scheduler.json")
    with open(path, "w") as f:
        json.dump(s, f)
    out = {k: v for k, v in s.items() if k != "sample_week"}
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
