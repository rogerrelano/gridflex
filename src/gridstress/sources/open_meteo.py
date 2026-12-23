"""Weather forecasts from Open-Meteo (free, no key). Data licence: CC BY 4.0.

- past_forecasts(): what the forecast SAID 1..7 days before each hour (Previous Runs API).
  Training on these (not on real weather) avoids "seeing the future".
- forecast(): today's forecast for the next 8 days, for the live prediction.
Docs: https://open-meteo.com/en/docs/previous-runs-api
"""
import os
import time

import pandas as pd
import requests

TZ = "Europe/Madrid"
PREV = "https://previous-runs-api.open-meteo.com/v1/forecast"
LIVE = "https://api.open-meteo.com/v1/forecast"
LEADS = range(1, 8)

# point: (lat, lon, variables) - solar belt, wind areas and big cities (demand)
POINTS = {
    "badajoz":   (38.88, -6.97, ["shortwave_radiation"]),
    "sevilla":   (37.39, -5.98, ["shortwave_radiation", "temperature_2m"]),
    "madrid":    (40.42, -3.70, ["shortwave_radiation", "temperature_2m"]),
    "albacete":  (38.99, -1.86, ["shortwave_radiation", "wind_speed_100m"]),
    "zaragoza":  (41.65, -0.88, ["wind_speed_100m"]),
    "burgos":    (42.34, -3.70, ["wind_speed_100m"]),
    "coruna":    (43.36, -8.41, ["wind_speed_100m"]),
    "barcelona": (41.39, 2.17, ["temperature_2m"]),
}
SHORT = {"shortwave_radiation": "rad", "wind_speed_100m": "wind", "temperature_2m": "temp"}
CACHE = os.path.join(os.path.dirname(__file__), "..", "..", "..", ".cache", "open_meteo")


def _chunks(start, end, months=4):
    s, e = pd.Timestamp(start), pd.Timestamp(end)
    while s <= e:
        ce = min(s + pd.DateOffset(months=months) - pd.Timedelta(days=1), e)
        yield s.strftime("%Y-%m-%d"), ce.strftime("%Y-%m-%d")
        s = ce + pd.Timedelta(days=1)


def _get(url, params, retries=6):
    for attempt in range(retries):
        try:
            r = requests.get(url, params=params, timeout=(20, 180))
            if r.status_code == 429:
                time.sleep(60)
                continue
            r.raise_for_status()
            return r.json()
        except requests.RequestException:
            if attempt == retries - 1:
                raise
            time.sleep(min(30 * (attempt + 1), 120))  # up to ~7 min in total: rides out a short Open-Meteo outage
    raise RuntimeError("Open-Meteo: too many retries")


def _frame(js):
    h = pd.DataFrame(js["hourly"])
    h.index = pd.DatetimeIndex(pd.to_datetime(h.pop("time"))).tz_localize(TZ, ambiguous="NaT", nonexistent="NaT")
    return h[h.index.notna()]


def past_forecasts(start, end):
    """Hourly table: columns like 'rad_madrid_d3' = forecast for that hour made 3 days before."""
    os.makedirs(CACHE, exist_ok=True)
    parts = []
    for name, (lat, lon, vs) in POINTS.items():
        path = os.path.join(CACHE, f"prev_{name}_{start}_{end}.pkl")
        if os.path.exists(path):
            parts.append(pd.read_pickle(path))
            continue
        hourly = [f"{v}_previous_day{d}" for v in vs for d in LEADS]
        chunks = []
        for cs, ce in _chunks(start, end):
            cpath = os.path.join(CACHE, f"prev_{name}_{cs}_{ce}.pkl")
            if os.path.exists(cpath):
                chunks.append(pd.read_pickle(cpath))
                continue
            js = _get(PREV, {"latitude": lat, "longitude": lon, "hourly": ",".join(hourly),
                             "start_date": cs, "end_date": ce, "timezone": TZ})
            c = _frame(js)
            c.to_pickle(cpath)
            chunks.append(c)
            print(f"  weather {name} {cs}..{ce}", flush=True)
            time.sleep(2)
        h = pd.concat(chunks)
        h = h[~h.index.duplicated()]
        h.columns = [f"{SHORT[c.split('_previous_day')[0]]}_{name}_d{c.split('_previous_day')[1]}" for c in h.columns]
        h.to_pickle(path)
        parts.append(h)
    out = pd.concat(parts, axis=1)
    return out[~out.index.duplicated()]


def forecast(days=8):
    """Hourly table for the next days: columns like 'rad_madrid' (latest forecast)."""
    parts = []
    for name, (lat, lon, vs) in POINTS.items():
        js = _get(LIVE, {"latitude": lat, "longitude": lon, "hourly": ",".join(vs),
                         "forecast_days": days, "timezone": TZ})
        h = _frame(js)
        h.columns = [f"{SHORT[c]}_{name}" for c in h.columns]
        parts.append(h)
    out = pd.concat(parts, axis=1)
    return out[~out.index.duplicated()]


def weather_columns():
    return [f"{SHORT[v]}_{name}" for name, (_, _, vs) in POINTS.items() for v in vs]
