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
# Direct emission factors, tonnes CO2 per MWh (IPCC 2014 median, combustion only, rounded)
CO2_T_PER_MWH = {"gas": 0.37, "coal": 0.95, "oil": 0.70}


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
    # For the data center scheduler
    out["renew_share"] = _col(df, "Renewable share of generation") / 100
    fossil_t = (_col(df, "Fossil gas").clip(lower=0) * CO2_T_PER_MWH["gas"]
                + _col(df, "Fossil hard coal").clip(lower=0) * CO2_T_PER_MWH["coal"]
                + _col(df, "Fossil oil").clip(lower=0) * CO2_T_PER_MWH["oil"])
    out["co2_g_kwh"] = fossil_t / gen * 1000
    return out
