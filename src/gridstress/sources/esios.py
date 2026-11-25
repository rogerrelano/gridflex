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
CAP_SOLAR = [1486]         # installed PV, MW per region, monthly (solar thermal is flat ~2.3 GW, skipped)
CAP_WIND = [1485]          # installed wind
NUCLEAR_AVAIL = 474        # available nuclear power per plant, hourly; includes the plan ahead


def _values(ind_id, start, end):
    js = get(f"indicators/{ind_id}", {"start_date": start, "end_date": end})
    v = pd.DataFrame(js["indicator"]["values"])
    if v.empty:
        return v
    v["t"] = pd.to_datetime(v["datetime_utc"], utc=True).dt.tz_convert(TZ)
    return v


def installed_capacity(start, end):
    """Monthly installed solar and wind (GW, all regions summed), month start index."""
    out = {}
    for name, ids in (("solar_cap_gw", CAP_SOLAR), ("wind_cap_gw", CAP_WIND)):
        total = None
        for i in ids:
            parts = []
            s, e = pd.Timestamp(start), pd.Timestamp(end)
            while s <= e:  # ESIOS errors on long ranges for these series: ask 2 months at a time
                ce = min(s + pd.DateOffset(months=2) - pd.Timedelta(days=1), e)
                try:
                    v = _values(i, s.strftime("%Y-%m-%dT00:00"), ce.strftime("%Y-%m-%dT23:59"))
                    if not v.empty:
                        parts.append(v)
                except requests.HTTPError:
                    pass
                s = ce + pd.Timedelta(days=1)
            v = pd.concat(parts)
            s = v.groupby("t")["value"].sum() / 1000
            total = s if total is None else total.add(s, fill_value=0)
        out[name] = total
    return pd.DataFrame(out).sort_index()


def ree_forecasts(start, end):
    """REE day-ahead demand (460) and wind (541) forecasts, hourly MW, peninsular. Used for next-day features.
    NOTE: ESIOS history may hold the latest forecast rather than the one issued at the time."""
    out = {}
    for name, i in (("dem_fc_mw", 460), ("wind_fc_mw", 541)):
        parts = []
        s, e = pd.Timestamp(start), pd.Timestamp(end)
        while s <= e:
            ce = min(s + pd.DateOffset(months=6), e)
            parts.append(indicator(i, s.strftime("%Y-%m-%dT00:00"), ce.strftime("%Y-%m-%dT23:59")))
            s = ce + pd.Timedelta(days=1)
        v = pd.concat(parts)
        out[name] = v[~v.index.duplicated()].resample("h").mean()
    return pd.DataFrame(out)


def nuclear_available(start, end):
    """Hourly available nuclear power (GW), summed over plants. Future hours = the plan."""
    parts = []
    s, e = pd.Timestamp(start), pd.Timestamp(end)
    while s <= e:
        ce = min(s + pd.DateOffset(months=3), e)
        v = _values(NUCLEAR_AVAIL, s.strftime("%Y-%m-%dT00:00"), ce.strftime("%Y-%m-%dT23:59"))
        if not v.empty:
            parts.append(v)
        s = ce + pd.Timedelta(days=1)
    v = pd.concat(parts)
    per_plant = v.pivot_table(index="t", columns="geo_name", values="value", aggfunc="last").sort_index()
    return (per_plant.ffill().sum(axis=1) / 1000).rename("nuclear_avail_gw")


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
