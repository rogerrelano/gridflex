// Compliance planner for RD 1032/2026 (hourly renewable matching) for one data-center site.
// Model: flat site load + a flexible partition that is shifted, day by day, into the hours where the site's
// renewable (PPA) portfolio produces most. Optional battery. Runs on the 2024 national hourly profile
// (public/data/profile_2024_hourly.json) as a proxy for the portfolio's hourly shape.
// Limits: national aggregates are smoother than a single wind/solar farm, so matching is probably overstated;
// no battery degradation; penalty follows BOE art. 9.3 (hourly deviation, monthly mean, rate x all energy). Hours with no renewable backing count 100%.
(function (root) {
  const TARGET = 0.8;
  const RATE = pct => (pct <= 1e-9 ? 0 : pct < 5 ? 2 : pct < 10 ? 5 : pct < 20 ? 8 : pct < 50 ? 11 : 16); // EUR/MWh by the month's mean hourly deviation (%), RD 1032/2026 art. 9.3

  function prep(prof) {
    const n = prof.hours, t0 = Date.parse(prof.start), month = new Uint8Array(n), day = new Uint16Array(n);
    for (let i = 0; i < n; i++) { month[i] = new Date(t0 + i * 3600e3).getUTCMonth(); day[i] = Math.floor(i / 24); }
    let sS = 0, wS = 0; for (let i = 0; i < n; i++) { sS += prof.solar[i]; wS += prof.wind[i]; }
    return { n, month, day, sS, wS, prof };
  }

  function schedule(ctx, gen, X, util, ramp) {
    const n = ctx.n, v = new Float64Array(n), days = {};
    for (let i = 0; i < n; i++) (days[ctx.day[i]] = days[ctx.day[i]] || []).push(i);
    for (const idx of Object.values(days)) {
      idx.sort((a, b) => gen[b] - gen[a]);
      let need = X * util * idx.length;
      for (const i of idx) { if (need <= 0) break; const a = Math.min(X, need); v[i] = a; need -= a; }
    }
    for (let i = 1; i < n; i++) if (v[i] > v[i - 1] + ramp) v[i] = v[i - 1] + ramp;      // ramp governor
    for (let i = n - 2; i >= 0; i--) if (v[i] > v[i + 1] + ramp) v[i] = v[i + 1] + ramp;
    const target = X * util * n; let sum = 0; for (let i = 0; i < n; i++) sum += v[i];
    for (let k = 0; k < 30 && Math.abs(target - sum) > 1e-6 && sum > 0; k++) { // keep total energy identical to the flat plan
      let free = 0; for (let i = 0; i < n; i++) if (v[i] < X - 1e-9) free += v[i];
      if (free <= 0) break;
      const f = 1 + (target - sum) / free; sum = 0;
      for (let i = 0; i < n; i++) { if (v[i] < X - 1e-9) v[i] = Math.min(X, v[i] * f); sum += v[i]; }
    }
    return v;
  }

  function score(ctx, load, gen, p) {
    const n = ctx.n, mMatched = new Float64Array(12), mLoad = new Float64Array(12), mDev = new Float64Array(12), mHours = new Float64Array(12);
    const cap = p.storageMWh, pw = p.storageMW, e = Math.sqrt(0.88); let soc = 0, matched = 0, total = 0, gap = 0;
    for (let i = 0; i < n; i++) {
      const l = load[i], g = gen[i], d = Math.min(l, g);
      let m = d;
      if (g > l) { const c = Math.max(0, Math.min(g - l, pw, (cap - soc) / e)); soc += c * e; }
      else if (l > g && soc > 0) { const dis = Math.max(0, Math.min(l - g, pw, soc * e)); soc -= dis / e; m += dis; }
      matched += m; total += l; mMatched[ctx.month[i]] += m; mLoad[ctx.month[i]] += l;
      if (m < TARGET * l - 1e-9) gap++;
      // RD 1032/2026 art. 9.3: hourly deviation is 0 when the hour is >=80% backed, 100% when nothing backs it, linear in between
      const k = ctx.month[i]; mDev[k] += m >= TARGET * l - 1e-9 ? 0 : (1 - m / (TARGET * l)) * 100; mHours[k]++;
    }
    const monthly = Array.from(mMatched, (m, k) => (mLoad[k] ? m / mLoad[k] : 0));
    // Charge = bracket rate (by the month's mean hourly deviation, in %) x ALL energy the site used that month.
    let penalty = 0, below = 0; const monthlyDev = Array.from(mDev, (d, k) => (mHours[k] ? d / mHours[k] : 0));
    monthly.forEach((c, k) => { if (c < TARGET) below++; if (mLoad[k]) penalty += RATE(monthlyDev[k]) * mLoad[k]; });
    return { annual: matched / total, monthly, monthlyDev, monthsBelow: below, gapShare: gap / n, penaltyEurM: penalty / 1e6, energyGWh: total / 1000 };
  }

  function run(ctx, p) {
    const n = ctx.n, prof = ctx.prof, F = p.siteMW * (1 - p.flexShare), X = p.siteMW * p.flexShare, util = p.util;
    const flat = new Float64Array(n).fill(F + X * util), annual = (F + X * util) * n;
    const gen = new Float64Array(n);
    for (let i = 0; i < n; i++) gen[i] = p.cover * annual * (p.solarShare * prof.solar[i] / ctx.sS + (1 - p.solarShare) * prof.wind[i] / ctx.wS);
    const sched = X > 0 ? (() => { const v = schedule(ctx, gen, X, util, Math.max(20, 0.17 * p.siteMW)); const l = new Float64Array(n); for (let i = 0; i < n; i++) l[i] = F + v[i]; return l; })() : flat;
    return { flat: score(ctx, flat, gen, p), sched: score(ctx, sched, gen, p) };
  }


  // ---- real time windows (month so far, next 7 days) -------------------------------------------------
  // times: ISO strings in Madrid time; sShape / wShape: solar and wind output normalised so their long-run mean is 1.
  // avoid[i] = true marks hours the grid is tight: the flexible load is placed there last.
  function runWindow(times, sShape, wShape, p, avoid) {
    const n = times.length, dayKey = new Map(), day = new Uint16Array(n), month = new Uint8Array(n);
    times.forEach((t, i) => { const k = t.slice(0, 10); if (!dayKey.has(k)) dayKey.set(k, dayKey.size); day[i] = dayKey.get(k); });
    const ctx = { n, day, month };
    const F = p.siteMW * (1 - p.flexShare), X = p.siteMW * p.flexShare, util = p.util, L = F + X * util;
    const gen = new Float64Array(n), flat = new Float64Array(n).fill(L);
    for (let i = 0; i < n; i++) gen[i] = p.cover * L * (p.solarShare * sShape[i] + (1 - p.solarShare) * wShape[i]);
    let planned = flat;
    if (X > 0) {
      const key = gen.map((g, i) => (avoid && avoid[i] ? g - 1e6 : g));
      const v = schedule(ctx, key, X, util, Math.max(20, 0.17 * p.siteMW));
      planned = new Float64Array(n); for (let i = 0; i < n; i++) planned[i] = F + v[i];
    }
    return { gen, flat, planned, flatScore: score(ctx, flat, gen, p), planScore: score(ctx, planned, gen, p), times };
  }

  root.Compliance = { TARGET, RATE, prep, run, runWindow, DEFAULTS: { cover: 1.0, solarShare: 0.5, storageMWh: 0, flexShare: 0.25, util: 0.6 } };
  if (typeof module !== 'undefined') module.exports = root.Compliance;
})(typeof window !== 'undefined' ? window : globalThis);
