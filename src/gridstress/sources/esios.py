"""Fetch data from ESIOS, Red Eléctrica's data platform.

Needs a personal token in the ESIOS_TOKEN environment variable (or in a local .env file).
Docs: https://api.esios.ree.es/
"""
import os
import time

import pandas as pd
import requests

BASE = "https://api.esios.ree.es"
TZ = "Europe/Madrid"


def _load_dotenv():
    path = os.path.join(os.path.dirname(__file__), "..", "..", "..", ".env")
    if os.path.exists(path):
        for line in open(path):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if v.strip() and not os.environ.get(k.strip()):
                    os.environ[k.strip()] = v.strip()


def token():
    _load_dotenv()
    return os.environ.get("ESIOS_TOKEN", "").strip()


def available():
    return bool(token())


def _headers():
    return {
        "Accept": "application/json; application/vnd.esios-api-v1+json",
        "Content-Type": "application/json",
        "x-api-key": token(),
    }


def get(path, params=None, retries=3):
    for attempt in range(retries):
        try:
            r = requests.get(f"{BASE}/{path}", headers=_headers(), params=params or {}, timeout=120)
            r.raise_for_status()
            return r.json()
        except requests.RequestException:
            if attempt == retries - 1:
                raise
            time.sleep(5 * (attempt + 1))


def search_indicators(text):
    """List indicators whose name contains text: [(id, name)]."""
    js = get("indicators", {"text": text})
    return [(i["id"], i["name"]) for i in js.get("indicators", [])]


def indicator(ind_id, start, end, geo_id=None, time_trunc=None):
    """One indicator as a Series (index in Madrid time). start/end ISO strings."""
    params = {"start_date": start, "end_date": end}
    if time_trunc:
        params["time_trunc"] = time_trunc
    js = get(f"indicators/{ind_id}", params)
    vals = js["indicator"]["values"]
    if not vals:
        return pd.Series(dtype=float, name=ind_id)
    df = pd.DataFrame(vals)
    if geo_id is not None and "geo_id" in df:
        df = df[df["geo_id"] == geo_id]
    idx = pd.to_datetime(df["datetime_utc"], utc=True).dt.tz_convert(TZ)
    s = pd.Series(df["value"].values, index=idx, name=ind_id).sort_index()
    return s[~s.index.duplicated(keep="last")]


# ESIOS real-time (5-min, Peninsula) indicator -> Energy-Charts column name,
# so features.build() works the same on both sources.
GRID = {
    1295: "Solar",                              # solar PV
    1294: "Solar thermal",
    551: "Wind onshore",
    549: "Nuclear",
    550: "Fossil gas",                          # combined cycle
    547: "Fossil hard coal",
    548: "Fossil oil",
    546: "Hydro water reservoir",               # all hydro
    555: "Others",                              # cogeneration, waste, biomass, rest
    2078: "Hydro pumped storage consumption",   # negative = pumping
    553: "Cross border electricity trading",    # negative = export
    1293: "Load",                               # real demand, Peninsula
}
PRICE_ES = 600  # day-ahead (SPOT) price, filter geo "España"


def fetch_grid(start, end):
    """5-min Peninsula grid data in MW with Energy-Charts column names + 'price'."""
    cols = {}
    for ind_id, name in GRID.items():
        cols[name] = indicator(ind_id, start, end)
    df = pd.DataFrame(cols)
    # PV + solar thermal together, like the reference year (Energy-Charts "Solar")
    df["Solar"] = df["Solar"].fillna(0) + df.pop("Solar thermal").fillna(0)
    gen = df[["Solar", "Wind onshore", "Nuclear", "Fossil gas", "Fossil hard coal", "Fossil oil",
              "Hydro water reservoir", "Others"]].clip(lower=0).sum(axis=1)
    ren = df[["Solar", "Wind onshore", "Hydro water reservoir"]].clip(lower=0).sum(axis=1)
    df["Renewable share of generation"] = ren / gen * 100

    js = get(f"indicators/{PRICE_ES}", {"start_date": start, "end_date": end})
    pv = pd.DataFrame(js["indicator"]["values"])
    pv = pv[pv["geo_name"] == "España"]
    price = pd.Series(pv["value"].values,
                      index=pd.to_datetime(pv["datetime_utc"], utc=True).dt.tz_convert(TZ)).sort_index()
    price = price[~price.index.duplicated(keep="last")]
    df["price"] = price.reindex(df.index, method="ffill")
    return df.dropna(subset=["Load", "Solar"])
