# GridFlex

[![Tests](https://github.com/rogerrelano/spanish-electricity-grid-stress/actions/workflows/tests.yml/badge.svg)](https://github.com/rogerrelano/spanish-electricity-grid-stress/actions/workflows/tests.yml)
[![Update](https://github.com/rogerrelano/spanish-electricity-grid-stress/actions/workflows/update.yml/badge.svg)](https://github.com/rogerrelano/spanish-electricity-grid-stress/actions/workflows/update.yml)
![License](https://img.shields.io/badge/licence-MIT-blue)

**An hourly stress score for Spain's power grid, a 7-day forecast of it, and a load planner for AI data centers.**

[Live dashboard](https://spanish-electricity-grid-stress.vercel.app) · [Methodology](docs/methodology.md) · [API](#api)

![Campus overview](docs/img/overview.png)

Spain now runs on a lot of solar and wind. The April 2025 blackout showed that a renewable-heavy grid can fail in ways that
"% renewable" figures do not capture, and AI data centers are a large new load that can sometimes move in time.
GridFlex scores grid stress every hour from public data, forecasts it, and turns it into a schedule for the flexible part of a
data center's load. It also checks a site against Spain's hourly clean-power rule for data centers (Royal Decree 1032/2026).

## Features

- **Grid Stress Score (0–100)**, hourly, split into *surplus* stress (too much solar/wind, too few spinning plants) and *shortage* stress.
- **7-day forecast** from weather forecasts, calendar and past scores; gradient-boosted trees, retrained weekly behind a safety gate.
- **Load scheduler** for a flexible data-center partition: ramp limits, checkpoint blocks, 6.2TD tariffs, PPA billing, contracted-capacity guard.
- **Dispatch feed and agent**: HMAC-signed directives and a Slurm/Kubernetes agent with a dead-man switch.
- **Compliance planner** for RD 1032/2026: hourly renewable match, months below 80%, shortfall charge, effect of portfolio mix, battery and flexibility.
- **Backtest** on the days before the 28 April 2025 blackout, cross-checked against Red Eléctrica's corrective actions.

## Results at a glance

| | |
|---|---|
| Blackout replay | Stressed every day from 15 April 2025, 14 days before the blackout (score 92 at 12:30 on the day) |
| Forecast, next day | Error 10.0 vs 11.4 for the best simple guess; ranks the hours of a day at 0.67 (simple: 0.49) |
| Retraining | Weekly beats never, quarterly and monthly at every lead time |
| Flexible scheduling | Saves ~1.8–4.8% of energy cost on a 500 MW campus with 25% flexible load |
| Compliance | Portfolio mix matters more than flexibility: hourly match 64% (70/30 solar/wind) to 81% (30/70) |

Full tables, assumptions and corrections are in [docs/methodology.md](docs/methodology.md).

## How it works

```
Energy-Charts / ESIOS / Open-Meteo
        │  hourly (GitHub Actions)
        ▼
 score + forecast + schedule  ──►  public/data/*.json  ──►  Vercel (dashboard + /api/v1)
        │                                                        │
   models/ (weekly retrain)                              signed feed ► on-site agent
```

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python scripts/update_live.py                                   # fetch data and compute the live score
python scripts/backtest_blackout.py                             # replay April 2025
python3 -m http.server 8000 --bind 127.0.0.1 --directory public # open http://127.0.0.1:8000
python -m pytest tests
```

Optional tokens (`ESIOS_TOKEN`, `ENTSOE_TOKEN`) go in `.env` (see `.env.example`) and in GitHub Actions secrets. Never commit them.

## API

`GET /api/v1?view=dispatch|forecast|nomination&facility_mw=500&firm_mw=200&contracted_mw=480&ppa_share=0.7`

Optional `X-API-Key` header; responses are signed in `X-GridFlex-Signature` when `GRIDFLEX_HMAC_KEY` is set and verified by `scripts/gridflex_agent.py`.
On upstream failure the API returns 503 with a fail-safe of holding firm load.

## Repository layout

```
src/gridstress/   score, features, forecast, scheduler, signing, data sources
scripts/          hourly update, training, backtests, simulations, agent
public/           dashboard and the JSON it reads (served by Vercel)
api/              serverless API
models/           forecast model and retrain log
data/             reference thresholds and hourly history
tests/            pytest suite (run in CI)
docs/             methodology and notes
```

## Limitations

- The score is a stand-in: voltage and reactive-power data, the real cause of the blackout, are not public. It is a warning light, not a prediction.
- Data-center figures are modelled (500 MW campus, 25% flexible, PPA shapes, prices), not metered.
- The compliance planner uses the 2024 national hourly profile as a proxy; a single farm is spikier, so real matching is probably lower.
- The forecast under-predicts peaks and is weak for wind beyond three days.
- RD 1032/2026 is contested and may change.
- A personal project, not operational, legal or investment advice.

## Data sources

[Energy-Charts.info](https://energy-charts.info) (Fraunhofer ISE, CC BY 4.0), [ESIOS](https://www.esios.ree.es) (Red Eléctrica), [Open-Meteo](https://open-meteo.com), [ENTSO-E Transparency](https://transparency.entsoe.eu).

## Licence

MIT, see [LICENSE](LICENSE).
