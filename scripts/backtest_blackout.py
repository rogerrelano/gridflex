"""Run the score on April 2025 and check the days before the 28 April blackout.

    python scripts/backtest_blackout.py
Writes public/data/backtest_2025-04.json for the dashboard.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from gridstress import features, score  # noqa: E402
from gridstress.sources import energy_charts  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
BLACKOUT = "2025-04-28 12:30"  # last full 15-min slot before 12:33 CEST


def main():
    ref = score.load_reference(os.path.join(ROOT, "data", "reference", "thresholds.json"))
    raw = energy_charts.fetch("2025-04-01", "2025-04-30")
    scored = score.score(features.build(raw), ref)
    pre = scored.loc[:"2025-04-28 12:30"]  # drop rows after the collapse

    # How unusual was the moment before the blackout?
    month = pre.loc["2025-04-01":"2025-04-27"]
    at = pre.loc[BLACKOUT]
    share_higher = float((month["surplus_score"] >= at["surplus_score"]).mean())
    daily_max = pre["surplus_score"].resample("D").max()
    rank = int((daily_max >= daily_max.loc["2025-04-28"]).sum())
    stressed_days = daily_max >= 70
    streak_start = daily_max.index[-1]
    for d in reversed(daily_max.index):
        if not stressed_days.loc[d]:
            break
        streak_start = d

    summary = {
        "moment": BLACKOUT,
        "surplus_score": float(at["surplus_score"]),
        "level": at["level"],
        "top_driver": at["top_driver"],
        "sync_gw": round(float(at["sync_gw"]), 2),
        "inverter_share": round(float(at["inverter_share"]), 3),
        "export_gw": round(float(at["export_gw"]), 2),
        "share_of_april_slots_as_high_or_higher": round(share_higher, 4),
        "rank_of_28_april_daily_max_in_april": rank,
        "days_in_april": int(len(daily_max)),
        "stressed_days_in_april": int(stressed_days.sum()),
        "stressed_streak_start": streak_start.strftime("%Y-%m-%d"),
        "stressed_streak_days": int(stressed_days.loc[streak_start:].sum()),
    }
    cols = ["score", "surplus_score", "shortage_score", "kind", "level", "solar_gw", "sync_gw",
            "export_gw", "price", "load_gw"]
    out = scored.loc["2025-04-21":"2025-04-28 12:30", cols]
    series = [{"t": t.isoformat(), **{c: (None if v != v else v) for c, v in row.items()}}
              for t, row in out.round(3).iterrows()]
    path = os.path.join(ROOT, "public", "data", "backtest_2025-04.json")
    with open(path, "w") as f:
        json.dump({"summary": summary,
                   "daily_max_surplus": {d.strftime("%Y-%m-%d"): v for d, v in daily_max.round(1).items()},
                   "series": series}, f)
    print(json.dumps(summary, indent=1))
    print("\nDaily max surplus score, April 2025:")
    print(daily_max.round(1).to_string())


if __name__ == "__main__":
    main()
