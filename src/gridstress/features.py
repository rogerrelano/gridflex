"""Turn raw grid data (MW) into the features the stress score uses."""
import numpy as np
import pandas as pd

# Plants that spin in step with the grid. They give inertia and help control voltage.
SYNCHRONOUS = [
    "Nuclear", "Fossil gas", "Fossil hard coal", "Fossil oil",
    "Hydro water reservoir", "Hydro Run-of-River", "Hydro pumped storage",
    "Biomass", "Waste", "Others",
]
# Plants connected through power electronics (inverters).
INVERTER = ["Solar", "Wind onshore"]
OTHER_GEN = ["Other renewables"]


def _col(df, name):
    return df[name] if name in df else pd.Series(0.0, index=df.index)


def build(df):
    """Return one row per 15 minutes with the score features."""
    sync = sum(_col(df, c).clip(lower=0) for c in SYNCHRONOUS)
    inv = sum(_col(df, c).clip(lower=0) for c in INVERTER)
    other = sum(_col(df, c).clip(lower=0) for c in OTHER_GEN)
    gen = (sync + inv + other).replace(0, np.nan)
    trade = _col(df, "Cross border electricity trading")
    load = _col(df, "Load")

    out = pd.DataFrame(index=df.index)
    # Surplus side: too much solar/wind, too few spinning plants
    out["sync_gw"] = sync / 1000
    out["inverter_share"] = inv / gen
    out["export_gw"] = (-trade).clip(lower=0) / 1000
    out["pumping_gw"] = _col(df, "Hydro pumped storage consumption").abs() / 1000
    out["price"] = _col(df, "price")
    # Shortage side: high demand not covered by solar/wind
    out["residual_load_gw"] = (load - inv) / 1000
    out["import_gw"] = trade.clip(lower=0) / 1000
    # Context for the dashboard
    out["solar_gw"] = _col(df, "Solar") / 1000
    out["wind_gw"] = _col(df, "Wind onshore") / 1000
    out["load_gw"] = load / 1000
    out["nuclear_gw"] = _col(df, "Nuclear") / 1000
    out["gas_gw"] = _col(df, "Fossil gas") / 1000
    return out
