<h1 align="center">GridFlex</h1>

<p align="center">
  <b>An hourly stress score for Spain's power grid, a 7-day forecast of it, and a load planner for AI data centers.</b>
</p>

<p align="center">
  <a href="https://gridflex-spain.vercel.app">Live dashboard</a> ·
  <a href="docs/methodology.md">Methodology</a> ·
  <a href="#api">API</a>
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white">
  <img alt="scikit-learn" src="https://img.shields.io/badge/scikit--learn-1.6-F7931E?logo=scikitlearn&logoColor=white">
  <img alt="JavaScript" src="https://img.shields.io/badge/JavaScript-vanilla-F7DF1E?logo=javascript&logoColor=black">
  <img alt="Vercel" src="https://img.shields.io/badge/Vercel-static%20%2B%20serverless-000000?logo=vercel&logoColor=white">
  <img alt="GitHub Actions" src="https://img.shields.io/badge/GitHub%20Actions-hourly-2088FF?logo=githubactions&logoColor=white">
  <a href="https://github.com/rogerrelano/gridflex/actions/workflows/tests.yml"><img alt="Tests" src="https://github.com/rogerrelano/gridflex/actions/workflows/tests.yml/badge.svg"></a>
  <img alt="Licence" src="https://img.shields.io/badge/licence-MIT-blue">
</p>

<p align="center"><img src="docs/img/overview.png" alt="GridFlex campus overview" width="860"></p>

## Table of contents

[Overview](#overview) · [Architecture](#architecture) · [Data sources](#data-sources) · [Results](#results) · [Run it](#build--run-locally) · [API](#api) · [Automation](#automation) · [Configuration](#configuration) · [Testing](#testing) · [Deployment](#deployment--rollback) · [Limitations](#limitations) · [Layout](#repository-layout)

## Overview

Spain now runs on a lot of solar and wind. The April 2025 blackout showed that a renewable-heavy grid can fail in ways that
"% renewable" figures do not capture, and AI data centers are a large new load that can sometimes move in time.
GridFlex scores grid stress every hour from public data, forecasts it, and turns it into a schedule for the flexible part of a
data center's load. It also checks a site against Spain's hourly clean-power rule for data centers (Royal Decree 1032/2026).

| Part | What it does |
|---|---|
| **Stress score** | 0–100 per hour, split into *surplus* stress (too much solar/wind, too few spinning plants) and *shortage* stress |
| **7-day forecast** | Gradient-boosted trees on weather forecasts, calendar and past scores; retrained weekly behind a safety gate |
| **Scheduler** | Moves a flexible data-center partition into good hours: ramp limits, checkpoint blocks, 6.2TD tariffs, PPA billing, contracted-capacity guard |
| **Dispatch** | HMAC-signed directives, a Slurm/Kubernetes agent with a dead-man switch, BRP nomination deltas |
| **Compliance planner** | RD 1032/2026: hourly renewable match, months below 80%, shortfall charge, effect of mix, battery and flexibility |
| **Backtest** | Replays April 2025 and cross-checks against Red Eléctrica's corrective actions |

## Architecture

```mermaid
flowchart LR
    cron(["cron-job.org<br/>hourly / daily / weekly"]) -->|workflow_dispatch| ga{{"GitHub Actions"}}

    subgraph SRC["Public data"]
        ec[("Energy-Charts<br/>generation, load, prices")]
        es[("ESIOS<br/>live data, REE forecasts")]
        om[("Open-Meteo<br/>weather forecasts")]
        en[("ENTSO-E<br/>cross-checks")]
    end

    ga --> upd["update_live.py<br/>score, forecast, schedule"]
    ga --> trn["train_forecast.py<br/>weekly retrain + safety gate"]
    ec --> upd
    es --> upd
    om --> upd
    om --> trn
    en -.-> upd

    trn -->|"passes gate"| mdl[("models/<br/>forecast.joblib")]
    mdl --> upd
    upd -->|"commit"| dat[("public/data + data/history<br/>JSON in git")]

    dat -->|"push triggers deploy"| ver["Vercel"]
    ver --> dash["Dashboard<br/>index.html"]
    ver --> api["/api/v1<br/>dispatch, forecast, nomination"]

    user(["Data center operator<br/>(browser)"]) --> dash
    api -->|"HMAC-signed feed"| agt["On-site agent<br/>Slurm / Kubernetes"]
    agt -->|"run, slow down, pause flexible jobs"| cl(["GPU cluster"])

    classDef ext fill:#ede9fe,stroke:#7c3aed,color:#1e1b4b;
    classDef proc fill:#e0f2fe,stroke:#0369a1,color:#0c4a6e;
    classDef store fill:#ecfccb,stroke:#4d7c0f,color:#1a2e05;
    class ec,es,om,en,cron,user,cl ext;
    class upd,trn,api,agt,dash,ver proc;
    class mdl,dat store;
    style SRC fill:#fafafa,stroke:#cbd5e1,color:#334155
```

The site is static files plus one serverless function. GitHub Actions recompute everything and commit it, and Vercel redeploys on each commit, so there are no servers to run. The dotted line is an optional cross-check.

## Data sources

| Source | Used for | Auth |
|---|---|---|
| [Energy-Charts.info](https://energy-charts.info) (Fraunhofer ISE, CC BY 4.0) | Generation, load, cross-border trade, day-ahead price | none |
| [ESIOS](https://www.esios.ree.es) (Red Eléctrica) | Live 5-min data, REE forecasts, installed capacity | `ESIOS_TOKEN` |
| [Open-Meteo](https://open-meteo.com) | Weather forecasts, including those issued *k* days earlier | none |
| [ENTSO-E Transparency](https://transparency.entsoe.eu) | Cross-check for the peer benchmark | `ENTSOE_TOKEN` |

## Results

| | |
|---|---|
| Blackout replay | Stressed every day from 15 April 2025, 14 days before the blackout (score 92 at 12:30 on the day) |
| Forecast, next day | Error 10.0 vs 11.4 for the best simple guess; ranks the hours of a day at 0.67 (simple: 0.49) |
| Retraining | Weekly beats never, quarterly and monthly at every lead time |
| Flexible scheduling | Saves ~1.8–4.8% of energy cost on a 500 MW campus with 25% flexible load |
| Compliance | Portfolio mix matters more than flexibility: hourly match 64% (70/30 solar/wind) to 81% (30/70) |

Tables, assumptions and corrections: [docs/methodology.md](docs/methodology.md).

## Build & run locally

```bash
git clone https://github.com/rogerrelano/gridflex.git && cd gridflex
python3 -m venv .venv && source .venv/bin/activate        # Python 3.11
pip install -r requirements.txt
cp .env.example .env                                       # add your tokens
python scripts/update_live.py                              # fetch data and compute the live score
python scripts/backtest_blackout.py                        # replay April 2025
python3 -m http.server 8000 --bind 127.0.0.1 --directory public   # http://127.0.0.1:8000
python -m pytest tests                                     # run the tests
```

## API

`GET /api/v1?view=dispatch|forecast|nomination&facility_mw=500&firm_mw=200&contracted_mw=480&ppa_share=0.7`

| Behaviour | Detail |
|---|---|
| Auth | Optional `X-API-Key` header when `GRIDFLEX_API_KEYS` is set |
| Signing | `X-GridFlex-Signature` (HMAC-SHA256) when `GRIDFLEX_HMAC_KEY` is set; `scripts/gridflex_agent.py` verifies it |
| Failure | Upstream error returns 503 with a fail-safe: hold the firm baseline |
| Stale data | Responses older than 2 h are flagged and the agent holds firm load |

## Automation

> [!NOTE]
> Merging to `main` redeploys the site on Vercel, and scheduled jobs run whatever is on `main` when they fire. Data commits come from the Actions bot, so pull before you push.

| Workflow | Trigger | Effect |
|---|---|---|
| `update.yml` | hourly; daily; evening (Spain); manual | Live score; simulation and trend; 7-day forecast; commits `public/data` and `data/history` |
| `retrain.yml` | weekly (Mon); manual | Retrains the forecast; a copy trained without the last 28 days must pass the gate or the old model stays |
| `tests.yml` | push, pull request, manual | pytest suite |

## Configuration

| Variable | Where | Purpose |
|---|---|---|
| `ESIOS_TOKEN` | `.env`, Actions secret | ESIOS live data and forecasts (falls back to Energy-Charts) |
| `ENTSOE_TOKEN` | `.env`, Actions secret | ENTSO-E cross-checks |
| `GRIDFLEX_HMAC_KEY` | `.env`, Actions secret, Vercel | Signs the dispatch feed; use the same value everywhere |
| `GRIDFLEX_API_KEYS` | Vercel (optional) | Comma-separated API keys for `/api/v1` |

Never commit `.env` (it is in `.gitignore`).

## Testing

```bash
python -m pytest tests          # CI runs the same command (.github/workflows/tests.yml)
```

The suite covers the scheduler (energy conserved between flat and smart plans, ramp limits, contracted-capacity guard), 6.2TD tariff periods, nomination netting, HMAC signing and tamper checks, agent expiry/replay/clamp, forecast-feature leakage and history integrity.

> [!WARNING]
> `scripts/gridflex_agent.py` controls real load when pointed at a cluster. Run it against the demo feed and a Slurm test partition first, and use `--require-signature` outside demos.

## Deployment & rollback

| Piece | How it ships |
|---|---|
| Dashboard and API | Vercel project `gridflex`, deployed automatically on every push to `main` (including the hourly data commits) |
| Data and forecast | GitHub Actions commit `public/data`, `data/history` and `models/`; Vercel then redeploys |
| Model | Replaced only if the retrain safety gate passes; a rejection keeps the old model and opens an issue |

**Rollback.** Revert the commit on `main`, or promote an earlier deployment in Vercel (Deployments → Promote to production). To go back to a previous model, revert the `model: weekly retrain` commit.

<details>
<summary><b>Troubleshooting</b></summary>

- **Dashboard says data is old.** Check the latest run of *Update grid stress score* in the Actions tab; the dashboard flags data older than 2 h and the agent then holds firm load.
- **Retrain failed.** The safety gate rejected the new model or the data was incomplete; the previous model stays live. Re-run `retrain.yml` with mode `weekly`.
- **API returns unsigned data.** `GRIDFLEX_HMAC_KEY` is missing on Vercel; add it and redeploy.
- **Cron trigger returns 403.** The token lacks *Actions: read and write* on this repository.

</details>

## Conventions

- Branch off `main` and open a pull request; the tests must pass.
- Pull before you push: the Actions bot commits data every hour.
- Never commit `.env`, tokens or keys.
- Do not invent facts about a real site: tariffs, PPA shapes and prices are labelled assumptions in the code.

## Glossary

| Term | Meaning |
|---|---|
| Surplus / shortage stress | The two sides of the score: too much solar/wind for the spinning plants on, or demand not covered |
| Flexible partition | The part of a data center's load (checkpointable training, batch) that can move in time |
| PPA | Power purchase agreement: a long-term contract for renewable output |
| RD 1032/2026 | Spanish decree requiring 80% hourly renewable matching for data centers of 10 MW or more |
| SRAP | Transitional route in the decree with softer hourly targets for sites that can cut to zero on the operator's signal |
| BRP | Balance-responsible party: the trader that nominates the load and pays imbalances |

## Limitations

- The score is a stand-in: voltage and reactive-power data, the real cause of the blackout, are not public. It is a warning light, not a prediction.
- Data-center figures are modelled (500 MW campus, 25% flexible, PPA shapes, prices), not metered.
- The compliance planner uses the 2024 national hourly profile as a proxy; a single farm is spikier, so real matching is probably lower.
- The forecast under-predicts peaks and is weak for wind beyond three days.
- RD 1032/2026 is contested and may change.
- A personal project, not operational, legal or investment advice.

## Repository layout

```
gridflex/
├── src/gridstress/     score, features, forecast, scheduler, signing, data sources
├── scripts/            hourly update, training, backtests, simulations, dispatch agent
├── public/             dashboard (index.html, js/) and the JSON it reads
├── api/                serverless API (v1.js)
├── models/             forecast model and retrain log
├── data/               reference thresholds and hourly history
├── tests/              pytest suite (runs in CI)
├── docs/               methodology and notes
└── .github/workflows/  update, retrain, tests
```

## Licence

MIT, see [LICENSE](LICENSE).
