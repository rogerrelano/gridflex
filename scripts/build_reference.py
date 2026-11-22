"""Build the reference percentile table from one full year (default 2024).

Run once (or when you want to change the reference year):
    python scripts/build_reference.py --year 2024
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from gridstress import features, score  # noqa: E402
from gridstress.sources import energy_charts  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--year", type=int, default=2024)
    a = p.parse_args()
    raw = energy_charts.fetch(f"{a.year}-01-01", f"{a.year}-12-31")
    feats = features.build(raw)
    ref = score.build_reference(feats)
    path = os.path.join(ROOT, "data", "reference", "thresholds.json")
    score.save_reference(ref, path, {
        "reference_year": a.year,
        "rows": int(len(feats)),
        "source": "Energy-Charts.info, Fraunhofer ISE (CC BY 4.0)",
    })
    print(f"Saved {path} from {len(feats)} rows")


if __name__ == "__main__":
    main()
