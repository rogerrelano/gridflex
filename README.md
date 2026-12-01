# GridFlex: Spain grid stress score and AI data-center load planner

**Live dashboard:** https://spanish-electricity-grid-stress.vercel.app

A side project that asks one question: *when the Spanish grid is under strain, what should a large AI data center do about it?*
It scores how stressed the peninsular grid is every hour (0–100), forecasts that score a week ahead, and turns it into
a schedule for the flexible part of a data center's load. Since November 2026 it also checks a site against Spain's new
hourly clean-power rule for data centers (Royal Decree 1032/2026).

I built it out of curiosity. Spain now runs on a lot of solar and wind, the April 2025 blackout showed that a renewable-heavy
grid can fail in ways that headline "% renewable" figures do not capture, and AI data centers are a large new load that,
unlike most, can sometimes move in time. Everything runs on public data, hourly, with no servers to maintain.

![Campus overview in the dashboard](docs/img/overview.png)

## Contents

- [What it does](#what-it-does)
- [How it runs](#how-it-runs)
- [Quick start](#run-locally)
- [Forecast, validation and findings](#7-day-forecast-scriptstrain_forecastpy-scriptsforecast_livepy)
- [Scheduler and dispatch agent](#data-center-scheduler--enterprise-dispatch-srcgridstressschedulerpy-scriptsgridflex_agentpy)
- [Compliance planner (RD 1032/2026)](#compliance-planner-rd-10322026-publicjscompliancejs)
- [API](#live-facility-api-apiv1js-vercel-serverless-no-dependencies)
- [Limitations](#limitations)
- [Data sources and licence](#data-sources)

## What it does

| Step | Part | What it does |
|---|---|---|
| 1 | Read | Pulls Spanish grid data every hour (15-min values) from Energy-Charts and ESIOS |
| 2 | Score | Gives the grid a stress score from 0 to 100, split into *surplus* stress (too much solar/wind, too few spinning plants) and *shortage* stress |
| 3 | Forecast | Predicts the score for each hour of the next 7 days (gradient-boosted trees, retrained weekly behind a safety gate) |
| 4 | Advise | Tells a data center to run, slow down or pause flexible AI jobs, with a signed feed and a Slurm/Kubernetes agent |
| 5 | Comply | Checks a site against the 80% hourly renewable-matching rule and shows what portfolio, battery and flexibility change |
| 6 | Test | Replays the days before the 28 April 2025 blackout and checks the score against Red Eléctrica's own corrective actions |
| 7 | Show | Publishes a dashboard on Vercel, rebuilt every hour by GitHub Actions |

## 7-day forecast (`scripts/train_forecast.py`, `scripts/forecast_live.py`)

Every evening the model forecasts the score for each hour of the next 7 days.

- **Inputs:** weather forecasts for 8 places (sun, wind, heat) from Open-Meteo, calendar with all national
  holidays, last week's scores. The score models also get **expected solar and wind GW**
  (forecast sun/wind × installed capacity from ESIOS), because Spain's solar grew from 30 to 57 GW since 2024.
- **REE next-day forecasts (new):** for the 1-day-ahead rows the score models also get REE's own demand and wind forecasts and the resulting net load (demand − wind − expected solar). On the 28-day holdout this cut next-day error from 11.2 to 10.5 and raised the ranking from 0.63 to 0.68 (a monthly rolling test gave 8.9 → 8.4). Caveat: ESIOS history may hold the latest forecast rather than the one issued at the time, so the gain may be somewhat smaller live.
- **Models:** gradient-boosted trees (scikit-learn): two for the score, one "alarm" classifier for stressed hours.
- **Honest test:** rolling, Nov 2025 to Nov 2026: train on everything before each period, test on it. The table below
  used quarterly periods; the monthly full retrain now re-runs it with weekly periods and refreshes `forecast_eval.json`.
  Weather inputs are the forecasts Open-Meteo really issued k days before (no peeking at real weather).
- **Retrained every week** with a safety gate (`.github/workflows/retrain.yml`, see *Retraining* below).

| Days ahead | Error: model | Error: best simple guess | Within-day ranking* model / simple | Stressed hours caught: model / simple |
|---|---|---|---|---|
| 1 | 10.0 | 11.4 | 0.67 / 0.49 | 67% / 55% |
| 3 | 10.9 | 13.4 | 0.63 / 0.42 | 65% / 44% |
| 5 | 11.9 | 14.0 | 0.57 / 0.39 | 62% / 35% |
| 7 | 12.9 | 14.2 | 0.49 / 0.38 | 59% / 38% |

Error = mean absolute error in score points. Simple guesses = "same as today" or "average of last 7 days, same hour".
\*Ranking = how well it orders the hours of a day (Spearman), which is what a scheduler needs.
About half of the alarms are right (precision 45–53%).

### What helped and what did not (`scripts/compare_features.py`, same rolling test, all leads)

| Variant | Error | Alarm F1 | Ranking |
|---|---|---|---|
| A: weather + calendar + past scores | 11.54 | 0.559 | 0.582 |
| A + expected solar/wind GW | **11.36** | 0.525 | **0.588** |
| A + available nuclear (planned outages) | 11.53 | 0.543 | 0.586 |
| A + post-blackout flag | 11.59 | 0.519 | 0.583 |
| A + all of the above | 12.24 | 0.493 | 0.516 |

Lessons: the biggest gain came from **retraining often** (vs. one model trained once),
not from new inputs. Past scores already carry most of the trend. Expected solar/wind GW helps the score
a little, so the score models use it; the alarm works best without extras. Nuclear outages and a
post-blackout flag did not help. Adding everything made it worse (too many trend-like inputs).

### Retraining: how often, and the safety gate

Each retrain fits the models from scratch on all hours since 1 Jan 2024 (expanding window, fixed
hyper-parameters); the alarm threshold is re-tuned on the last 92 days. A fit takes about 10 seconds.
Same rolling year (Nov 2025–Nov 2026), only the retraining cadence changes (score models):

| Retrain | Next-day error | Ranking | Stressed hours caught | 7-day error | Fits / year |
|---|---|---|---|---|---|
| Never (model from Nov 2025) | 10.78 | 0.64 | 28% | 13.25 | 1 |
| Quarterly | 10.04 | 0.67 | 37% | 12.92 | 5 |
| Monthly | 9.93 | 0.68 | 42% | 12.92 | 13 |
| **Weekly** | **9.41** | **0.70** | **46%** | **11.98** | 56 |

Weekly wins at every lead time and in 9 of 13 months, so production retrains **every Monday**.
A retrain can also make things worse (April 2026: the monthly model was worse than the older quarterly one),
so before a new model replaces the live one it must pass a **gate**: a copy trained without the last 28 days
is scored on them; predictions must be finite and not flat, the holdout must be complete, and the next-day
error must stay under an absolute ceiling (16) and within 1.25× the median of recent retrains
(`models/retrain_log.csv`). If it fails, the old model stays and the job fails visibly. The first run of each
month also re-runs the full weekly rolling backtest and refreshes `public/data/forecast_eval.json`.

```bash
python scripts/train_forecast.py                 # full backtest + gate + save (~30 min, data cached in .cache/)
python scripts/train_forecast.py --mode weekly   # gate + save only (a few minutes)
python scripts/train_forecast.py --force         # save even if the gate fails (after checking the data)
```

## Does the score match real grid trouble? (`scripts/validate_voltage.py`)

Outside check against Red Eléctrica's own actions: the energy it orders up day-ahead to fix
grid-security problems ("technical constraints, phase I", ESIOS 701), and the part for
**voltage control** (ESIOS 1794). The score is computed on the **market schedule (PBF)**, the mix *before*
those fixes. (On the real mix the test is circular: when Red Eléctrica adds many plants, the hour no
longer looks stressed. That version is in the JSON too and shows exactly this effect.)

| Period | Fixes ordered, calm hours | Fixes ordered, stressed hours | Rank correlation |
|---|---|---|---|
| All fixes, before blackout | 454 MW | **747 MW (+65%)** | 0.37 |
| All fixes, after blackout | 759 MW | 790 MW (+4%) | 0.17 |
| Voltage-control fixes, before blackout | 296 MW | 227 MW (−23%) | 0.08 |
| Voltage-control fixes, after blackout | 386 MW | **488 MW (+26%)** | 0.20 |

Reading:
1. When our score says "surplus stress", Red Eléctrica does order more fixes: the score points at real trouble.
2. Before the blackout, voltage-control orders did **not** rise in those hours. After it, they do (+26%).
   This matches the official finding that voltage control was the weak point.
3. After the blackout Red Eléctrica runs a reinforced mode with many fixes in all hours, so the gap shrinks.
4. Correlations are moderate (0.2–0.4): the score is a stand-in for voltage risk, not a measurement of it.

## Peer benchmark (`scripts/peer_benchmark.py`)

The stress score is in GW and calibrated on Spain, so other countries get size-free measures (hourly):
"blackout-like hours" = solar+wind ≥ 70% of generation **and** spinning plants < 40% of demand
(Spain at 12:30 on 28 April 2025: 70% and ~38%). Border support = 95th percentile of net
import/export as a share of demand.

| 2026 (to 21 Nov) | Solar+wind share | Blackout-like hours | Negative-price hours | Border support |
|---|---|---|---|---|
| **Spain** | 42% | **380** (2025: 32) | 955 | **0.20 (lowest)** |
| Portugal | 43% | 1,320 | 923 | 0.71 |
| Germany | 47% | 1,524 | 497 | 0.25 |
| Italy | 26% | 207 | 14 | 0.32 |
| France | 16% | 0 | 677 | 0.43 |
| Netherlands | 19% | 0 | 415 | 0.43 |

Reading: Spain is not the most extreme on solar/wind alone (Germany and Portugal have more such hours),
but its blackout-like hours grew 12× in one year and it has the **weakest help from neighbours**.
Portugal leans on Spain (it went dark with it). Net flows understate Germany's gross border capacity.
Limit: some rooftop solar is missing in the Netherlands data. Source: Energy-Charts (based on ENTSO-E).
**Cross-checked** for Spain 2024–2026 against the official ENTSO-E API (`--source entsoe`): same values
(e.g. 2025 blackout-like hours 31 vs 32, negative-price hours 783 vs 783). ENTSO-E is much slower
(~7 min per country-year), so Energy-Charts stays the default.

## Planning a week ahead with the forecast (`scripts/simulate_week.py`)

Same data center, test period Nov 2025 – Nov 2026 (forecast never trained on it). Forecast plans see only
forecast scores, not prices; costs use real prices.

| Plan | Cost saving vs flat | CO₂ saving | Use in grid-short hours |
|---|---|---|---|
| Plan tomorrow with the 1-day forecast | 3.9% | 3.5% | −15% |
| **Plan Mon–Sun with the 7-day forecast** | **4.2% (≈ €19M/yr)** | **4.1%** | **−16%** |
| Plan each day knowing the future (upper bound) | 4.0% | 3.7% | −16% |
| Plan each week knowing the future (upper bound) | 4.6% | 4.5% | −17% |

Base case: **25% of the site is flexible** (125 of 500 MW; 375 MW firm inference and SLA load). Earlier versions assumed 50%,
which is more than public evidence supports (Duke 2025: curtailment ~0.25–1% of hours; Phoenix demo 2025: −25% for 3 h),
so savings roughly halved. Reading: the forecast captures about 91% of what a perfect one would; most of the value is moving
batch work into the sunny midday hours, which repeats every day.

## Data center scheduler & enterprise dispatch (`src/gridstress/scheduler.py`, `scripts/gridflex_agent.py`)

Modeled 500 MW hyperscale AI campus in Spain: **375 MW firm** (inference, SLAs, cooling) and **125 MW flexible** (checkpointable training, fine-tuning, batch), i.e. 25% flexible.

### Operational & Physical Modeling
- **Physical Ramp Governor**: Substation transformer OLTC and chiller loop thermal inertia protected with trapezoidal ramp limiting (≤ 20–25 MW/min, max 85 MW/h).
- **Distributed Checkpoint Resilience**: Models 4% transition overhead (barrier synchronization flush before pre-drain throttle) and enforces ≥ 3-hour contiguous execution windows.
- **Spanish 6.2TD Access Tariffs & Levies**: Incorporates CNMC transmission access charges (P1 peak hours: ~€41/MWh down to P6 valley hours: ~€6.9/MWh) plus capacity payments and FNSSE levies.
- **Enterprise Hybrid Supply Structure**: Evaluates both 100% merchant spot exposure and enterprise hybrid contracts (70% long-term solar PPA @ €38/MWh + 30% day-ahead spot + balancing buffer).

| Supply Model | Baseline Cost / yr | Smart Cost / yr | Cost Saved | Delivered Rate Discount | CO₂ Avoided | Checkpoint Overhead |
|---|---|---|---|---|---|---|
| **Enterprise Hybrid (70% PPA + 6.2TD Tariffs)** | €295.0M (€74.8/MWh) | €289.6M | **−€5.4M (−1.8%)** | **−€1.3/MWh** | **−10.1 kt (−3.7%)** | 7.7 GWh |
| 100% OMIE Wholesale Spot | €370.3M (€93.9/MWh) | €352.7M | **−€17.6M (−4.8%)** | **−€4.4/MWh** | **−10.1 kt (−3.7%)** | 7.7 GWh |

Reading: with a realistic flexible share the **energy-cost saving is modest** (a PPA customer has only 30% of its energy exposed to spot
prices). The stronger case for flexibility is **regulatory compliance and grid-friendliness** (see *Compliance planner*), not the power bill.

**History of this table.** The first versions showed −€25.5M / −€55.0M, caused by a bug (the smart plan delivered 5.5% less energy than the flat one);
fixed on 25 Nov 2026. The figures above also use the 25% flexible base case (previously 50%).

### Contracted capacity & BRP nomination
- **Capacity guard**: `plan()` never schedules firm + flexible load above `contracted_mw` (potencia contratada).
  Soaking surplus pushes load to the limit exactly in zero/negative-price hours, where an over-contract peak is
  most tempting and most expensive. Clipped energy is reported in `scheduler.json → capacity_guard`.
- **Nomination deltas** (`scripts/build_nomination.py`, runs hourly → `public/data/nomination.json`): the trader
  nominated a flat profile day-ahead; every hour the plan deviates must be re-traded on the intraday continuous
  market (MIC) before gate closure (60 min before delivery) or it settles as an imbalance (desvío). Each row
  carries nominated MWh, planned MWh, delta, BUY/SELL, gate closure and the exposure if untraded.

### Production Slurm & Kubernetes Daemon (`scripts/gridflex_agent.py`)
Includes a production-grade dispatch daemon featuring:
1. **Hardware Watchdog / Dead-Man Switch**: 30-minute heartbeat timeout failsafe returning cluster to 200 MW firm baseline.
2. **Cryptographic Payload Verification**: verifies HMAC-SHA256 on the `X-GridFlex-Signature` header of `/api/v1`
   responses, or on the embedded `security` block of `/data/dispatch_recommendation.json`. The key comes from
   `GRIDFLEX_HMAC_KEY`. With `--require-signature`, unsigned or tampered directives are rejected and the agent holds
   its setpoint until the watchdog falls back to firm load. Without the server key, the published payload says
   `"signed": false` instead of carrying a fake signature.
4. **Stale-feed guard**: `/api/v1` flags data older than 2 h; the agent then holds firm load.
3. **Graceful Workload Pre-drain**: Emits `scontrol notify` warning 10 minutes prior to partition state changes, allowing PyTorch/Megatron-LM workers to flush checkpoints to high-performance parallel file systems.

Run: `python scripts/simulate_datacenter.py` (assumptions in `src/gridstress/scheduler.py`).

## Exploratory: 2030 PNIEC scenario (`scripts/simulate_2030.py`, no longer in the dashboard)

Kept as context (surplus grows, flexibility is a contribution not a cure). It is **not** part of the product: a data center does not decide the national mix. The browser sliders were removed.

Spain's 2030 targets under the official PNIEC:
- Solar PV: **76 GW** (2.5× 2024 capacity)
- Wind: **62 GW** (2.0× 2024 capacity)
- Nuclear: **5.0 GW** (approx −30% as Almaraz retirements begin)
- Storage: **22 GW** (12 GW utility BESS + 10 GW pumped hydro)
- AI Data Centers: **3.0 GW** grid connection requests (Madrid, Aragón)

| Metric | 2024 Baseline | 2030 Unmanaged (No Storage) | 2030 PNIEC Standard (Flat DC) | 2030 GridFlex AI (Flexible DC) |
|---|---|---|---|---|
| Surplus-stressed time | 5.0% | 26.9% | 27.3% | **27.1%** |
| Clean energy curtailment | 0.45 TWh | 35.7 TWh | 25.1 TWh | **23.9 TWh (−1.15 TWh)** |
| 3 GW DC power bill / yr | €229M (scale ref) | €1,319M | €1,112M | **€1,094M (−€17.3M / −1.6%)** |
| DC average electricity rate | €87.1 / MWh | €62.6 / MWh | €52.7 / MWh | **€51.9 / MWh** |
| DC clean energy share | 55.8% | 68.8% | 68.8% | **70.9%** |

Reading:
1. Under 2030 PNIEC conditions, Spain's solar output peaks over 50 GW, generating massive midday surpluses exceeding national demand by >25 GW.
2. Even with 22 GW of storage, 25.1 TWh of clean solar/wind would be curtailed (wasted) annually.
3. Flexible AI data centers (1.5 GW firm + 1.5 GW flexible) soak up **1.15 TWh of would-be curtailed clean power** and cut the bill by about **€17M/yr (1.6%)** versus the same energy at a flat profile. The 2030 price is a stylised synthetic formula (solar depresses it, stress raises it), not a market forecast, so read the € as an order of magnitude.

**Correction (25 Nov 2026).** Earlier versions claimed −€295M (−21.2%): the flat scenarios were billed at 3.0 GW while the grid model and the smart plan use 2.4 GW average, so the two bills covered different energy.

Run: `python scripts/simulate_2030.py` (writes `public/data/scenario_2030.json`).

`scripts/export_profile.py` writes the 2024 hourly profile (`public/data/profile_2024_hourly.json`), reused by the compliance planner.

## Compliance planner (RD 1032/2026) (`public/js/compliance.js`)

Royal Decree 1032/2026 (BOE 21 Nov 2026, in force 22 Nov) conditions grid access for data centers of ≥ 10 MW on (1) 80% of annual
consumption from new renewables (PPA/self-consumption) and (2) hourly correlation: each hour backed ≥ 80% by renewable
generated in that hour (directly or via storage); shortfalls are charged (art. 9.3) €2/5/8/11/16 per MWh of **all** energy used in the month, by the month's mean hourly deviation
(an hour backed ≥ 80% counts 0%, an hour with no renewable backing 100%, linear in between). A transitional five-year route (SRAP)
softens the hourly target (60% in P1 hours to 2028, then 70% P1 / 60% P2) for sites that can cut to zero on the operator's signal. The decree is contested
(industry appeals, general election on 29 Nov 2026).

The planner takes the site's portfolio (PPA size, solar/wind mix, battery) and flexible share, shifts the flexible partition day by day
into the hours the portfolio produces most (within ramp limits, same total energy) and reports the hourly match, months below target,
the shortfall charge under the BOE rule (the bracket makes it step-like: flexibility only lowers it when a month drops a bracket) and an SRAP back-up calculation. Proxy: the 2024 national hourly profile (a single farm is spikier, so real
matching is probably lower).

Annual hourly match, 500 MW site, PPA = 100% of load (national-profile proxy):

| Portfolio | Flat | 25% flexible | 50% flexible |
|---|---|---|---|
| 70% solar / 30% wind | 64% | 68% | 73% |
| 50% / 50% | 75% | 78% | 81% |
| 30% solar / 70% wind | 81% | 83% | 83% |

Findings: portfolio mix matters more than flexibility; flexibility adds ~1.5 points per 10% of flexible load and is the cheapest
last few points near the threshold; a 10%-flexible colocation hall gains ~1 point. Flexibility complements PPAs and batteries.

## Live facility API (`api/v1.js`, Vercel serverless, no dependencies)

```
GET /api/v1?view=dispatch|forecast|nomination&facility_mw=500&firm_mw=200&contracted_mw=480&ppa_share=0.7&hours=48
```

- Tailors the hourly data to one facility: setpoint, ramp minutes from `current_mw`, tariff period, delivered rate.
- `X-API-Key` required when `GRIDFLEX_API_KEYS` (comma-separated) is set in Vercel; otherwise demo mode.
- Response body signed in `X-GridFlex-Signature` when `GRIDFLEX_HMAC_KEY` is set.
- Upstream failure → `503` with `fail_safe: HOLD_FIRM_BASELINE`.
- Mutual TLS is out of scope for a static/serverless deployment: API keys + HMAC cover authentication and
  integrity for the pilot. mTLS would sit in front of a dedicated API server or a zero-trust proxy.

## Dashboard (`public/index.html`)

One illustrative hyperscale campus in Aragón (size and flexible share are edited in the header; every view follows).
First screen, **Campus overview**: compliance first. Month-so-far hourly match (flat load vs flexible load planned), forecast for the
next 7 days, indicative penalty exposure, a chart of forecast portfolio output vs campus load, and three actions (run flexible jobs in
these windows; grid tight, do not add load; weakest days). Below it, the grid signal now, the power-bill saving (secondary) and
**can I trust it**: quality of the generation forecast (what the portfolio will produce) and of the grid-tightness forecast.
Tabs: Campus overview · **Compliance planner** (RD 1032/2026) · Workload Queue (flexible jobs placed where the portfolio is forecast to
produce most, outside tight grid hours, within contracted capacity; drag-and-drop Gantt, BRP nomination table + CSV, savings calculator) ·
API & Slurm · Research Evidence (embedded; grid-stress validation + compliance table). Alerts open as a side drawer.

**Portfolio forecast** (`scripts/build_site_view.py` -> `public/data/site_view.json`, hourly): actual national solar/wind output (stand-in for
the PPA plants' shape) and a 7-day forecast of the same shape from weather forecasts (solar: radiation at four points; wind: capped, cubed
100 m wind at four points), mapped to normalised output by an isotonic fit stored in `data/reference/site_shape.json`. Validation (fit on
2025-11 to 2026-05, tested after): next-day correlation 0.97 solar, 0.82 wind; at 7 days solar 0.97, wind 0.59, only slightly better than the
climatological mean for wind. The planner and the queue use it; the month-so-far view is simulated from actual national output, not metered.
A design brief for reviewing the dashboard is in `docs/ux_audit_prompt.md`.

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

## Limitations

- **The score is a stand-in.** Voltage and reactive-power data, the real cause of the April 2025 blackout, are not public. The score uses proxies and works as a warning light, not a prediction of the day.
- **The data-center numbers are modelled, not metered.** The 500 MW campus, the 25% flexible share, PPA shapes and prices are assumptions (listed in the code and in the tables above). Public evidence supports a small flexible share, so energy-cost savings are modest.
- **The compliance planner uses the 2024 national hourly profile** as a proxy for a site's renewable portfolio. A single wind or solar farm is spikier than the national aggregate, so real matching is probably lower and the real shortfall charge higher.
- **The forecast under-predicts peaks** and its wind input beyond three days is weak (correlation 0.59 at 7 days).
- **RD 1032/2026 is contested** (industry appeals, a general election on 29 Nov 2026); the planner follows the published text and may need updating.
- This is a personal project, not a product, and not investment, legal or operational advice. Do not drive real load with it without your own validation.

## Licence

MIT (see `LICENSE`). Data from Energy-Charts.info (Fraunhofer ISE) is CC BY 4.0; ESIOS data belongs to Red Eléctrica.

## Tests

`python -m pytest tests` (runs in CI via `.github/workflows/tests.yml`): energy conservation of the scheduler, contracted-capacity guard, ramp limit, tariff periods, nomination netting, HMAC sign/tamper, agent expiry/replay/clamp, forecast-feature leakage and history integrity.
