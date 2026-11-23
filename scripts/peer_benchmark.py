"""Peer benchmark: does Spain face the 28-April grid pattern more than its neighbours?

    python scripts/peer_benchmark.py                          # Energy-Charts (fast, based on ENTSO-E)
    python scripts/peer_benchmark.py --source entsoe --countries es   # official ENTSO-E API (slow)

The stress score is calibrated on Spain in GW, so it is not fair across countries of different size.
Here we use size-free measures, the same for every country (hourly):
- solar+wind share of generation
- spinning share = synchronous generation / demand (nuclear, fossil, hydro, biomass...)
- "blackout-like hours": solar+wind >= 70% of generation AND spinning share < 40% of demand
  (Spain at 12:30 on 28 April 2025: 70% and ~38%)
- negative or zero price hours
Writes public/data/benchmark.json.
"""
import argparse
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from gridstress.sources import energy_charts, entsoe_src  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
CACHE = os.path.join(ROOT, ".cache", "benchmark")
COUNTRIES = {"es": "Spain", "pt": "Portugal", "fr": "France", "de": "Germany", "it": "Italy", "nl": "Netherlands"}
EC_PRICE_ZONE = {"es": "ES", "pt": "PT", "fr": "FR", "de": "DE-LU", "it": "IT-North", "nl": "NL"}
INV_MIN, SPIN_MAX = 0.70, 0.40
NOT_GEN = ("load", "residual", "share", "cross border", "consumption", "price")


def _classify(cols):
    inv, sync = [], []
    for c in cols:
        lc = c.lower()
        if any(w in lc for w in NOT_GEN):
            continue
        if "solar" in lc and "thermal" not in lc or "wind" in lc:
            inv.append(c)
        else:
            sync.append(c)  # nuclear, fossil, hydro, biomass, geothermal, waste, solar thermal, other
    return inv, sync


def fetch(country, year, end, source):
    os.makedirs(CACHE, exist_ok=True)
    e = f"{year}-12-31" if year < int(end[:4]) else end
    path = os.path.join(CACHE, f"{source}_{country}_{year}_{e}.pkl")
    if os.path.exists(path):
        return pd.read_pickle(path)
    if source == "entsoe":
        df = entsoe_src.fetch(country, f"{year}-01-01", e)
    else:
        df = energy_charts.public_power(f"{year}-01-01", e, country=country)
        try:
            price = energy_charts.day_ahead_price(f"{year}-01-01", e, bzn=EC_PRICE_ZONE[country])
            df = df.join(price.resample("15min").ffill().reindex(df.index, method="ffill"))
        except Exception:
            df["price"] = np.nan
        df = df.resample("h").mean()
    df.to_pickle(path)
    return df


def measures(df):
    inv_cols, sync_cols = _classify(df.columns)
    inv = df[inv_cols].clip(lower=0).sum(axis=1)
    sync = df[sync_cols].clip(lower=0).sum(axis=1)
    gen = (inv + sync).replace(0, np.nan)
    load = df["Load"].replace(0, np.nan)
    ok = gen.notna() & load.notna()
    inv_sh, spin = (inv / gen)[ok], (sync / load)[ok]
    blk = (inv_sh >= INV_MIN) & (spin < SPIN_MAX)
    price = df["price"][ok] if "price" in df else pd.Series(np.nan, index=inv_sh.index)
    trade_col = next((c for c in df.columns if "cross border" in c.lower()), None)
    border = (df[trade_col].abs() / load)[ok] if trade_col else pd.Series(np.nan, index=inv_sh.index)
    return {
        # how much neighbours can help: typical large hourly import/export as a share of demand
        "border_flow_p95_share_of_load": round(float(border.quantile(0.95)), 3) if border.notna().any() else None,
        "hours": int(ok.sum()),
        "solar_wind_share_avg": round(float(inv_sh.mean()), 3),
        "solar_wind_share_max": round(float(inv_sh.max()), 3),
        "spinning_share_p5": round(float(spin.quantile(0.05)), 3),
        "hours_solar_wind_ge_70pct": int((inv_sh >= INV_MIN).sum()),
        "blackout_like_hours": int(blk.sum()),
        "blackout_like_pct": round(float(blk.mean() * 100), 2),
        "negative_price_hours": int((price <= 0).sum()) if price.notna().any() else None,
    }


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--source", choices=["entsoe", "ec"], default="ec")
    a.add_argument("--start", type=int, default=2023)
    a.add_argument("--countries", default=",".join(COUNTRIES))
    args = a.parse_args()
    source = args.source
    if source == "entsoe" and not entsoe_src.available():
        sys.exit("Set ENTSOE_TOKEN in .env first")
    end = (pd.Timestamp.now(tz="Europe/Madrid") - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    rows = []
    for c, name in COUNTRIES.items():
        if c not in args.countries.split(","):
            continue
        for y in range(args.start, int(end[:4]) + 1):
            try:
                m = measures(fetch(c, y, end, source))
            except Exception as ex:
                print(f"{name} {y}: failed ({type(ex).__name__}: {str(ex)[:80]})")
                continue
            rows.append({"country": name, "code": c, "year": y, "partial": y == int(end[:4]), **m})
            print(f"{name:12s} {y}: sw avg {m['solar_wind_share_avg']:.0%}  >=70% h {m['hours_solar_wind_ge_70pct']:5d}  "
                  f"blackout-like h {m['blackout_like_hours']:5d}  neg price h {m['negative_price_hours']}  "
                  f"border p95 {m['border_flow_p95_share_of_load']}", flush=True)
    src_name = ("ENTSO-E Transparency Platform" if source == "entsoe"
                else "Energy-Charts.info, Fraunhofer ISE (based on ENTSO-E data)")
    with open(os.path.join(ROOT, "public", "data", "benchmark.json"), "w") as f:
        json.dump({"source": src_name, "end": end, "thresholds": {"solar_wind_share_min": INV_MIN,
                   "spinning_share_max": SPIN_MAX}, "rows": rows}, f, indent=1)


if __name__ == "__main__":
    main()
