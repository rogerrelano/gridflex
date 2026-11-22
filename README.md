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

## 7-day forecast (`scripts/train_forecast.py`, `scripts/forecast_live.py`)

Every evening the model forecasts the score for each hour of the next 7 days.

- **Inputs:** weather forecasts for 8 places (sun, wind, heat) from Open-Meteo, calendar, last week's scores.
- **Models:** gradient-boosted trees (scikit-learn): two for the score, one "alarm" classifier for stressed hours.
- **Honest test:** trained on Jan 2024 – Oct 2025, tested on Nov 2025 – Nov 2026.
  Weather inputs are the forecasts Open-Meteo really issued k days before (no peeking at real weather).

| Days ahead | Error: model | Error: best simple guess | Within-day ranking* model / simple | Stressed hours caught: model / simple |
|---|---|---|---|---|
| 1 | 10.6 | 11.4 | 0.65 / 0.49 | 52% / 55% |
| 3 | 11.3 | 13.4 | 0.63 / 0.42 | 51% / 44% |
| 5 | 12.2 | 14.0 | 0.57 / 0.39 | 49% / 35% |
| 7 | 13.1 | 14.2 | 0.48 / 0.38 | 45% / 38% |

Error = mean absolute error in score points. Simple guesses = "same as today" or "average of last 7 days, same hour".
\*Ranking = how well it orders the hours of a day (Spearman), which is what a scheduler needs.
Day 1 alarms are no better than "same as today"; the gain is on days 2–7.

Retrain by hand (about 15 min the first time, data is cached in `.cache/`):

```bash
python scripts/train_forecast.py   # writes models/forecast.joblib + public/data/forecast_eval.json
```

## Data center scheduler (last 12 months)

Made-up 500 MW AI data center: 250 MW always on + up to 250 MW of AI training that can move within each day.
Same energy in both plans. The smart plan fills spare-power, low-price hours first and avoids grid-short hours.

| | Flat plan | Smart plan | Change |
|---|---|---|---|
| Power cost / year | €305M | €270M | **−€35M (−11.5%)** |
| CO₂ / year | 243 kt | 223 kt | **−20 kt (−8%)** |
| Renewable share | 55.8% | 58.2% | +2.4 pts |
| Use in grid-short (stressed) hours | 256 GWh | 165 GWh | −92 GWh (−36%) |

Run: `python scripts/simulate_datacenter.py` (assumptions in `src/gridstress/scheduler.py`).

## How the score works

Two kinds of stress:

| Kind | Pattern | Signals | Data center should |
|---|---|---|---|
| **Surplus** | Lots of solar, few spinning plants (the 28 April pattern) | Low synchronous generation, high solar+wind share, big exports, very low prices, heavy pumping | Run flexible jobs to soak up spare power |
| **Shortage** | Demand not covered by solar/wind | High residual load, high prices, imports | Pause heavy jobs |

1. Each signal → its percentile in the reference year (2024).
2. Weighted sum → raw side score.
3. Raw side score → its percentile in 2024 → mapped to 0–100:

| Score | Level | Meaning |
|---|---|---|
| 0–40 | Calm | The usual 80% of 2024 |
| 40–70 | Busy | Top 20% to top 5% of 2024 |
| 70–100 | Stressed | The most extreme 5% of 2024 |

**Score = the higher of the two sides.** Weights are in `src/gridstress/score.py`. Reference in `data/reference/thresholds.json`.

**Limit:** voltage data (the real cause of the blackout) is not public. The score uses stand-ins.

## Is it getting worse? (`scripts/stress_trend.py`)

| Year | Surplus-stressed time | Negative-price hours | Avg solar+wind share |
|---|---|---|---|
| 2019–2022 | 0–0.1% | 0 | 27–33% |
| 2023 | 1.9% | 109 | 39% |
| 2024 (reference) | 5.0% | 784 | 41% |
| 2025 | 3.0% | 790 | 40% |
| 2026 (to 21 Nov) | **9.7%** | **1,068** | 42% |

The 2025 dip matches the months after the blackout, when Red Eléctrica ran more gas plants (avg spinning plants 16.3 → 17.2 GW).

## Blackout test (`scripts/backtest_blackout.py`)

- 12:30 on 28 April 2025: surplus score **92, stressed**.
- 1–14 April: no stressed days. **From 15 April: stressed every day, 14 days in a row** until the blackout.
- The score gives a two-week warning, but it cannot pick the day: 28 April ranked 4th of 28 April days.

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
