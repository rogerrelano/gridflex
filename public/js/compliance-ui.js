// UI for the compliance planner tab. Depends on compliance.js, Chart.js and window.FAC (facility selector).
const CompUI = (() => {
  const $ = id => document.getElementById(id);
  const n0 = v => Number(v).toLocaleString('en-GB', { maximumFractionDigits: 0 });
  const n1 = v => Number(v).toLocaleString('en-GB', { maximumFractionDigits: 1, minimumFractionDigits: 1 });
  const pct = v => Math.round(v * 100) + '%';
  let ctx = null, chart = null, ready = false;
  const P = Object.assign({}, Compliance.DEFAULTS);
  const SL = [
    ['cover', 'Renewable PPA energy (% of annual load)', 60, 200, 5, v => v * 100, v => v / 100],
    ['solarShare', 'Portfolio mix: solar share (rest is wind)', 0, 100, 5, v => v * 100, v => v / 100],
    ['storageMWh', 'Battery at the site (MWh, 4 h)', 0, 1000, 25, v => v, v => v],
  ];
  const fmtVal = (k, v) => k === 'storageMWh' ? n0(v) + ' MWh' : Math.round(v * 100) + '%';

  let lastFac = null;
  function params() {
    const mw = (window.FAC && FAC.mw) || 500;
    const flex = window.SITE ? SITE.flex : P.flexShare;
    return Object.assign({}, P, { siteMW: mw, flexShare: flex, storageMW: P.storageMWh / 4 });
  }
  function build() {
    $('cp_sliders').innerHTML = SL.map(([k, label, lo, hi, st, toUi]) => `<div><label for="cp_${k}">${label} <b id="cpv_${k}"></b></label><input type="range" id="cp_${k}" min="${lo}" max="${hi}" step="${st}" value="${toUi(P[k])}"></div>`).join('');
    SL.forEach(([k, , , , , , fromUi]) => $('cp_' + k).addEventListener('input', e => { P[k] = fromUi(+e.target.value); refresh(); }));
    $('cp_srap_min').addEventListener('input', refresh);
    $('cp_preset_ppa').onclick = () => { Object.assign(P, { cover: 1.0, solarShare: 0.7, storageMWh: 0 }); sync(); refresh(); };
    $('cp_preset_wind').onclick = () => { Object.assign(P, { cover: 1.0, solarShare: 0.3, storageMWh: 0 }); sync(); refresh(); };
    $('cp_preset_best').onclick = () => { Object.assign(P, { cover: 1.3, solarShare: 0.5, storageMWh: 200 }); sync(); refresh(); };
  }
  function sync() { SL.forEach(([k, , , , , toUi]) => $('cp_' + k).value = toUi(P[k])); }

  function refresh() {
    if (!ready || !$('cp_sliders')) return;
    const p = params();
    SL.forEach(([k]) => $('cpv_' + k).textContent = fmtVal(k, P[k]));
    $('cp_site').textContent = `${n0(p.siteMW)} MW site · ${pct(1 - p.flexShare)} firm, ${pct(p.flexShare)} flexible (change it in the header)`;
    const r = Compliance.run(ctx, p), f = r.flat, s = r.sched, T = Compliance.TARGET;
    const ok = v => v >= T;
    const box = (t, num, sub, c) => `<div class="stat-box"><div class="title">${t}</div><div class="num" style="font-size:22px${c ? ';color:' + c : ''}">${num}</div><div class="sub">${sub}</div></div>`;
    $('cp_stats').innerHTML =
      box('Hourly match, flat load', pct(f.annual), `${f.monthsBelow} of 12 months below the 80% target`, ok(f.annual) ? 'var(--brand)' : 'var(--limit)')
      + box('Hourly match, with flexibility', pct(s.annual), `${s.monthsBelow} of 12 months below · +${n1((s.annual - f.annual) * 100)} pts`, ok(s.annual) ? 'var(--brand)' : 'var(--accent)')
      + box('Indicative penalty / yr', `€${n1(f.penaltyEurM)}M → €${n1(s.penaltyEurM)}M`, 'flat → flexible; BOE art. 9.3: bracket rate × all monthly energy, moves in steps', 'var(--text)')
      + box('Additionality (80% of annual load)', p.cover >= 0.8 ? 'Covered' : 'Short', `PPA = ${pct(p.cover)} of load; new plants only, ≥6-year contracts`, p.cover >= 0.8 ? 'var(--brand)' : 'var(--pause)');
    const gap = Math.max(0, T - s.annual);
    $('cp_reading').innerHTML = gap > 0
      ? `With this portfolio the site stays <b>${n1(gap * 100)} pts below</b> the 80% hourly target even with flexibility. Flexibility alone adds about ${n1((s.annual - f.annual) * 100)} pts here; closing the rest needs a windier mix, more PPA energy or storage (try the presets).`
      : `This setup reaches the hourly target on average. Check the monthly bars: winter months are usually the weak ones.`;
    const labels = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    const ds = [
      { type: 'bar', label: 'Flat load', data: f.monthly.map(v => v * 100), backgroundColor: 'rgba(100,116,139,.8)' },
      { type: 'bar', label: 'With flexibility', data: s.monthly.map(v => v * 100), backgroundColor: 'rgba(16,185,129,.85)' },
      { type: 'line', label: '80% target', data: labels.map(() => 80), borderColor: '#ef4444', borderDash: [5, 4], pointRadius: 0, borderWidth: 2 },
    ];
    if (chart) { chart.data.datasets.forEach((d, i) => d.data = ds[i].data); chart.update('none'); }
    else chart = new Chart($('cp_chart').getContext('2d'), { type: 'bar', data: { labels, datasets: ds }, options: {
      responsive: true, maintainAspectRatio: false, animation: false,
      plugins: { legend: { position: 'bottom', labels: { boxWidth: 10, color: '#94a3b8', font: { size: 11 } } }, tooltip: { callbacks: { label: c => `${c.dataset.label}: ${n0(c.parsed.y)}%` } } },
      scales: { x: { grid: { display: false }, ticks: { color: '#64748b' } }, y: { min: 0, max: 100, title: { display: true, text: 'Hourly renewable match (%)', color: '#64748b' }, grid: { color: 'rgba(255,255,255,0.05)' }, ticks: { color: '#64748b' } } } } });
    // decision grid: mix x flexible share at the current PPA size and battery
    const mixes = [0.3, 0.5, 0.7], flexes = [0, 0.25, 0.5];
    $('cp_grid').innerHTML = `<thead><tr><th>Portfolio mix</th>${flexes.map(x => `<th>${pct(x)} flexible</th>`).join('')}</tr></thead><tbody>${
      mixes.map(m => `<tr><td><b>${pct(m)} solar / ${pct(1 - m)} wind</b></td>${flexes.map(x => {
        const q = Compliance.run(ctx, Object.assign({}, p, { solarShare: m, flexShare: x })).sched.annual;
        return `<td style="font-weight:700;color:${q >= T ? 'var(--brand)' : q >= T - 0.05 ? 'var(--limit)' : 'var(--text-muted)'}">${pct(q)}</td>`; }).join('')}</tr>`).join('')}</tbody>`;
    // SRAP readiness
    const min = Math.max(1, +$('cp_srap_min').value || 30), firm = p.siteMW * (1 - p.flexShare), need = firm * min / 60;
    renderOverview();
    $('cp_srap_out').innerHTML = `Riding through a <b>${min}-minute</b> order at firm load (${n0(firm)} MW) takes about <b>${n0(need)} MWh</b> of UPS / battery / backup, or the work has to move to another site. ${p.storageMWh > 0 ? `Your battery (${n0(p.storageMWh)} MWh) covers ${pct(Math.min(1, p.storageMWh / need))} of that, but it cannot do both jobs at once.` : 'No battery set: the firm services would stop.'}`;
  }


  // ---------- campus overview: month so far, next 7 days, what to do ----------
  let ovChart = null;
  const dayLabel = t => new Date(t).toLocaleDateString('en-GB', { timeZone: 'Europe/Madrid', weekday: 'short', day: 'numeric', month: 'short' });
  const hourLabel = t => new Date(t).toLocaleTimeString('en-GB', { timeZone: 'Europe/Madrid', hour: '2-digit', minute: '2-digit' });
  function windows(times, flags, minLen) {
    const out = []; let i = 0;
    while (i < flags.length) {
      if (!flags[i]) { i++; continue; }
      let j = i; while (j + 1 < flags.length && flags[j + 1]) j++;
      if (j - i + 1 >= minLen) out.push([i, j]); i = j + 1;
    }
    return out;
  }
  function renderOverview() {
    const card = $('ov_card'); if (!card) return;
    if (typeof SITEVIEW === 'undefined' || !SITEVIEW) { card.hidden = true; return; }
    card.hidden = false;
    const p = params(), m = SITEVIEW.means, T = Compliance.TARGET, eur = v => v >= 1 ? '€' + n1(v) + 'M' : '€' + n0(v * 1000) + 'k';
    // month so far (simulated from national output as a proxy for the portfolio)
    const lastMonth = SITEVIEW.actual[SITEVIEW.actual.length - 1].t.slice(0, 7);
    const cur = SITEVIEW.actual.filter(r => r.t.slice(0, 7) === lastMonth);
    const mtd = Compliance.runWindow(cur.map(r => r.t), cur.map(r => r.s / m.solar_gw_actual), cur.map(r => r.w / m.wind_gw_actual), p);
    // next 7 days: forecast output, avoiding tight grid hours
    const tight = new Map();
    if (typeof FORECAST !== 'undefined' && FORECAST) FORECAST.hourly.forEach(h => tight.set(new Date(h.t).getTime(), h.shortage >= 70 || (h.p_stressed >= 0.5 && h.shortage > h.surplus)));
    const ft = SITEVIEW.forecast.map(r => r.t), avoid = ft.map(t => !!tight.get(new Date(t).getTime()));
    const fc = Compliance.runWindow(ft, SITEVIEW.forecast.map(r => r.s), SITEVIEW.forecast.map(r => r.w), p, avoid);
    const mon = new Date(cur[0].t).toLocaleDateString('en-GB', { timeZone: 'Europe/Madrid', month: 'long', year: 'numeric' });
    $('ov_title').textContent = `Campus compliance · ${mon} so far`;
    const ok = v => v >= T, box = (t, num, sub, c) => `<div class="stat-box"><div class="title">${t}</div><div class="num" style="font-size:22px${c ? ';color:' + c : ''}">${num}</div><div class="sub">${sub}</div></div>`;
    $('ov_stats').innerHTML =
      box('Hourly match so far this month', pct(mtd.flatScore.annual), `flat load; target 80%`, ok(mtd.flatScore.annual) ? 'var(--brand)' : 'var(--limit)')
      + box('…with flexible load planned', pct(mtd.planScore.annual), `+${n1((mtd.planScore.annual - mtd.flatScore.annual) * 100)} pts`, ok(mtd.planScore.annual) ? 'var(--brand)' : 'var(--accent)')
      + box('Forecast, next 7 days', pct(fc.planScore.annual), `planned load; flat ${pct(fc.flatScore.annual)}`, ok(fc.planScore.annual) ? 'var(--brand)' : 'var(--limit)')
      + box('Penalty exposure this month', eur(mtd.flatScore.penaltyEurM) + ' → ' + eur(mtd.planScore.penaltyEurM), 'flat → planned; indicative', 'var(--text)');
    $('ov_desc').textContent = `${n0(p.siteMW)} MW campus, ${pct(1 - p.flexShare)} firm / ${pct(p.flexShare)} flexible · PPA = ${pct(p.cover)} of load, ${pct(p.solarShare)} solar / ${pct(1 - p.solarShare)} wind${p.storageMWh ? `, ${n0(p.storageMWh)} MWh battery` : ''}. Edit the portfolio in the Compliance planner.`;
    // chart
    const pts = arr => ft.map((t, i) => ({ x: t, y: arr[i] }));
    const ds = [
      { label: 'Portfolio output (forecast)', data: pts(fc.gen), borderColor: '#facc15', backgroundColor: 'rgba(250,204,21,.18)', fill: true, borderWidth: 1.5 },
      { label: 'Campus load, flat', data: pts(fc.flat), borderColor: '#94a3b8', borderDash: [5, 4], borderWidth: 1.5 },
      { label: 'Campus load, planned', data: pts(fc.planned), borderColor: '#10b981', borderWidth: 2.5, stepped: true },
    ].map(d => Object.assign({ pointRadius: 0, tension: 0.2 }, d));
    if (ovChart) { ovChart.data.datasets.forEach((d, i) => d.data = ds[i].data); ovChart.update('none'); }
    else ovChart = new Chart($('ov_chart').getContext('2d'), { type: 'line', data: { datasets: ds }, options: {
      responsive: true, maintainAspectRatio: false, animation: false, interaction: { mode: 'index', intersect: false },
      plugins: { legend: { position: 'bottom', labels: { boxWidth: 10, color: '#94a3b8', font: { size: 11 } } }, tooltip: { callbacks: { label: c => `${c.dataset.label}: ${n0(c.parsed.y)} MW` } } },
      scales: { x: { type: 'time', time: { displayFormats: { day: 'EEE dd', hour: 'HH:mm' } }, grid: { color: 'rgba(255,255,255,0.05)' }, ticks: { color: '#64748b' } },
        y: { title: { display: true, text: 'MW', color: '#64748b' }, grid: { color: 'rgba(255,255,255,0.05)' }, ticks: { color: '#64748b' } } } } });
    // actions
    const X = p.siteMW * p.flexShare, up = ft.map((_, i) => fc.planned[i] - fc.flat[i] > Math.max(5, 0.1 * X));
    const runWin = windows(ft, up, 2).sort((a, b) => (b[1] - b[0]) - (a[1] - a[0])).slice(0, 3).sort((a, b) => a[0] - b[0]);
    const avoidWin = windows(ft, avoid, 1).slice(0, 3);
    const perDay = {}; ft.forEach((t, i) => { const k = t.slice(0, 10); (perDay[k] = perDay[k] || { m: 0, l: 0, t }); perDay[k].m += Math.min(fc.planned[i], fc.gen[i]); perDay[k].l += fc.planned[i]; });
    const days = Object.values(perDay).filter(d => d.l > 0).map(d => ({ t: d.t, v: d.m / d.l })).sort((a, b) => a.v - b.v);
    const below = days.filter(d => d.v < T).length;
    const li = (c, h, t) => `<div style="border-left:3px solid ${c};background:var(--card);padding:8px 10px;border-radius:4px;margin-bottom:8px;font-size:12.5px"><b>${h}</b><div style="color:var(--text-muted);margin-top:2px">${t}</div></div>`;
    $('ov_actions').innerHTML =
      li('var(--run)', 'Run flexible jobs in', X <= 0 ? 'No flexible share set.' : (runWin.length ? runWin.map(([a, b]) => `${dayLabel(ft[a])} ${hourLabel(ft[a])}–${hourLabel(new Date(new Date(ft[b]).getTime() + 3600e3))}`).join('<br>') : 'No clear window this week: output is flat or low.'))
      + li('var(--pause)', 'Grid tight: do not add load', avoidWin.length ? avoidWin.map(([a, b]) => `${dayLabel(ft[a])} ${hourLabel(ft[a])}–${hourLabel(new Date(new Date(ft[b]).getTime() + 3600e3))}`).join('<br>') : 'No tight hours forecast.')
      + li('var(--limit)', `Below 80% on ${below} of ${days.length} days`, days.length ? `Weakest: ${days.slice(0, 2).map(d => `${dayLabel(d.t)} ${pct(d.v)}`).join(' · ')}. ${below ? 'A windier mix, more PPA or a battery would close it (Compliance planner).' : ''}` : '');
    const q = SITEVIEW.validation;
    $('ov_note').innerHTML = `<b>How to read:</b> simulated, not metered. The month-so-far uses real national solar and wind output as a stand-in for your PPA plants, scaled to your portfolio; the forecast comes from weather forecasts (solar correlation ${q.solar_d1.corr.toFixed(2)} next day, wind ${q.wind_d1.corr.toFixed(2)}, ${q.wind_d7.corr.toFixed(2)} at 7 days). Flexible load moves within each day, keeps total energy, respects ramp limits and avoids hours the grid is forecast to be tight. Penalty follows BOE art. 9.3: a €2–16/MWh bracket, set by the mean hourly shortfall, on all energy used.`;
  }

  async function init() {
    if (!$('cp_sliders')) return;
    try {
      const prof = await (await fetch('data/profile_2024_hourly.json', { cache: 'force-cache' })).json();
      ctx = Compliance.prep(prof); ready = true; build(); refresh();
    } catch (e) { $('cp_stats').innerHTML = '<div class="note">Hourly profile could not be loaded.</div>'; }
  }
  return { init, refresh, params, overview: () => renderOverview() };
})();
