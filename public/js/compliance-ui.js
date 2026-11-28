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
    ['flexShare', 'Flexible share of the site', 0, 60, 5, v => v * 100, v => v / 100],
    ['storageMWh', 'Battery at the site (MWh, 4 h)', 0, 1000, 25, v => v, v => v],
  ];
  const fmtVal = (k, v) => k === 'storageMWh' ? n0(v) + ' MWh' : Math.round(v * 100) + '%';

  let lastFac = null;
  function params() {
    const mw = (window.FAC && FAC.mw) || 500;
    return Object.assign({ siteMW: mw, storageMW: P.storageMWh / 4 }, P);
  }
  function build() {
    $('cp_sliders').innerHTML = SL.map(([k, label, lo, hi, st, toUi]) => `<div><label for="cp_${k}">${label} <b id="cpv_${k}"></b></label><input type="range" id="cp_${k}" min="${lo}" max="${hi}" step="${st}" value="${toUi(P[k])}"></div>`).join('');
    SL.forEach(([k, , , , , , fromUi]) => $('cp_' + k).addEventListener('input', e => { P[k] = fromUi(+e.target.value); refresh(); }));
    $('cp_srap_min').addEventListener('input', refresh);
    $('cp_preset_ppa').onclick = () => { Object.assign(P, { cover: 1.0, solarShare: 0.7, flexShare: 0.25, storageMWh: 0 }); sync(); refresh(); };
    $('cp_preset_wind').onclick = () => { Object.assign(P, { cover: 1.0, solarShare: 0.3, flexShare: 0.25, storageMWh: 0 }); sync(); refresh(); };
    $('cp_preset_best').onclick = () => { Object.assign(P, { cover: 1.3, solarShare: 0.5, flexShare: 0.25, storageMWh: 200 }); sync(); refresh(); };
  }
  function sync() { SL.forEach(([k, , , , , toUi]) => $('cp_' + k).value = toUi(P[k])); }

  function refresh() {
    if (!ready || !$('cp_sliders')) return;
    if (window.FAC && FAC.id !== lastFac) { lastFac = FAC.id; P.flexShare = Math.min(0.6, Math.max(0, (FAC.mw - FAC.firm) / FAC.mw)); sync(); }
    const p = params();
    SL.forEach(([k]) => $('cpv_' + k).textContent = fmtVal(k, P[k]));
    $('cp_site').textContent = `${n0(p.siteMW)} MW site · ${pct(1 - p.flexShare)} firm, ${pct(p.flexShare)} flexible (set the site on the facility selector)`;
    const r = Compliance.run(ctx, p), f = r.flat, s = r.sched, T = Compliance.TARGET;
    const ok = v => v >= T;
    const box = (t, num, sub, c) => `<div class="stat-box"><div class="title">${t}</div><div class="num" style="font-size:22px${c ? ';color:' + c : ''}">${num}</div><div class="sub">${sub}</div></div>`;
    $('cp_stats').innerHTML =
      box('Hourly match, flat load', pct(f.annual), `${f.monthsBelow} of 12 months below the 80% target`, ok(f.annual) ? 'var(--brand)' : 'var(--limit)')
      + box('Hourly match, with flexibility', pct(s.annual), `${s.monthsBelow} of 12 months below · +${n1((s.annual - f.annual) * 100)} pts`, ok(s.annual) ? 'var(--brand)' : 'var(--accent)')
      + box('Indicative penalty / yr', `€${n1(f.penaltyEurM)}M → €${n1(s.penaltyEurM)}M`, 'flat → flexible; assumes the published €2–16/MWh brackets', 'var(--text)')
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
    $('cp_srap_out').innerHTML = `Riding through a <b>${min}-minute</b> order at firm load (${n0(firm)} MW) takes about <b>${n0(need)} MWh</b> of UPS / battery / backup, or the work has to move to another site. ${p.storageMWh > 0 ? `Your battery (${n0(p.storageMWh)} MWh) covers ${pct(Math.min(1, p.storageMWh / need))} of that, but it cannot do both jobs at once.` : 'No battery set: the firm services would stop.'}`;
  }

  async function init() {
    if (!$('cp_sliders')) return;
    try {
      const prof = await (await fetch('data/profile_2024_hourly.json', { cache: 'force-cache' })).json();
      ctx = Compliance.prep(prof); ready = true; build(); refresh();
    } catch (e) { $('cp_stats').innerHTML = '<div class="note">Hourly profile could not be loaded.</div>'; }
  }
  return { init, refresh };
})();
