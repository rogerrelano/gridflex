"""Export the 2024 reference year as a compact hourly profile for the in-browser 2030 planner.

    python scripts/export_profile.py
Writes public/data/profile_2024_hourly.json (GW, hourly, Europe/Madrid).
The dashboard rescales these curves with the user's sliders (solar, wind, nuclear,
storage, data center size) and replays the same dispatch logic as scripts/simulate_2030.py.
"""
import json
import os
import pickle

ROOT = os.path.join(os.path.dirname(__file__), "..")


def main():
    with open(os.path.join(ROOT, ".cache", "grid_2024_2024-12-31.pkl"), "rb") as f:
        raw = pickle.load(f)
    raw = raw[raw["Solar"].notna() & raw["Load"].notna()]
    cols = {"solar": "Solar", "wind": "Wind onshore", "nuclear": "Nuclear",
            "hydro_ror": "Hydro Run-of-River", "load": "Load", "price": None}
    h = raw.resample("h").mean()
    out = {"year": 2024, "start": h.index[0].isoformat(), "hours": int(len(h)),
           "units": "GW (price EUR/MWh)", "installed_2024_gw": {"solar": 30.5, "wind": 31.0, "nuclear": 7.1}}
    for k, c in cols.items():
        if c is None:
            col = next((x for x in raw.columns if "price" in x.lower()), None)
            if col is None:
                continue
            out[k] = [round(float(v), 1) for v in h[col].ffill().bfill()]
        else:
            out[k] = [round(float(v) / 1000, 2) for v in h[c].fillna(0)]
    with open(os.path.join(ROOT, "public", "data", "profile_2024_hourly.json"), "w") as f:
        json.dump(out, f, separators=(",", ":"))
    print(out["hours"], "hours", list(out.keys()))


if __name__ == "__main__":
    main()
