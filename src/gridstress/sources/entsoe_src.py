"""ENTSO-E Transparency Platform (official EU grid data) via entsoe-py.

Needs ENTSOE_TOKEN (env or local .env). Docs: https://transparency.entsoe.eu/
Returns the same shape as energy_charts.public_power(): generation by type (MW), 'Load', 'price'.
"""
import os

import pandas as pd

from gridstress.sources import esios  # reuse the .env loader

TZ = "Europe/Madrid"
# country -> (ENTSO-E country code for generation/load, bidding zone for price)
ZONES = {"es": ("ES", "ES"), "pt": ("PT", "PT"), "fr": ("FR", "FR"),
         "de": ("DE", "DE_LU"), "it": ("IT", "IT_NORD"), "nl": ("NL", "NL")}


def token():
    esios._load_dotenv()
    return os.environ.get("ENTSOE_TOKEN", "").strip()


def available():
    return bool(token())


def fetch(country, start, end):
    from entsoe import EntsoePandasClient

    client = EntsoePandasClient(api_key=token())
    s = pd.Timestamp(start, tz=TZ)
    e = pd.Timestamp(end, tz=TZ) + pd.Timedelta(days=1)
    code, bzn = ZONES[country]
    gen = client.query_generation(code, start=s, end=e)
    if isinstance(gen.columns, pd.MultiIndex):  # (type, Actual Aggregated / Actual Consumption)
        agg = gen.xs("Actual Aggregated", axis=1, level=1, drop_level=True) \
            if "Actual Aggregated" in gen.columns.get_level_values(1) else gen.droplevel(1, axis=1)
        if "Actual Consumption" in gen.columns.get_level_values(1):
            cons = gen.xs("Actual Consumption", axis=1, level=1)
            if "Hydro Pumped Storage" in cons:
                agg["Hydro pumped storage consumption"] = -cons["Hydro Pumped Storage"]
        gen = agg
    gen = gen.T.groupby(level=0).sum().T  # merge duplicate type columns
    gen = gen.resample("h").mean()
    load = client.query_load(code, start=s, end=e)
    load = (load.iloc[:, 0] if isinstance(load, pd.DataFrame) else load).resample("h").mean()
    price = client.query_day_ahead_prices(bzn, start=s, end=e).resample("h").mean()
    df = gen.copy()
    df["Load"] = load
    df["price"] = price
    df.index = df.index.tz_convert(TZ)
    return df
