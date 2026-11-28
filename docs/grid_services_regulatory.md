# Grid services and regulation: how a flexible AI campus fits Spain's system (background notes; the Grid Services tab was removed from the dashboard)

Working notes behind the **Grid Services** tab. They describe the shape of each service, not legal text.
Several operating procedures (P.O.) were revised after the 28 April 2025 blackout, so **check the current
version on REE's and CNMC's sites (and the BOE) before quoting any figure or obligation.**

## A correction to the original audit

The audit asked about "P.O. 3.1 and the demand response aggregation scheme". P.O. 3.1 covers **generation
scheduling** (programación), not demand response. A data center enters the flexibility market through:

| Route | Procedure | What the campus would do |
|---|---|---|
| Technical constraint resolution | P.O. 3.2 | Raise load when the system has surplus / overvoltage risk, cut it when supply is tight, scheduled day-ahead and intraday |
| Voltage control | P.O. 7.4 (revised in 2025) | Inject/absorb reactive power through power electronics at the connection point |
| Automatic frequency restoration (aFRR) | P.O. 7.2 | Follow a setpoint from REE every few seconds |
| Manual frequency restoration (mFRR) | P.O. 7.3 | Activate a bid within minutes |
| Replacement reserve (RR) | P.O. 3.3 | Slower block activations |
| Active demand response service (SRAD) | REE auctions | Reduce consumption on REE's order during system stress, paid for availability |

**Sign convention.** In balancing, *raising consumption* is equivalent to *lowering generation*: it is
**downward** regulation ("a bajar"). A campus that soaks solar surplus during overvoltage hours is selling
downward flexibility. Cutting load in a shortage is upward ("a subir").

## The "capacity-absorbing fast reserve" idea

The audit asked whether a 500 MW campus could be paid as a capacity-absorbing reserve rather than as
passive demand. There is no product under that name. The closest existing routes are:

1. **Technical constraint resolution (P.O. 3.2)**: the cleanest fit for the voltage/surplus problem GridFlex
   detects. REE already redispatches generators for voltage reasons (see `scripts/validate_voltage.py`: +26%
   voltage orders in stressed hours after the blackout). A large, controllable load in the right node is a
   candidate resource. It needs REE to accept demand as a constraint-resolution provider at that node.
2. **mFRR / RR downward bids**: offer "add X MW within N minutes" through a Balancing Service Provider (BSP).
3. **Voltage control (P.O. 7.4)**: only with reactive-power hardware (UPS/active front ends or a STATCOM).
   GridFlex forecasts *when* voltage stress is likely; it does not control reactive power.

## What GridFlex already covers vs what is missing

| Requirement | Status |
|---|---|
| Hourly plan and forecast of surplus/shortage stress | Ready (forecast, scheduler, `/api/v1`) |
| Signed directives (HMAC-SHA256) | Ready in code, needs `GRIDFLEX_HMAC_KEY` configured |
| Contracted-capacity guard (potencia contratada) | Ready |
| Ramp limits + checkpoint pre-drain | Ready (agent) |
| BRP nomination deltas with gate closure | Ready (queue tab, `nomination.json`, `/api/v1?view=nomination`) |
| Watchdog fail-safe to firm load | Ready (agent) |
| Per-partition fiscal metering (telemedida) | Site project |
| Tamper-evident audit log of executed directives | Partial (local agent logs) |
| BSP / aggregator agreement | Commercial gap |
| REE prequalification per service | Gap (after BSP) |
| Second-level control for aFRR | Gap (agent works in minutes) |

## Revenue: how to estimate it

The dashboard's estimator multiplies MW offered by an availability price, activated MWh by an activation
price, and constraint-soak MWh by a soak value, minus the aggregator fee. **All prices are user inputs.**
The defaults are placeholders, not market quotes. Pull current clearing prices from ESIOS (balancing and
SRAD results) before using the output in a business case.
