"""Fetch Spanish grid data from the Energy-Charts API (Fraunhofer ISE).

No API key needed. Data licence: CC BY 4.0, cite "Energy-Charts.info, Fraunhofer ISE".
Docs: https://api.energy-charts.info/
"""
import time

import pandas as pd
import requests

BASE = "https://api.energy-charts.info"
TZ = "Europe/Madrid"


def _get(path, params, retries=6):
    for attempt in range(retries):
        try:
            r = requests.get(f"{BASE}/{path}", params=params, timeout=180)
            if r.status_code == 429:
                retry_after = r.headers.get("Retry-After")
                wait = int(retry_after) if retry_after and retry_after.isdigit() else 10 * (attempt + 1)
                time.sleep(wait)
                continue
            if r.status_code >= 500:
                # server-side outage (502/503/504): wait longer, it often lasts minutes
                if attempt == retries - 1:
                    r.raise_for_status()
                time.sleep(min(30 * (attempt + 1), 120))
                continue
            r.raise_for_status()
            return r.json()
        except requests.RequestException:
            if attempt == retries - 1:
                raise
            time.sleep(5 * (attempt + 1))


def _index(unix_seconds):
    return pd.to_datetime(unix_seconds, unit="s", utc=True).tz_convert(TZ)


def public_power(start, end, country="es"):
    """Generation by type, load and cross-border trade in MW, every 15 minutes.

    start/end: 'YYYY-MM-DD' or ISO timestamps. Negative trade = export.
    """
    js = _get("public_power", {"country": country, "start": start, "end": end})
    data = {p["name"]: p["data"] for p in js["production_types"]}
    return pd.DataFrame(data, index=_index(js["unix_seconds"]))


def day_ahead_price(start, end, bzn="ES"):
    """Day-ahead price in EUR/MWh (hourly before Oct 2025, 15 min after)."""
    js = _get("price", {"bzn": bzn, "start": start, "end": end})
    return pd.Series(js["price"], index=_index(js["unix_seconds"]), name="price")


def fetch(start, end):
    """Generation + price on one 15-minute index."""
    power = public_power(start, end)
    price = day_ahead_price(start, end)
    df = power.join(price.reindex(power.index, method="ffill"))
    return df
