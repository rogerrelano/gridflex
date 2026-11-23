"""Is grid stress getting worse? Share of stressed hours per year.

    python scripts/stress_trend.py            # 2019 to today
Writes public/data/trend.json for the dashboard and slides.
By design, 2024 (the reference year) has about 5% surplus-stressed and 5% shortage-stressed time.
"""
import argparse
import json
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from gridstress import features, score  # noqa: E402
from gridstress.sources import energy_charts  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--start", type=int, default=2019)
    a.add_argument("--force", action="store_true", help="Re-fetch all historical years even if already present in trend.json")
    args = a.parse_args()
    ref = score.load_reference(os.path.join(ROOT, "data", "reference", "thresholds.json"))
    today = pd.Timestamp.now(tz="Europe/Madrid")
    trend_path = os.path.join(ROOT, "public", "data", "trend.json")

    existing_years = {}
    existing_monthly = {}
    if not args.force and os.path.exists(trend_path):
        try:
            with open(trend_path) as f:
                prev = json.load(f)
                existing_years = {y["year"]: y for y in prev.get("years", []) if not y.get("partial")}
                existing_monthly = prev.get("monthly_surplus_stressed_pct", {})
        except Exception:
            existing_years = {}
            existing_monthly = {}

    years, monthly = [], dict(existing_monthly)
    for y in range(args.start, today.year + 1):
        if y in existing_years:
            years.append(existing_years[y])
            print(f"Using cached {y}")
            continue

        end = f"{y}-12-31" if y < today.year else (today - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        raw = energy_charts.fetch(f"{y}-01-01", end)
        raw = raw[raw["Solar"].notna() & raw["Load"].notna()]
        s = score.score(features.build(raw), ref)
        stressed = s["level"] == "stressed"
        years.append({
            "year": y,
            "partial": y == today.year,
            "slots": int(len(s)),
            "surplus_stressed_pct": round(float((stressed & (s["kind"] == "surplus")).mean() * 100), 1),
            "shortage_stressed_pct": round(float((stressed & (s["kind"] == "shortage")).mean() * 100), 1),
            "busy_or_worse_pct": round(float((s["score"] >= 40).mean() * 100), 1),
            "negative_price_hours": int((s["price"] <= 0).sum() / 4),  # 15-min slots -> hours
            "avg_sync_gw": round(float(s["sync_gw"].mean()), 2),
            "avg_inverter_share": round(float(s["inverter_share"].mean()), 3),
            "max_inverter_share": round(float(s["inverter_share"].max()), 3),
        })
        m = s.groupby(s.index.strftime("%Y-%m")).apply(
            lambda g: round(float(((g["level"] == "stressed") & (g["kind"] == "surplus")).mean() * 100), 1))
        monthly.update(m.to_dict())
        print(years[-1])
    with open(trend_path, "w") as f:
        json.dump({"years": years, "monthly_surplus_stressed_pct": monthly,
                   "note": "Levels fixed on 2024: stressed = the most extreme 5% of 2024 slots on each side."}, f)


if __name__ == "__main__":
    main()
