# ⚡ Grid Stress Score – Spain

Side project: Spain grid stress score and AI data-center planner.

How stressed is Spain's power grid right now, and what should an AI data center do about it?

## What it does

| Step | Part | What it does |
|---|---|---|
| 1 | Read | Pulls Spanish grid data every hour (15-min values) |
| 2 | Score | Gives the grid a stress score from 0 to 100 |
| 3 | Advise | Tells a data center to run, slow down or pause heavy AI jobs |
| 4 | Test | Runs the score on the days before the 28 April 2025 blackout |
| 5 | Show | Publishes a dashboard on Vercel |

Coming next: forecast of tomorrow's score (ML + weather).

## Data center scheduler (first result, last 12 months)

Made-up 500 MW AI data center: 250 MW always on + up to 250 MW of AI training that can move within each day.
Same energy in both plans. The smart plan fills spare-solar, low-price hours first and avoids grid-short hours.

| | Flat plan | Smart plan | Change |
|---|---|---|---|
| Power cost / year | €305M | €270M | **−€35M (−11%)** |
| CO₂ / year | 243 kt | 223 kt | **−21 kt (−8%)** |
| Renewable share | 55.8% | 58.2% | +2.4 pts |
| Use in grid-short hours | 1,084 GWh | 804 GWh | −280 GWh |
| Spare solar soaked up | 854 GWh | 1,060 GWh | +207 GWh |

Run: `python scripts/simulate_datacenter.py` (assumptions in `src/gridstress/scheduler.py`).

## How the score works

Two kinds of stress:

| Kind | Pattern | Signals | Data center should |
|---|---|---|---|
| **Surplus** | Lots of solar, few spinning plants (the 28 April pattern) | Low synchronous generation, high solar+wind share, big exports, very low prices, heavy pumping | Run flexible jobs to soak up spare solar |
| **Shortage** | Demand not covered by solar/wind | High residual load, high prices, imports | Pause heavy jobs |

Each signal is turned into a 0–1 value using its percentile in a reference year (2024).
Weighted sum × 100 = side score. **Score = the higher of the two sides.**

| Score | Level |
|---|---|
| 0–40 | Calm |
| 40–70 | Busy |
| 70–100 | Stressed |

Weights are in `src/gridstress/score.py`. Reference percentiles are in `data/reference/thresholds.json`.

**Limit:** voltage data (the real cause of the blackout) is not public. The score uses stand-ins.

## Blackout test (first result)

At 12:30 on 28 April 2025 the surplus score was **95** (stressed). Only **5%** of April 2025 slots were as high.
But many April days scored just as high (28 April ranked 4th of 28), including 16, 22 and 24 April,
the days with voltage swings named in later reports. The score flags risky conditions. It cannot pick the exact day.

## Project structure

```
spanish-electricity-grid-stress/
├── src/gridstress/
│   ├── sources/energy_charts.py   # data download (no key needed)
│   ├── features.py                # raw MW -> score signals
│   └── score.py                   # the stress score
├── scripts/
│   ├── build_reference.py         # 2024 percentiles (run once)
│   ├── update_live.py             # hourly: fetch, score, write JSON
│   └── backtest_blackout.py       # April 2025 test
├── data/
│   ├── reference/thresholds.json
│   └── history/YYYY-MM.csv        # grows every hour
├── public/                        # Vercel serves this folder
│   ├── index.html                 # dashboard
│   └── data/*.json                # written by the scripts
└── .github/workflows/update.yml   # hourly GitHub Action
```

## How it runs

```
GitHub Action (every hour) -> update_live.py -> commit public/data + data/history -> Vercel redeploys dashboard
```

## Run locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python scripts/update_live.py          # live score
python scripts/backtest_blackout.py    # blackout test
python3 -m http.server 8000 --bind 127.0.0.1 --directory public   # open http://127.0.0.1:8000
```

Tokens (ESIOS, ENTSO-E) go in `.env` locally and in GitHub **Settings → Secrets → Actions**. Never commit them.

## Data sources

- [Energy-Charts.info](https://energy-charts.info), Fraunhofer ISE – generation, load, cross-border trade, day-ahead price (CC BY 4.0)
- [ESIOS](https://www.esios.ree.es), Red Eléctrica – live 5-min data, used first when `ESIOS_TOKEN` is set (falls back to Energy-Charts)
- Planned: ENTSO-E Transparency, Open-Meteo
