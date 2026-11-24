// In-browser 2030 sensitivity model. Replays the dispatch logic of scripts/simulate_2030.py
// on the hourly 2024 reference year (public/data/profile_2024_hourly.json), rescaled by the inputs.
// Simplifications (same as the Python model): copper-plate Spain, fixed export limit,
// one aggregated battery, flexible DC load moved to the sunniest hours of each day.
(function (root) {
  const DEFAULTS = {
    solarGW: 76, windGW: 62, nuclearGW: 5.0, demandGrowthPct: 15,
    storageGW: 12, storageHours: 4, rte: 0.88, exportGW: 5.5,
    dcFleetGW: 3.0, dcFlexShare: 0.5, dcFlexUtil: 0.6, dcSmart: true,
    siteMW: 500, siteFlexShare: 0.5, siteBessMW: 0, siteBessHours: 4,
  };

  function battery(net, powerGW, energyGWh, rte) {
    // net > 0 surplus (charge), net < 0 deficit (discharge); hourly steps
    const n = net.length, ch = new Float64Array(n), dis = new Float64Array(n);
    let soc = energyGWh * 0.5; const ei = Math.sqrt(rte), eo = Math.sqrt(rte);
    for (let i = 0; i < n; i++) {
      const v = net[i];
      if (v > 0) { const p = Math.max(0, Math.min(v, powerGW, (energyGWh - soc) / ei)); ch[i] = p; soc += p * ei; }
      else if (v < 0) { const p = Math.max(0, Math.min(-v, powerGW, soc * eo)); dis[i] = p; soc -= p / eo; }
    }
    return { ch, dis };
  }

  function dcProfile(prof, solar, firmGW, flexGW, util, smart) {
    const n = solar.length, out = new Float64Array(n).fill(firmGW + (smart ? 0 : flexGW * util));
    if (!smart || flexGW <= 0) return out;
    for (let d = 0; d < n; d += 24) {
      const idx = []; for (let i = d; i < Math.min(d + 24, n); i++) idx.push(i);
      idx.sort((a, b) => solar[b] - solar[a]);
      let need = flexGW * util * idx.length;
      for (const i of idx) { if (need <= 0) break; const a = Math.min(flexGW, need); out[i] += a; need -= a; }
    }
    return out;
  }

  function run(prof, inp) {
    const p = Object.assign({}, DEFAULTS, inp || {});
    const base = prof.installed_2024_gw, n = prof.hours;
    const sm = p.solarGW / base.solar, wm = p.windGW / base.wind, nm = p.nuclearGW / base.nuclear;
    const solar = prof.solar.map(v => v * sm), dm = 1 + p.demandGrowthPct / 100;
    const firm = p.dcFleetGW * (1 - p.dcFlexShare), flex = p.dcFleetGW * p.dcFlexShare;
    const dc = dcProfile(prof, solar, firm, flex, p.dcFlexUtil, p.dcSmart);
    const clean = new Float64Array(n), load = new Float64Array(n), net = new Float64Array(n);
    for (let i = 0; i < n; i++) {
      clean[i] = solar[i] + prof.wind[i] * wm + prof.nuclear[i] * nm + prof.hydro_ror[i];
      load[i] = prof.load[i] * dm + dc[i];
      net[i] = clean[i] - load[i];
    }
    const b = battery(net, p.storageGW, p.storageGW * p.storageHours, p.rte);
    let curt = 0, curtHours = 0, deficit = 0, deficitHours = 0, exp = 0, cleanServed = 0, totalLoad = 0, dcClean = 0, dcTot = 0;
    const curtSeries = new Float64Array(n);
    for (let i = 0; i < n; i++) {
      const surplus = Math.max(0, net[i] - b.ch[i]);
      const e = Math.min(surplus, p.exportGW), c = Math.max(0, surplus - p.exportGW);
      curtSeries[i] = c; curt += c; exp += e; if (c > 0.05) curtHours++;
      const def = Math.max(0, -net[i] - b.dis[i]); deficit += def; if (def > 0.05) deficitHours++;
      const servedClean = Math.min(load[i], clean[i] + b.dis[i]);
      cleanServed += servedClean; totalLoad += load[i];
      dcClean += dc[i] * (servedClean / load[i]); dcTot += dc[i];
    }
    // --- one site inside that grid ---------------------------------------------------
    const siteFirm = p.siteMW * (1 - p.siteFlexShare) / 1000, siteFlex = p.siteMW * p.siteFlexShare / 1000;
    let siteSoak = 0, siteFullHours = 0, siteBessThroughput = 0;
    const sb = battery(Array.from(curtSeries, (c, i) => (c > 0 ? Math.min(c, p.siteBessMW / 1000) : -siteFirm)),
      p.siteBessMW / 1000, p.siteBessMW / 1000 * p.siteBessHours, p.rte);
    for (let d = 0; d < n; d += 24) {
      const idx = []; for (let i = d; i < Math.min(d + 24, n); i++) idx.push(i);
      idx.sort((a, c) => curtSeries[c] - curtSeries[a] || solar[c] - solar[a]);
      let need = siteFlex * p.dcFlexUtil * idx.length;
      for (const i of idx) {
        if (need <= 0) break; const a = Math.min(siteFlex, need); need -= a;
        siteSoak += Math.min(a, curtSeries[i]); if (curtSeries[i] >= a && a >= siteFlex - 1e-9) siteFullHours++;
      }
    }
    for (let i = 0; i < n; i++) siteBessThroughput += sb.dis[i];
    const siteBessCycles = p.siteBessMW > 0 ? siteBessThroughput / (p.siteBessMW / 1000 * p.siteBessHours) : 0;
    return {
      inputs: p,
      curtailment_twh: curt / 1000, curtailment_hours: curtHours,
      deficit_twh: deficit / 1000, deficit_hours: deficitHours,
      export_twh: exp / 1000, clean_share: cleanServed / totalLoad,
      dc_clean_share: dcTot ? dcClean / dcTot : 0, dc_energy_twh: dcTot / 1000,
      site_soaked_gwh: siteSoak, site_full_flex_hours: siteFullHours,
      site_bess_cycles: siteBessCycles, site_bess_soaked_gwh: siteBessThroughput,
      curtSeries,
      series: { solar, wind: prof.wind.map(v => v * wm), load, dc, charge: b.ch, discharge: b.dis, curt: curtSeries },
    };
  }

  root.Planner2030 = { DEFAULTS, run };
  if (typeof module !== 'undefined') module.exports = root.Planner2030;
})(typeof window !== 'undefined' ? window : globalThis);
