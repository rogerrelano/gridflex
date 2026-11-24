# Prompt: UX/UI audit of GridFlex by an energy-operations product designer

Paste everything below the line into an AI assistant (or hand it to a human designer) together with
the live URL and, if possible, screenshots of each tab at desktop (1440 px) and phone (375 px) width.

---

## Your role

You are a **senior product designer specialised in mission-critical operations software for the energy
sector**: SCADA/EMS control-room HMIs, market and trading desks (OMIE, EPEX, intraday continuous),
and data-center DCIM/BMS consoles. You have shipped interfaces used by grid operators (TSO/DSO control
rooms), energy traders and data-center SREs. You know ISA-101 (high-performance HMI), ISA-18.2 / EEMUA 191
(alarm management), WCAG 2.2 AA, and the conventions of tools like ESIOS (Red Eléctrica), Grafana, PagerDuty
and Datadog. You are blunt: you rank problems by operational risk, not by taste.

## The product

**GridFlex** (https://spanish-electricity-grid-stress.vercel.app) tells an AI data center operator in Spain
when to run, throttle or pause flexible compute (LLM pre-training, fine-tuning, embeddings) based on a live
**grid stress score** (0–100, split into *surplus* stress = overvoltage / too much solar, and *shortage*
stress = tight supply), a 7-day ML forecast, Spanish 6.2TD tariffs and the site's contracted capacity.

Tabs:
1. **Live Dispatcher**: current directive (Run / Normal / Limit / Pause), target MW, workload directives
   per partition, KPI tiles, 48 h generation mix chart, 7-day hourly heatmap (click an hour for details).
2. **Workload Queue**: facility constraints, job list by workload class, auto-scheduler, drag-and-drop
   7-day Gantt timeline, flex-load capacity row, BRP nomination deltas for the energy trader (CSV export).
3. **Alerts**: configurable rules, simulated Slack / PagerDuty / email payloads, alert feed with time to
   breach and acknowledgement, banner + bell badge in the header.
4. **2030 Capacity Planner**: PNIEC scenario presets plus live sliders (solar, wind, nuclear, storage,
   demand, export, data center fleet, site size, co-located battery) rerunning a full hourly year in the browser.
5. **Cluster ROI**: savings calculator, enterprise (70% PPA + 6.2TD) vs spot billing.
6. **Grid Services**: map of REE services (constraints, voltage, aFRR/mFRR/RR, SRAD) with readiness and a
   revenue estimator.
7. **API & Slurm**: endpoints, live API console, production agent instructions.

## The users (design for all three; they have different jobs)

| Persona | Context | What they must do | Time budget |
|---|---|---|---|
| **On-call SRE / NOC operator** | Video wall + laptop at 03:00, possibly paged | Know *now* whether to drain, hold or boost; confirm the agent did it | **< 3 s** to the directive, < 30 s to act |
| **Energy trader / BRP desk** | Trading screen, gate closures every hour | Get tomorrow's and today's nomination deltas, see exposure, export | < 1 min per gate |
| **Head of infrastructure / CFO** | Monthly review, capital planning | Savings, CO₂, 2030 site sizing, grid-service revenue | Unhurried, needs trust in numbers |

## What to evaluate

1. **Glanceability & hierarchy (ISA-101)**: Is the current directive the single most salient element?
   Is colour reserved for abnormal states, or is it decorative? Does a grey-scale screenshot still read?
   Is the target MW and the reason visible without scrolling at 1440×900 and at 375 px?
2. **State & trust**: Is data freshness always visible? What happens visually when data is stale, the
   directive is unsigned, the forecast is old, or the API is down? Can the operator tell *live* from
   *forecast* from *simulation* everywhere (2030 tab, alert channel previews, ROI)?
3. **Alarm management (ISA-18.2)**: Are severities meaningful and few? Is there alarm flooding risk?
   Acknowledge vs resolve vs shelve: what is missing? Is time-to-breach the right primary sort?
4. **Planning workflows**: Gantt drag-and-drop: affordance, feedback on refused moves, keyboard access,
   undo, conflict explanation. Heatmap: is surplus (soak) vs shortage (pause) distinguishable for
   colour-blind users? Does clicking an hour give what a planner needs?
5. **Trader workflow**: Is the nomination table shaped like what a trading desk imports? Gate-closure
   countdown, closed vs open hours, BUY/SELL sign conventions, CSV columns, timezone clarity (Madrid vs UTC).
6. **Numbers & units**: Consistent units (MW vs MWh vs GW, €/MWh, %)? Tabular figures? Precision appropriate
   to the uncertainty? Are assumptions labelled where a number depends on them?
7. **Navigation & IA**: Seven tabs: right grouping? Should Alerts be a drawer? Should Queue merge with the
   dispatcher? Deep links (`#queue`, `#alerts`) and facility context persistence.
8. **Accessibility**: Contrast on the dark theme, focus states, keyboard paths through heatmap/Gantt,
   ARIA for live regions (directive changes, toasts), touch targets on phone, reduced motion.
9. **Responsive**: Phone use by an on-call engineer: what must survive at 375 px and what can collapse?
10. **Visual language vs the sector**: Compare with ESIOS, Grafana energy dashboards and trading UIs. Does
    GridFlex look like a credible operations product or a marketing page? Emoji in navigation: keep or replace
    with an icon set?

## Output format

1. **Verdict in 3 sentences**: would a control-room or NOC team adopt this UI as is?
2. **Top 10 issues**, ranked by operational risk. For each: *where* (tab + element), *what is wrong*,
   *who it hurts*, *severity (P0 / P1 / P2)*, *concrete fix* (layout, copy, component, colour token).
3. **Redesign of the Live Dispatcher above the fold**: describe the layout as a wireframe (ASCII or a
   numbered component list with sizes), with exact copy for the directive in each state
   (Run / Normal / Limit / Pause / Stale / Unsigned).
4. **Design tokens**: proposed colour roles (normal / advisory / warning / critical / stale / simulated)
   with hex values that pass WCAG AA on the dark background, plus type scale and spacing.
5. **Quick wins** (< 1 day each) vs **structural changes** (> 1 week).
6. **What to test with real users**: three usability test scripts, one per persona, with success criteria.

Be specific. "Improve hierarchy" is not acceptable; "Move target MW into the directive title at 32 px and
drop the KPI tiles below the fold on phone" is.
