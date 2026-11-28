// GridFlex operations layer: facility, workload queue + gantt, BRP nomination, alerts,
// 2030 sensitivity sliders, grid services, live API console.
// Relies on globals from index.html: LATEST, FORECAST, SCEN2030, SCHEDULER, PLAN_SET,
// getAction, renderHeatmap, renderLiveHero, LABELS, C, fmt, hh, dd, tz, setTab.
const Ops = (() => {
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const store = {
    get(k, d) { try { const v = localStorage.getItem('gridflex_' + k); return v ? JSON.parse(v) : d; } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem('gridflex_' + k, JSON.stringify(v)); } catch (e) { /* storage blocked */ } },
  };
  const n0 = v => Number(v).toLocaleString('en-GB', { maximumFractionDigits: 0 });
  const n1 = v => Number(v).toLocaleString('en-GB', { maximumFractionDigits: 1, minimumFractionDigits: 1 });
  let toastTimer = null;
  function toast(msg) {
    let t = $('gf_toast');
    if (!t) { t = document.createElement('div'); t.id = 'gf_toast'; t.className = 'toast'; t.setAttribute('role', 'status'); document.body.appendChild(t); }
    t.textContent = msg; t.hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(() => (t.hidden = true), 3800);
  }
  function download(name, rows) {
    const csv = rows.map(r => r.map(v => /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : v).join(',')).join('\n');
    const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv' })); a.download = name; a.click();
  }
  const statBox = (title, num, sub, color) => `<div class="stat-box"><div class="title">${title}</div><div class="num" style="font-size:22px${color ? ';color:' + color : ''}">${num}</div><div class="sub">${sub}</div></div>`;

  // ---------- tariff (same simplification as scheduler.py / api/_core.js) ----------
  const tfmt = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/Madrid', hour: 'numeric', hourCycle: 'h23', weekday: 'short', month: 'numeric' });
  function tariff(d) {
    const p = Object.fromEntries(tfmt.formatToParts(new Date(d)).map(x => [x.type, x.value]));
    const h = +p.hour, m = +p.month, we = p.weekday === 'Sat' || p.weekday === 'Sun';
    const winter = [1, 2, 11, 12].includes(m), summer = [6, 7, 8].includes(m);
    if (we || h < 8) return { period: 'P6', eur: 6.9 };
    if (winter && [9, 10, 11, 12, 13, 18, 19, 20, 21].includes(h)) return { period: 'P1', eur: 41.0 };
    if (summer && [10, 11, 12, 13, 18, 19, 20].includes(h)) return { period: 'P1', eur: 38.5 };
    return winter || summer ? { period: 'P2', eur: 28.5 } : { period: 'P3', eur: 17.0 };
  }
  const madridDate = t => new Date(t).toLocaleDateString('sv-SE', tz);

  // ---------- facility ----------
  const FAC = { id: 'madrid', name: '', mw: 500, firm: 200, contract: 500, ramp: 85 };
  window.FAC = FAC;
  const head = () => Math.max(0, Math.min(FAC.mw, FAC.contract) - FAC.firm);
  const FRAC = { run: 1, normal: 0.6, limit: 0.35, pause: 0 };
  const setpoint = act => FAC.firm + head() * FRAC[act];
  window.setpointFor = setpoint;

  function loadFacility(opt, keepCustom) {
    const saved = store.get('fac_' + opt.value, null);
    Object.assign(FAC, { id: opt.value, name: opt.textContent.replace(/^\W+/, '').trim(), mw: +opt.dataset.mw, firm: +opt.dataset.firm,
      contract: +opt.dataset.contract, ramp: Math.round(85 * (+opt.dataset.mw) / 500) }, keepCustom && saved ? saved : {});
    $('q_fac').value = FAC.mw; $('q_firm').value = FAC.firm; $('q_contract').value = FAC.contract; $('q_ramp').value = FAC.ramp;
  }
  function onFacilityInputs() {
    const v = id => Math.max(0, +$(id).value || 0);
    FAC.mw = Math.max(1, v('q_fac')); FAC.firm = Math.min(v('q_firm'), FAC.mw); FAC.contract = Math.max(FAC.firm, v('q_contract')); FAC.ramp = Math.max(1, v('q_ramp'));
    store.set('fac_' + FAC.id, { mw: FAC.mw, firm: FAC.firm, contract: FAC.contract, ramp: FAC.ramp });
    refreshAll();
  }

  // ---------- horizon ----------
  let H = [];
  function buildHorizon() {
    const now = Date.now();
    H = (FORECAST ? FORECAST.hourly : []).filter(h => new Date(h.t) > now - 3600e3).slice(0, 168).map((h, i) => {
      const tr = tariff(h.t);
      return { ...h, i, act: getAction(h.surplus, h.shortage, h.p_stressed), period: tr.period, tariff: tr.eur };
    });
  }

  // ---------- queue ----------
  const CLS = {
    pretrain: { label: 'Pre-training', min: 3, css: 'cls-pretrain', color: '#34d399' },
    finetune: { label: 'Fine-tuning', min: 1, css: 'cls-finetune', color: '#38bdf8' },
    embed: { label: 'Embeddings', min: 1, css: 'cls-embed', color: '#c4b5fd' },
    eval: { label: 'Eval sweep', min: 2, css: 'cls-eval', color: '#fbbf24' },
  };
  let JOBS = [], USED = new Float64Array(0);
  const hourIdx = t => { const k = H.findIndex(h => new Date(h.t) >= new Date(t)); return k < 0 ? H.length - 1 : k; };

  function sampleQueue() {
    const hd = head(), at = k => H[Math.min(H.length - 1, k)]?.t;
    const r = v => Math.max(1, Math.round(v / 5) * 5);
    return [
      { name: 'llm-pretrain-run7', cls: 'pretrain', mw: r(hd * 0.55), hours: 30, deadline: at(110) },
      { name: 'lora-support-bot', cls: 'finetune', mw: r(hd * 0.25), hours: 10, deadline: at(40) },
      { name: 'embeddings-catalog', cls: 'embed', mw: r(hd * 0.2), hours: 8, deadline: at(150) },
      { name: 'eval-safety-suite', cls: 'eval', mw: r(hd * 0.15), hours: 6, deadline: at(30) },
    ].map((j, k) => ({ id: 'j' + Date.now().toString(36) + k, name: j.name, cls: j.cls, mw: j.mw, mwh: j.mw * j.hours, deadline: j.deadline, blocks: [] }));
  }
  function saveJobs() { store.set('jobs_' + FAC.id, JOBS.map(j => ({ ...j }))); }
  function loadJobs() {
    const saved = store.get('jobs_' + FAC.id, null);
    const valid = saved && saved.length && H.length && saved.every(j => j.deadline && new Date(j.deadline) > new Date(H[0].t));
    JOBS = valid ? saved : sampleQueue();
    if (!valid) schedule(); else recomputeUsed();
  }

  const want = h => h.surplus - h.shortage - h.tariff * 0.8 + (h.act === 'run' ? 10 : 0) - (h.act === 'limit' ? 25 : 0);
  function recomputeUsed() {
    USED = new Float64Array(H.length);
    JOBS.forEach(j => j.blocks.forEach(b => { for (let i = b.s; i < b.s + b.len && i < H.length; i++) USED[i] += j.mw; }));
  }
  function schedule() {
    const hd = head();
    USED = new Float64Array(H.length);
    const order = [...JOBS].sort((a, b) => new Date(a.deadline) - new Date(b.deadline));
    for (const j of order) {
      j.blocks = []; j.unplacedMwh = 0;
      const own = new Set(), dl = hourIdx(j.deadline), L = CLS[j.cls].min;
      let need = Math.ceil(j.mwh / j.mw - 1e-9);
      if (j.mw > hd) { j.unplacedMwh = j.mwh; continue; }
      const ok = i => i >= 0 && i < H.length && i <= dl && H[i].act !== 'pause' && !own.has(i) && USED[i] + j.mw <= hd + 1e-6;
      while (need > 0) {
        const len = Math.min(need, L);
        let best = null, bestScore = -Infinity;
        for (let s = 0; s + len - 1 <= Math.min(dl, H.length - 1); s++) {
          let sc = 0, good = true;
          for (let i = s; i < s + len; i++) { if (!ok(i)) { good = false; break; } sc += want(H[i]); }
          if (!good) continue;
          const adj = own.has(s - 1) || own.has(s + len);
          sc += adj ? (len < L ? 1e4 : 8) : 0; // keep blocks together: fewer checkpoints
          if (len < L && own.size && !adj) sc -= 1e4;
          if (sc > bestScore) { bestScore = sc; best = s; }
        }
        if (best === null) { j.unplacedMwh = Math.min(j.mwh, need * j.mw); break; }
        for (let i = best; i < best + len; i++) { own.add(i); USED[i] += j.mw; }
        need -= len;
      }
      j.blocks = toBlocks([...own]);
    }
    saveJobs();
  }
  function toBlocks(idx) {
    idx.sort((a, b) => a - b); const out = [];
    idx.forEach(i => { const l = out[out.length - 1]; if (l && l.s + l.len === i) l.len++; else out.push({ s: i, len: 1 }); });
    return out;
  }
  function jobStats(j) {
    const dl = hourIdx(j.deadline); let hrs = 0, clean = 0, throttle = 0, late = 0;
    j.blocks.forEach(b => { for (let i = b.s; i < b.s + b.len; i++) { hrs++; if (H[i]?.act === 'run') clean++; if (H[i] && (H[i].act === 'pause' || H[i].act === 'limit')) throttle++; if (i > dl) late++; } });
    const short = j.blocks.filter(b => b.len < CLS[j.cls].min).length;
    return { hrs, mwh: hrs * j.mw, clean, throttle, late, short, checkpoints: Math.max(0, j.blocks.length - 1) };
  }

  function renderQueue() {
    const rows = JOBS.map(j => {
      const s = jobStats(j), done = s.mwh >= j.mwh - 1e-6;
      const status = !done ? `<span class="sev critical">${n0(j.mwh - s.mwh)} MWh unplaced</span>` : s.late ? '<span class="sev warning">late</span>' : s.throttle ? '<span class="sev warning">in throttle hrs</span>' : '<span class="sev info" style="background:var(--run)">ready</span>';
      return `<tr><td><b>${esc(j.name)}</b></td><td><span class="chip"><i class="${CLS[j.cls].css}"></i>${CLS[j.cls].label}</span></td>
        <td>${n0(j.mw)}</td><td>${n0(j.mwh)}</td><td>${dd(j.deadline)} ${hh(j.deadline)}</td><td>${s.hrs} h · ${j.blocks.length} blk</td>
        <td>${s.hrs ? Math.round(s.clean / s.hrs * 100) : 0}%</td><td>${status}</td>
        <td><button class="btn" style="padding:3px 8px;font-size:11px" data-del="${esc(j.id)}" aria-label="Remove ${esc(j.name)}">✕</button></td></tr>`;
    }).join('');
    $('q_table').innerHTML = `<thead><tr><th>Job</th><th>Class</th><th>MW</th><th>MWh</th><th>Deadline</th><th>Placed</th><th>Clean hrs</th><th>Status</th><th></th></tr></thead><tbody>${rows || '<tr><td colspan="9" style="color:var(--text-muted)">Queue is empty. Add a job.</td></tr>'}</tbody>`;
    $('q_table').querySelectorAll('[data-del]').forEach(b => b.onclick = () => { JOBS = JOBS.filter(j => j.id !== b.dataset.del); recomputeUsed(); saveJobs(); refreshQueueViews(); });

    const warns = [];
    const hd = head(), over = [...USED].filter(u => u > hd + 1e-6).length;
    if (over) warns.push(`${over} hour(s) exceed contracted headroom of ${n0(hd)} MW.`);
    let rampViol = 0; for (let i = 1; i < USED.length; i++) if (Math.abs(USED[i] - USED[i - 1]) > FAC.ramp + 1e-6) rampViol++;
    if (rampViol) warns.push(`${rampViol} hourly step(s) are larger than the ${n0(FAC.ramp)} MW/h ramp limit. The agent spreads them at ≤20 MW/min, so a block can start a few minutes late.`);
    JOBS.forEach(j => { const s = jobStats(j);
      if (s.short) warns.push(`${esc(j.name)}: ${s.short} block(s) shorter than the ${CLS[j.cls].min} h minimum. Each costs a checkpoint.`);
      if (s.throttle) warns.push(`${esc(j.name)}: ${s.throttle} h placed in throttle or pause hours.`);
      if (j.mw > hd) warns.push(`${esc(j.name)} needs ${n0(j.mw)} MW but only ${n0(hd)} MW of flexible headroom exists under contract.`);
    });
    $('q_warn').innerHTML = warns.length ? warns.map(w => `<div>${w}</div>`).join('') : '<div class="ok">All jobs fit before their deadlines, inside contracted capacity, with no block below its minimum length.</div>';

    const tot = JOBS.reduce((a, j) => { const s = jobStats(j); a.mwh += s.mwh; a.hrs += s.hrs; a.clean += s.clean; return a; }, { mwh: 0, hrs: 0, clean: 0 });
    const next = USED.findIndex(u => u > 0);
    $('queue_summary').innerHTML = JOBS.length
      ? `${JOBS.length} jobs · ${n0(tot.mwh)} MWh placed · ${tot.hrs ? Math.round(tot.clean / tot.hrs * 100) : 0}% in clean-surplus hours${next >= 0 ? ` · next block <b>${dd(H[next].t)} ${hh(H[next].t)}</b>` : ''}${warns.length ? ` · <span style="color:var(--limit)">${warns.length} warning(s)</span>` : ''}`
      : 'No jobs queued.';
  }

  // ---------- gantt ----------
  function renderGantt() {
    const g = $('gantt'), n = H.length; if (!n) { g.innerHTML = '<div style="padding:14px;color:var(--text-muted)">No forecast available.</div>'; return; }
    const cols = `repeat(${n},1fr)`, hd = head();
    const dayStarts = H.map((h, i) => i === 0 || madridDate(h.t) !== madridDate(H[i - 1].t));
    const bg = H.map((h, i) => `<div class="${dayStarts[i] ? 'g-day' : ''}"></div>`).join('');
    let axis = ''; let span = 0, startI = 0;
    H.forEach((h, i) => { if (dayStarts[i] && i) { axis += `<div style="grid-column:span ${span}">${dd(H[startI].t)}</div>`; span = 0; startI = i; } span++; });
    axis += `<div style="grid-column:span ${span}">${dd(H[startI].t)}</div>`;
    const gridRow = H.map(h => `<div style="background:${C[h.act]};opacity:.55" title="${dd(h.t)} ${hh(h.t)} · ${LABELS[h.act]}"></div>`).join('');
    const capRow = H.map((h, i) => `<div style="position:relative"><div class="g-cap${USED[i] > hd + 1e-6 ? ' over' : ''}" style="left:0;right:0;height:${Math.min(100, USED[i] / Math.max(hd, 1) * 100)}%"></div></div>`).join('');
    const jobRows = JOBS.map(j => {
      const bars = j.blocks.map((b, k) => {
        const bad = [...Array(b.len)].some((_, x) => H[b.s + x] && (H[b.s + x].act === 'pause' || H[b.s + x].act === 'limit')) || b.s + b.len - 1 > hourIdx(j.deadline);
        return `<div class="g-bar ${CLS[j.cls].css}${bad ? ' warn' : ''}" tabindex="0" role="slider" aria-label="${esc(j.name)} block ${k + 1}, ${dd(H[b.s].t)} ${hh(H[b.s].t)}, ${b.len} hours. Arrow keys move it." data-job="${esc(j.id)}" data-blk="${k}" style="left:${b.s / n * 100}%;width:${b.len / n * 100}%">${b.len >= 3 ? hh(H[b.s].t) + ' · ' + b.len + 'h' : b.len + 'h'}</div>`;
      }).join('');
      const dl = hourIdx(j.deadline);
      return `<div class="g-row"><div class="g-label"><b>${esc(j.name)}</b><small>${n0(j.mw)} MW · ${CLS[j.cls].label}</small></div>
        <div class="g-track" data-track="${esc(j.id)}"><div class="g-bg" style="grid-template-columns:${cols}">${bg}</div>
        <div style="position:absolute;top:0;bottom:0;left:${(dl + 1) / n * 100}%;border-left:2px dashed var(--pause);opacity:.7" title="Deadline"></div>${bars}</div></div>`;
    }).join('');
    g.innerHTML = `<div class="g-row" style="min-height:22px"><div class="g-label"><small>Day</small></div><div class="g-axis" style="grid-template-columns:${cols}">${axis}</div></div>
      <div class="g-row" style="min-height:18px"><div class="g-label"><small>Grid advisory</small></div><div class="g-track"><div class="g-bg" style="grid-template-columns:${cols}">${gridRow}</div></div></div>
      ${jobRows}
      <div class="g-row" style="min-height:40px"><div class="g-label"><b>Flex load</b><small>of ${n0(hd)} MW headroom</small></div><div class="g-track"><div class="g-bg" style="grid-template-columns:${cols}">${capRow}</div></div></div>`;
    g.querySelectorAll('.g-bar').forEach(bindDrag);
  }

  function tryMove(job, k, newS) {
    const b = job.blocks[k], hd = head();
    if (newS < 0 || newS + b.len > H.length) return 'Outside the forecast horizon.';
    for (let i = newS; i < newS + b.len; i++) {
      const others = USED[i] - (i >= b.s && i < b.s + b.len ? job.mw : 0);
      if (others + job.mw > hd + 1e-6) return `Refused: ${dd(H[i].t)} ${hh(H[i].t)} would reach ${n0(others + job.mw + FAC.firm)} MW, above the ${n0(FAC.contract)} MW contract.`;
      if (job.blocks.some((o, m) => m !== k && i >= o.s && i < o.s + o.len)) return 'Refused: overlaps another block of the same job.';
    }
    return null;
  }
  function bindDrag(el) {
    const job = JOBS.find(j => j.id === el.dataset.job), k = +el.dataset.blk, track = el.parentElement;
    const commit = s => {
      const err = tryMove(job, k, s);
      if (err) { toast(err); renderGantt(); return; }
      job.blocks[k].s = s; job.blocks = toBlocks(job.blocks.flatMap(b => [...Array(b.len)].map((_, x) => b.s + x)));
      recomputeUsed(); saveJobs(); refreshQueueViews();
      const p = H[s]; if (p && (p.act === 'pause' || p.act === 'limit')) toast(`Moved into a ${LABELS[p.act].toLowerCase()} hour. Allowed, but flagged.`);
    };
    el.addEventListener('keydown', e => {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      e.preventDefault(); const focusId = el.dataset.job; commit(job.blocks[k].s + (e.key === 'ArrowRight' ? 1 : -1));
      const again = $('gantt').querySelector(`.g-bar[data-job="${CSS.escape(focusId)}"]`); if (again) again.focus();
    });
    el.addEventListener('pointerdown', e => {
      e.preventDefault(); el.setPointerCapture(e.pointerId); el.classList.add('dragging');
      const w = track.clientWidth / H.length, x0 = e.clientX, s0 = job.blocks[k].s; let s = s0;
      const move = ev => { s = Math.max(0, Math.min(H.length - job.blocks[k].len, s0 + Math.round((ev.clientX - x0) / w))); el.style.left = (s / H.length * 100) + '%';
        el.classList.toggle('bad', !!tryMove(job, k, s)); };
      const up = () => { el.removeEventListener('pointermove', move); el.removeEventListener('pointerup', up); el.removeEventListener('pointercancel', up); el.classList.remove('dragging'); if (s !== s0) commit(s); else renderGantt(); };
      el.addEventListener('pointermove', move); el.addEventListener('pointerup', up); el.addEventListener('pointercancel', up);
    });
  }

  // ---------- BRP nomination ----------
  let NOM = [];
  function buildNomination() {
    const imb = Math.max(0, +$('n_imb').value || 0), byDay = {};
    H.forEach((h, i) => (byDay[madridDate(h.t)] = byDay[madridDate(h.t)] || []).push(i));
    NOM = [];
    Object.values(byDay).forEach(idx => {
      const flat = idx.reduce((a, i) => a + USED[i], 0) / idx.length;
      idx.forEach(i => {
        const nominated = FAC.firm + flat, planned = FAC.firm + USED[i], d = planned - nominated, gate = new Date(new Date(H[i].t) - 3600e3);
        NOM.push({ t: H[i].t, nominated, planned, d, gate, open: gate > new Date(), exposure: Math.abs(d) * imb, period: H[i].period });
      });
    });
    const buy = NOM.filter(r => r.d > 0.05), sell = NOM.filter(r => r.d < -0.05);
    const nextGate = NOM.find(r => r.open && Math.abs(r.d) > 0.05);
    const mins = nextGate ? Math.round((nextGate.gate - new Date()) / 60000) : null;
    $('n_totals').innerHTML = statBox('To buy intraday', n0(buy.reduce((a, r) => a + r.d, 0)) + ' MWh', `${buy.length} hours`, 'var(--brand)')
      + statBox('To sell intraday', n0(-sell.reduce((a, r) => a + r.d, 0)) + ' MWh', `${sell.length} hours`, 'var(--limit)')
      + statBox('Exposure if not traded', '€' + n0(NOM.reduce((a, r) => a + r.exposure, 0)), `at €${imb}/MWh imbalance assumption`)
      + statBox('Next gate closure', mins == null ? '–' : (mins >= 60 ? Math.floor(mins / 60) + 'h ' : '') + (mins % 60) + 'm', nextGate ? `for delivery ${dd(nextGate.t)} ${hh(nextGate.t)}` : 'no open deltas');
    $('n_table').innerHTML = `<thead><tr><th>Delivery</th><th>Tariff</th><th>Nominated MWh</th><th>Planned MWh</th><th>Delta</th><th>Side</th><th>Gate closes</th><th>Exposure €</th></tr></thead><tbody>${
      NOM.slice(0, 72).map(r => `<tr style="${r.open ? '' : 'opacity:.45'}"><td>${dd(r.t)} ${hh(r.t)}</td><td>${r.period}</td><td>${n1(r.nominated)}</td><td>${n1(r.planned)}</td>
        <td class="${r.d > 0.05 ? 'buy' : r.d < -0.05 ? 'sell' : ''}">${r.d > 0 ? '+' : ''}${n1(r.d)}</td><td>${r.d > 0.05 ? 'BUY' : r.d < -0.05 ? 'SELL' : 'HOLD'}</td>
        <td>${r.open ? hh(r.gate) : 'closed'}</td><td>${n0(r.exposure)}</td></tr>`).join('')}</tbody>`;
  }

  // ---------- heatmap integration ----------
  function syncHeatmap() {
    window.PLAN_SET = PLAN_SET = new Set(H.filter((h, i) => USED[i] > 0).map(h => h.t));
    if (FORECAST) renderHeatmap(FORECAST);
  }
  function hourDetail(t) {
    const i = H.findIndex(h => h.t === t), h = i >= 0 ? H[i] : FORECAST.hourly.find(x => x.t === t);
    if (!h) return;
    const act = h.act || getAction(h.surplus, h.shortage, h.p_stressed), tr = tariff(t);
    const jobs = i >= 0 ? JOBS.filter(j => j.blocks.some(b => i >= b.s && i < b.s + b.len)) : [];
    const cell = (k, v, c) => `<div><div class="k">${k}</div><div class="v"${c ? ` style="color:${c}"` : ''}>${v}</div></div>`;
    $('hour_detail').innerHTML = cell('Hour', `${dd(t)} ${hh(t)}`) + cell('Advisory', LABELS[act], C[act]) + cell('Stress score', fmt(h.score, 0))
      + cell('Surplus / shortage', `${fmt(h.surplus, 0)} / ${fmt(h.shortage, 0)}`) + cell('Stress probability', fmt(h.p_stressed * 100, 0) + '%')
      + cell('Tariff period', `${tr.period} · €${tr.eur}/MWh`) + cell('Recommended setpoint', `${n0(setpoint(act))} MW`)
      + cell('Queue this hour', jobs.length ? jobs.map(j => esc(j.name)).join(', ') : 'nothing scheduled');
    document.querySelectorAll('.hm-cell.selected').forEach(c => c.classList.remove('selected'));
    const c = document.querySelector(`.hm-cell[data-t="${CSS.escape(t)}"]`); if (c) c.classList.add('selected');
  }

  // ---------- alerts ----------
  const RULE_DEFAULTS = { short: 70, surp: 70, prob: 50, lead: 48, price: 200, stale: 120, slack: true, pd: false, mail: false };
  let RULES = Object.assign({}, RULE_DEFAULTS, store.get('rules', {}));
  let ACKED = new Set(store.get('acked', []));
  let EVENTS = [];
  const ruleIds = { short: 'r_short', surp: 'r_surp', prob: 'r_prob', lead: 'r_lead', price: 'r_price', stale: 'r_stale' };
  function dataAgeMin() { return LATEST ? Math.round((Date.now() - new Date(LATEST.updated_at || LATEST.time)) / 60000) : Infinity; }

  function computeEvents() {
    const ev = [], now = Date.now();
    if (LATEST) {
      const age = dataAgeMin();
      if (age > RULES.stale) ev.push({ id: 'stale', sev: 'warning', title: `Grid data is ${age} min old`, start: LATEST.updated_at, action: 'Agent holds firm load after its 30 min watchdog. Check the hourly GitHub Action.', now: true });
      if (LATEST.shortage_score >= RULES.short) ev.push({ id: 'now_short', sev: 'critical', title: `Shortage stress now (${fmt(LATEST.shortage_score, 0)})`, start: LATEST.time, action: `Drain flexible partitions to ${n0(setpoint('pause'))} MW. Checkpoint first (10 min).`, now: true });
      if (LATEST.surplus_score >= RULES.surp) ev.push({ id: 'now_surp', sev: 'warning', title: `Surplus / overvoltage risk now (${fmt(LATEST.surplus_score, 0)})`, start: LATEST.time, action: `Raise flexible load toward ${n0(setpoint('run'))} MW to absorb surplus.`, now: true });
      if (LATEST.price >= RULES.price) ev.push({ id: 'now_price', sev: 'warning', title: `Spot price ${fmt(LATEST.price, 0)} €/MWh`, start: LATEST.time, action: 'Defer deferrable batches. Check the queue for movable blocks.', now: true });
    }
    if (typeof DISPATCH_REC !== 'undefined' && DISPATCH_REC && DISPATCH_REC.security && !DISPATCH_REC.security.signed)
      ev.push({ id: 'unsigned', sev: 'info', title: 'Directive feed is unsigned', start: DISPATCH_REC.generated_at, action: 'Keep agents in advisory mode until GRIDFLEX_HMAC_KEY is configured.', now: true });
    const horizon = H.filter(h => new Date(h.t) - now <= RULES.lead * 3600e3);
    const tests = [
      { key: 'short', sev: 'critical', f: h => h.shortage >= RULES.short, title: 'Forecast shortage stress', action: () => `Pause flexible load. Pre-drain at T-10 min. Setpoint ${n0(setpoint('pause'))} MW.` },
      { key: 'surp', sev: 'warning', f: h => h.surplus >= RULES.surp, title: 'Forecast surplus / overvoltage window', action: () => `Pull deferrable jobs into this window, up to ${n0(setpoint('run'))} MW.` },
      { key: 'prob', sev: 'warning', f: h => h.p_stressed * 100 >= RULES.prob, title: 'High stress probability', action: () => 'Avoid starting long pre-training blocks here. Keep checkpoints fresh.' },
    ];
    for (const tst of tests) {
      let ep = null;
      const flush = () => { if (!ep) return; const i0 = ep.from, i1 = ep.to;
        const mwh = JOBS.reduce((a, j) => a + j.blocks.reduce((b, bl) => b + Math.max(0, Math.min(bl.s + bl.len, i1 + 1) - Math.max(bl.s, i0)) * j.mw, 0), 0);
        ev.push({ id: `${tst.key}_${H[i0].t}`, sev: tst.sev, title: `${tst.title} · ${i1 - i0 + 1} h`, start: H[i0].t, end: H[i1].t, peak: ep.peak, action: tst.action(), queueMwh: mwh }); ep = null; };
      horizon.forEach(h => { if (tst.f(h)) { if (ep && ep.to === h.i - 1) { ep.to = h.i; ep.peak = Math.max(ep.peak, h.score); } else { flush(); ep = { from: h.i, to: h.i, peak: h.score }; } } else flush(); });
      flush();
    }
    const rank = { critical: 0, warning: 1, info: 2 };
    EVENTS = ev.sort((a, b) => (a.now === b.now ? 0 : a.now ? -1 : 1) || rank[a.sev] - rank[b.sev] || new Date(a.start) - new Date(b.start));
  }
  function ttb(e) {
    if (e.now) return 'now';
    const m = Math.round((new Date(e.start) - Date.now()) / 60000);
    return m <= 0 ? 'now' : m < 60 ? `in ${m} min` : m < 2880 ? `in ${Math.round(m / 60)} h` : `in ${Math.round(m / 1440)} d`;
  }
  function payloads(e) {
    const out = {}, src = `gridflex/${FAC.id}`;
    const when = e.now ? 'now' : `${dd(e.start)} ${hh(e.start)}${e.end ? '–' + hh(new Date(new Date(e.end).getTime() + 3600e3)) : ''}`;
    if (RULES.slack) out.slack = { channel: '#grid-ops', text: `[${e.sev.toUpperCase()}] ${e.title} (${when})`,
      blocks: [{ type: 'section', text: { type: 'mrkdwn', text: `*${e.title}*\n${when} · ${FAC.name}\n> ${e.action}` } },
               { type: 'context', elements: [{ type: 'mrkdwn', text: `Queue affected: ${n0(e.queueMwh || 0)} MWh · source ${src}` }] }] };
    if (RULES.pd && e.sev === 'critical') out.pagerduty = { routing_key: '<your-integration-key>', event_action: 'trigger', dedup_key: `${src}/${e.id}`,
      payload: { summary: `${e.title} at ${FAC.name}`, severity: 'critical', source: src, timestamp: new Date(e.start).toISOString(), custom_details: { action: e.action, peak_score: e.peak, queue_mwh: e.queueMwh } } };
    if (RULES.mail) out.email = { to: 'energy-desk@<your-company>', subject: `[GridFlex] ${e.title} – ${when}`, body: `${e.action}\n\nFacility: ${FAC.name}\nQueue affected: ${n0(e.queueMwh || 0)} MWh` };
    return Object.keys(out).length ? out : { note: 'No channel enabled for this severity.' };
  }
  function renderAlerts() {
    computeEvents();
    const open = EVENTS.filter(e => !ACKED.has(e.id) && e.sev !== 'info');
    const cnt = $('alert_count'); cnt.hidden = !open.length; cnt.textContent = open.length;
    $('feed_desc').textContent = `${EVENTS.length} event(s) in the next ${RULES.lead} h · ${open.length} open · forecast issued ${FORECAST ? dd(FORECAST.issued_at) + ' ' + hh(FORECAST.issued_at) : '–'}`;
    $('alert_feed').innerHTML = EVENTS.length ? EVENTS.map((e, k) => `<div class="feed-item${ACKED.has(e.id) ? ' acked' : ''}" data-k="${k}" tabindex="0" role="button" aria-label="Preview ${esc(e.title)}">
        <span class="sev ${e.sev}">${e.sev}</span>
        <div><div style="font-weight:700;color:#fff">${esc(e.title)}</div><div style="font-size:12px;color:var(--text-muted)">${esc(e.action)}${e.queueMwh ? ` · ${n0(e.queueMwh)} MWh of queue inside` : ''}</div></div>
        <div style="text-align:right"><div class="when">${ttb(e)}</div>${e.now ? '' : `<div class="when">${dd(e.start)} ${hh(e.start)}</div>`}
        ${ACKED.has(e.id) ? '<div class="when">acknowledged</div>' : `<button class="btn" style="padding:2px 8px;font-size:11px;margin-top:3px" data-ack="${esc(e.id)}">Ack</button>`}</div></div>`).join('')
      : '<div class="note">No events match your rules in this window. Lower a threshold to test the flow.</div>';
    $('alert_feed').querySelectorAll('.feed-item').forEach(el => {
      const show = () => { $('alert_payload').textContent = JSON.stringify(payloads(EVENTS[+el.dataset.k]), null, 2); };
      el.onclick = show; el.onkeydown = ev => { if (ev.key === 'Enter') show(); };
    });
    $('alert_feed').querySelectorAll('[data-ack]').forEach(b => b.onclick = ev => { ev.stopPropagation(); ACKED.add(b.dataset.ack); store.set('acked', [...ACKED].slice(-300)); renderAlerts(); });
    const top = open.find(e => e.now || new Date(e.start) - Date.now() < 12 * 3600e3);
    const ban = $('alert_banner');
    if (top) {
      ban.hidden = false; ban.className = `alert-banner sev-${top.sev}`;
      ban.innerHTML = `<div><span class="sev ${top.sev}">${top.sev}</span> <b style="margin-left:6px">${esc(top.title)}</b> <span style="color:var(--text-muted)">· ${ttb(top)} · ${esc(top.action)}</span></div>
        <div style="display:flex;gap:6px"><button class="btn" id="ban_view">View alerts</button><button class="btn" id="ban_ack">Acknowledge</button></div>`;
      $('ban_view').onclick = () => openDrawer(true);
      $('ban_ack').onclick = () => { ACKED.add(top.id); store.set('acked', [...ACKED].slice(-300)); renderAlerts(); };
    } else ban.hidden = true;
  }
  function setupAlerts() {
    const fill = () => { Object.entries(ruleIds).forEach(([k, id]) => $(id).value = RULES[k]); $('c_slack').checked = RULES.slack; $('c_pd').checked = RULES.pd; $('c_mail').checked = RULES.mail; };
    fill();
    const read = () => { Object.entries(ruleIds).forEach(([k, id]) => { const v = +$(id).value; if (Number.isFinite(v)) RULES[k] = v; });
      RULES.slack = $('c_slack').checked; RULES.pd = $('c_pd').checked; RULES.mail = $('c_mail').checked; store.set('rules', RULES); renderAlerts(); };
    [...Object.values(ruleIds), 'c_slack', 'c_pd', 'c_mail'].forEach(id => $(id).addEventListener('change', read));
    $('r_ackall').onclick = () => { EVENTS.forEach(e => ACKED.add(e.id)); store.set('acked', [...ACKED].slice(-300)); renderAlerts(); };
    $('r_defaults').onclick = () => { RULES = Object.assign({}, RULE_DEFAULTS); store.set('rules', RULES); fill(); renderAlerts(); };
    $('alert_bell').onclick = () => openDrawer(true);
  }

  // ---------- header status ----------
  function renderStatus() {
    const age = dataAgeMin(), pill = $('fresh_pill');
    $('fresh_val').textContent = !Number.isFinite(age) ? '–' : age < 60 ? `${age} min ago` : `${Math.round(age / 60)} h ago`;
    pill.className = 'telemetry-pill ' + (age <= 90 ? 'pill-ok' : age <= 180 ? 'pill-warn' : 'pill-bad');
    const sig = typeof DISPATCH_REC !== 'undefined' && DISPATCH_REC && DISPATCH_REC.security;
    $('badge_sig').innerHTML = sig && sig.signed ? '🔐 Directive <b style="color:var(--brand)">HMAC-signed</b>' : '🔓 Directive <b style="color:var(--limit)">unsigned · advisory only</b>';
    $('badge_contract').innerHTML = `📐 Contract <b>${n0(FAC.contract)} MW</b> · firm ${n0(FAC.firm)} MW`;
  }

  // ---------- 2030 sliders ----------
  let PROFILE = null, RUN = null, raf = 0;
  const NAT = [
    ['solarGW', 'Solar PV (GW)', 20, 120, 1], ['windGW', 'Wind (GW)', 20, 100, 1], ['nuclearGW', 'Nuclear (GW)', 0, 7.1, 0.1],
    ['storageGW', 'Battery power (GW) · PNIEC 22 GW = 12 GW BESS + pumped hydro', 0, 40, 1], ['storageHours', 'Battery duration (h)', 1, 10, 0.5], ['demandGrowthPct', 'Demand growth vs 2024 (%)', 0, 40, 1],
    ['exportGW', 'Export capacity (GW)', 2, 15, 0.5], ['dcFleetGW', 'National DC fleet (GW)', 0, 10, 0.1], ['dcFlexShare', 'DC flexible share', 0, 0.9, 0.05],
  ];
  const SITE = [['siteMW', 'Site connection (MW)', 50, 2000, 50], ['siteFlexShare', 'Site flexible share', 0, 0.9, 0.05],
    ['siteBessMW', 'Co-located battery (MW)', 0, 500, 10], ['siteBessHours', 'Battery duration (h)', 1, 8, 1], ['valueEur', 'Value of soaked energy (€/MWh)', 0, 150, 5]];
  const PRESETS = {
    baseline_2024: { solarGW: 30.5, windGW: 31, nuclearGW: 7.1, storageGW: 3.3, storageHours: 6, demandGrowthPct: 0, dcFleetGW: 0.5, dcSmart: false },
    unmanaged_2030: { solarGW: 76, windGW: 62, nuclearGW: 5, storageGW: 0, storageHours: 4, demandGrowthPct: 15, dcFleetGW: 3, dcSmart: false },
    pniec_2030: { solarGW: 76, windGW: 62, nuclearGW: 5, storageGW: 12, storageHours: 4, demandGrowthPct: 15, dcFleetGW: 3, dcSmart: false },
    gridflex_2030: { solarGW: 76, windGW: 62, nuclearGW: 5, storageGW: 12, storageHours: 4, demandGrowthPct: 15, dcFleetGW: 3, dcSmart: true },
  };
  let INP = Object.assign({}, window.Planner2030 ? Planner2030.DEFAULTS : {}, { valueEur: 50 }, store.get('p2030', {}));
  function sliderHTML(list) {
    return list.map(([k, label, lo, hi, st]) => `<div><label for="sl_${k}">${label} <b id="slv_${k}"></b></label><input type="range" id="sl_${k}" min="${lo}" max="${hi}" step="${st}" value="${INP[k]}"></div>`).join('');
  }
  function setup2030(sc) {
    if (!$('sl_national')) return;
    $('sl_national').innerHTML = sliderHTML(NAT) + `<div><label class="toggle" style="margin-top:14px"><input type="checkbox" id="sl_dcSmart"${INP.dcSmart ? ' checked' : ''}> GridFlex orchestration for the DC fleet</label></div>`;
    $('sl_site').innerHTML = sliderHTML(SITE);
    [...NAT, ...SITE].forEach(([k]) => $('sl_' + k).addEventListener('input', e => { INP[k] = +e.target.value; schedule2030(); }));
    $('sl_dcSmart').addEventListener('change', e => { INP.dcSmart = e.target.checked; schedule2030(); });
    document.querySelectorAll('.scenario-btn').forEach(btn => btn.addEventListener('click', () => {
      Object.assign(INP, PRESETS[btn.dataset.scen] || {});
      [...NAT, ...SITE].forEach(([k]) => $('sl_' + k).value = INP[k]); $('sl_dcSmart').checked = INP.dcSmart; schedule2030();
    }));
    fetch('data/profile_2024_hourly.json', { cache: 'no-store' }).then(r => r.json()).then(p => { PROFILE = p; schedule2030(); })
      .catch(() => { $('sl_out').innerHTML = '<div class="note">Hourly profile could not be loaded.</div>'; });
  }
  function schedule2030() { cancelAnimationFrame(raf); raf = requestAnimationFrame(run2030); }
  function run2030() {
    [...NAT, ...SITE].forEach(([k, , , , st]) => $('slv_' + k).textContent = st < 1 ? (k.includes('Share') ? Math.round(INP[k] * 100) + '%' : INP[k].toFixed(1)) : n0(INP[k]));
    store.set('p2030', INP);
    if (!PROFILE) return;
    RUN = Planner2030.run(PROFILE, INP);
    $('sl_out').innerHTML = statBox('Clean energy curtailed', n1(RUN.curtailment_twh) + ' TWh', `${n0(RUN.curtailment_hours)} hours with curtailment`, 'var(--limit)')
      + statBox('Hours needing gas or imports', n0(RUN.deficit_hours), `${n1(RUN.deficit_twh)} TWh after batteries`)
      + statBox('Grid clean share', Math.round(RUN.clean_share * 100) + '%', `exports ${n1(RUN.export_twh)} TWh`, 'var(--brand)')
      + statBox('DC fleet clean share', Math.round(RUN.dc_clean_share * 100) + '%', `${n1(RUN.dc_energy_twh)} TWh consumed`, 'var(--accent)');
    const value = RUN.site_soaked_gwh * 1000 * INP.valueEur / 1e6;
    $('sl_site_out').innerHTML = statBox('Your site soaks', n0(RUN.site_soaked_gwh) + ' GWh/yr', 'of would-be curtailed clean power', 'var(--brand)')
      + statBox('Value at your assumption', '€' + n1(value) + 'M/yr', `${INP.valueEur} €/MWh × soaked energy`)
      + statBox('Hours at full flex', n0(RUN.site_full_flex_hours), 'flexible partition fully on curtailed power')
      + statBox('Battery cycles / yr', INP.siteBessMW > 0 ? n0(RUN.site_bess_cycles) : '–', INP.siteBessMW > 0 ? `${n0(RUN.site_bess_soaked_gwh)} GWh shifted to night` : 'no co-located battery');
    render2030Week();
    if (!run2030.noted) { run2030.noted = true; setTimeout(note2030, 0); }
  }
  let weekChart = null;
  function render2030Week() {
    if (!$('chart_2030')) return;
    if (!RUN || !$('tab-2030').classList.contains('active') && weekChart) return;
    const t0 = new Date(PROFILE.start).getTime(), s0 = Math.round((new Date('2024-06-17T00:00:00+02:00').getTime() - t0) / 3600e3);
    const S = RUN.series, pts = arr => Array.from({ length: 168 }, (_, k) => ({ x: t0 + (s0 + k) * 3600e3, y: arr[s0 + k] }));
    const ds = [
      { label: 'Solar', data: pts(S.solar), borderColor: '#facc15', backgroundColor: 'rgba(250,204,21,.15)', fill: true },
      { label: 'Wind', data: pts(S.wind), borderColor: '#38bdf8' },
      { label: 'Demand incl. DC', data: pts(S.load), borderColor: '#f1f5f9', borderWidth: 2 },
      { label: 'DC fleet load', data: pts(S.dc), borderColor: '#10b981', backgroundColor: 'rgba(16,185,129,.25)', fill: true },
      { label: 'Battery charging', data: pts(S.charge), borderColor: '#a855f7', borderDash: [4, 3] },
      { label: 'Curtailed', data: pts(S.curt), borderColor: '#ef4444', backgroundColor: 'rgba(239,68,68,.25)', fill: true },
    ].map(d => Object.assign({ pointRadius: 0, borderWidth: 1.6, tension: 0.25, fill: false }, d));
    if (weekChart) { weekChart.data.datasets.forEach((d, k) => d.data = ds[k].data); weekChart.update('none'); return; }
    if (window.scenChartInstance) scenChartInstance.destroy();
    weekChart = new Chart($('chart_2030').getContext('2d'), { type: 'line', data: { datasets: ds }, options: {
      responsive: true, maintainAspectRatio: false, animation: false, interaction: { mode: 'index', intersect: false },
      plugins: { legend: { position: 'bottom', labels: { boxWidth: 10, color: '#94a3b8', font: { size: 11 } } },
        tooltip: { callbacks: { label: c => `${c.dataset.label}: ${fmt(c.parsed.y, 1)} GW` } } },
      scales: { x: { type: 'time', time: { displayFormats: { day: 'EEE dd MMM', hour: 'HH:mm' } }, grid: { color: 'rgba(255,255,255,0.05)' }, ticks: { color: '#64748b' } },
        y: { title: { display: true, text: 'GW', color: '#64748b' }, grid: { color: 'rgba(255,255,255,0.05)' }, ticks: { color: '#64748b' } } } } });
  }


  // ---------- alerts drawer ----------
  let drawerOpener = null;
  function openDrawer(open) {
    const d = $('tab-alerts'), bd = $('drawer_backdrop');
    if (open) drawerOpener = document.activeElement;
    d.classList.toggle('open', open); bd.hidden = !open; d.setAttribute('aria-hidden', String(!open));
    if (open) { renderAlerts(); $('drawer_close').focus(); } else if (drawerOpener && drawerOpener.focus) drawerOpener.focus();
  }

  // ---------- story: what it saves / can I trust it ----------
  let WEEK_STUDY = null, TRACK = null;
  function renderStory() {
    if (!SCHEDULER || !$('story_sav')) return;
    const ent = SCHEDULER.enterprise_ppa || SCHEDULER, spot = SCHEDULER, k = FAC.mw / 500;
    const savE = ent.savings.cost_eur_m * k, savS = spot.savings.cost_eur_m * k;
    $('story_sav').textContent = '€' + n1(savE) + 'M / yr';
    $('story_sav_sub').innerHTML = `${n1(ent.savings.cost_pct * 100)}% of the power bill with a 70% PPA + 6.2TD tariffs, ${n1(ent.savings.co2_pct * 100)}% less CO₂. On pure spot: €${n1(savS)}M (${n1(spot.savings.cost_pct * 100)}%). Scaled from a 500 MW study to ${n0(FAC.mw)} MW.`;
    const rows = [];
    if (WEEK_STUDY) rows.push(['Planning a week ahead with the forecast', n1(WEEK_STUDY.plans.week_forecast.saving_vs_flat_pct * 100) + '%', 'Spot prices, forecast only (never trained on the test year). A perfect forecast would give ' + n1(WEEK_STUDY.plans.week_perfect.saving_vs_flat_pct * 100) + '%.']);
    rows.push(['Realistic scheduler, spot billing', n1(spot.savings.cost_pct * 100) + '%', 'Adds ramp limits, ≥3 h blocks, checkpoint overhead, 6.2TD tariffs. This is what the queue and agent do.']);
    rows.push(['Realistic scheduler, enterprise billing', n1(ent.savings.cost_pct * 100) + '%', 'Same plan, but 70% of the energy is on a fixed PPA, so only 30% responds to the spot price. The figure to use for a PPA customer.']);
    if (false && SCEN2030) { const v = SCEN2030.value_delivered, c = SCEN2030.scenarios.pniec_2030; rows.push(['2030 PNIEC scenario', n1(v.annual_energy_savings_eur_m / c.dc_annual_cost_eur_m * 100) + '%', 'A 3 GW fleet in 2030 on a synthetic price model: order of magnitude only. Its value is the ' + n1(v.clean_curtailment_soaked_twh) + ' TWh of clean power soaked.']); }
    $('story_layers').innerHTML = `<table class="tbl"><thead><tr><th>Figure</th><th>Saving</th><th>What it includes</th></tr></thead><tbody>${rows.map(r => `<tr><td><b>${r[0]}</b></td><td>${r[1]}</td><td style="color:var(--text-muted)">${r[2]}</td></tr>`).join('')}</tbody></table>`;
    renderTrust();
  }
  function renderTrust() {
    if (!$('story_acc')) return;
    const d1 = TRACK && TRACK.by_lead && TRACK.by_lead.find(b => b.lead_days === 1);
    const bt = TRACK && TRACK.backtest && TRACK.backtest.by_lead.find(b => b.lead_days === 1);
    $('story_acc').textContent = d1 ? `${n1(d1.mae)} pts` : '–';
    $('story_acc_sub').innerHTML = d1 ? `Average next-day error on ${n0(d1.hours)} live hours${bt ? ` (backtest ${n1(bt.mae)}; a naive guess ${n1(bt.baseline_mae)})` : ''}. Hours ranked at ${d1.within_day_rank ?? '–'}.` : 'Live scorecard not available yet.';
    const sig = DISPATCH_REC && DISPATCH_REC.security && DISPATCH_REC.security.signed, age = dataAgeMin();
    $('story_trust').innerHTML = `Data ${Number.isFinite(age) ? (age < 60 ? age + ' min' : Math.round(age / 60) + ' h') + ' old' : 'age unknown'} · feed ${sig ? '<b style="color:var(--brand)">signed</b>' : '<b style="color:var(--limit)">unsigned</b>'} · the forecast tends to understate peaks, so alerts also use the stress probability.`;
  }
  function note2030() {
    if (!PROFILE || !SCEN2030 || !$('note_2030')) return;
    const f = o => Planner2030.run(PROFILE, Object.assign({}, INP, o)).curtailment_twh;
    const here = [f(PRESETS.unmanaged_2030), f(PRESETS.pniec_2030), f(PRESETS.gridflex_2030)].map(n1);
    const sc = SCEN2030.scenarios;
    $('note_2030').innerHTML = `Browser model at the three presets: curtailment ${here.join(' / ')} TWh, against ${[sc.unmanaged_2030, sc.pniec_2030, sc.gridflex_2030].map(x => n1(x.curtailment_twh)).join(' / ')} TWh in the full Python model (hourly vs 15-minute steps). Sizing tool, not a grid study: no transmission limits inside Spain, no price response.`;
  }

  // ---------- grid services ----------
  const SERVICES = [
    ['Technical constraint resolution', 'P.O. 3.2', 'Raise load in surplus / overvoltage hours, cut it in shortage hours, scheduled day-ahead', 'partial', 'Signed hourly plan exists. REE must accept the site as a constraint-resolution resource.'],
    ['Voltage control', 'P.O. 7.4 (revised 2025)', 'Reactive power from UPS / power-electronics front ends at the 400 kV connection', 'gap', 'Needs inverter-capable hardware, a reactive-power controller and qualification. GridFlex only forecasts voltage-stress hours today.'],
    ['Automatic frequency restoration (aFRR)', 'P.O. 7.2', 'Follow a 4-second REE setpoint on flexible partitions', 'gap', 'Needs a BSP, real-time telemetry to REE and second-level control. The agent works in minutes.'],
    ['Manual frequency restoration (mFRR)', 'P.O. 7.3', 'Activate a bid within about 12.5 min (up: cut load, down: add load)', 'partial', 'The agent can drain or boost in ≤15 min with checkpointing. Needs BSP bidding and prequalification.'],
    ['Replacement reserve (RR)', 'P.O. 3.3', 'Slower block activation, tens of minutes', 'partial', 'Fits checkpointable pre-training well. Needs BSP and prequalification.'],
    ['Active demand response (SRAD)', 'REE SRAD auctions', 'Cut load on REE order during system stress, paid for availability', 'partial', 'Throttle path and watchdog exist. Needs auction registration and metering per partition.'],
  ];
  const LABEL = { ready: ['svc-ready', 'Ready'], partial: ['svc-partial', 'Partial'], gap: ['svc-gap', 'Gap'] };
  function setupServices() {
    if (!$('svc_table')) return;
    $('svc_table').innerHTML = `<thead><tr><th>Service</th><th>Procedure</th><th>What the campus does</th><th>GridFlex today</th><th>What is missing</th></tr></thead><tbody>${
      SERVICES.map(r => `<tr><td><b>${r[0]}</b></td><td>${r[1]}</td><td>${r[2]}</td><td class="${LABEL[r[3]][0]}">${LABEL[r[3]][1]}</td><td style="color:var(--text-muted)">${r[4]}</td></tr>`).join('')}</tbody>`;
    const calc = () => {
      const v = id => Math.max(0, +$(id).value || 0);
      const mw = v('v_mw'), avail = mw * v('v_avail'), act = mw * v('v_hours') * v('v_act'), soak = mw * v('v_soak') * v('v_soakp');
      const gross = avail + act + soak, net = gross * (1 - Math.min(100, v('v_fee')) / 100);
      const ent = SCHEDULER && (SCHEDULER.enterprise_ppa || SCHEDULER).savings;
      const savings = ent ? ent.cost_eur_m * FAC.mw / 500 : null;
      $('v_out').innerHTML = statBox('Availability', '€' + n1(avail / 1e6) + 'M', 'per year') + statBox('Activation', '€' + n1(act / 1e6) + 'M', `${n0(mw * v('v_hours'))} MWh`)
        + statBox('Constraint soak', '€' + n1(soak / 1e6) + 'M', `${n0(mw * v('v_soak'))} MWh`)
        + statBox('Net after fee', '€' + n1(net / 1e6) + 'M', savings != null ? `vs €${n1(savings)}M/yr energy savings at ${n0(FAC.mw)} MW (enterprise billing)` : '', 'var(--brand)');
    };
    ['v_mw', 'v_avail', 'v_hours', 'v_act', 'v_soak', 'v_soakp', 'v_fee'].forEach(id => $(id).addEventListener('input', calc));
    $('v_mw').value = Math.round(head() * 0.5);
    calc(); Ops._svcCalc = calc;
  }
  function renderChecklist() {
    if (!$('svc_check')) return;
    const signed = typeof DISPATCH_REC !== 'undefined' && DISPATCH_REC?.security?.signed;
    const items = [
      ['Signed dispatch directives (HMAC)', signed ? 'ready' : 'partial', signed ? 'Feed is signed.' : 'Code ready. Set the GRIDFLEX_HMAC_KEY secret to turn it on.'],
      ['Contracted-capacity guard', 'ready', 'Scheduler, queue and API never plan above potencia contratada.'],
      ['Ramp governor + checkpoint pre-drain', 'ready', 'Agent ramps at ≤20 MW/min and signals Slurm 10 min before a drain.'],
      ['BRP nomination export', 'ready', 'Hourly deltas with gate closure (queue tab, /api/v1?view=nomination).'],
      ['Watchdog fail-safe', 'ready', 'Agent reverts to firm load after 30 min without a valid directive.'],
      ['Per-partition fiscal metering (telemedida)', 'partial', 'Needed to prove delivered flexibility. Site metering project.'],
      ['Audit log of executed directives', 'partial', 'Agent logs locally. Needs tamper-evident storage for REE and auditors.'],
      ['BSP / aggregator agreement', 'gap', 'Commercial: a balancing service provider bids the campus into REE markets.'],
      ['REE prequalification test', 'gap', 'Per-service activation test once the BSP is in place.'],
    ];
    $('svc_check').innerHTML = items.map(([t, s, d]) => `<div class="feed-item" style="grid-template-columns:70px 1fr"><span class="${LABEL[s][0]}">${LABEL[s][1]}</span><div><b>${t}</b><div style="font-size:12px;color:var(--text-muted)">${d}</div></div></div>`).join('');
  }

  // ---------- API console ----------
  function setupApi() {
    const ids = ['a_view', 'a_fac', 'a_firm', 'a_con', 'a_ppa', 'a_hours'];
    const url = () => `/api/v1?view=${encodeURIComponent($('a_view').value)}&facility_mw=${+$('a_fac').value}&firm_mw=${+$('a_firm').value}&contracted_mw=${+$('a_con').value}&ppa_share=${+$('a_ppa').value}&hours=${+$('a_hours').value}&facility_id=${encodeURIComponent(FAC.id)}`;
    const show = () => $('a_url').textContent = 'GET ' + url();
    ids.forEach(id => $(id).addEventListener('input', show));
    Ops._apiSync = () => { $('a_fac').value = FAC.mw; $('a_firm').value = FAC.firm; $('a_con').value = FAC.contract; show(); };
    Ops._apiSync();
    $('a_send').onclick = async () => {
      $('a_out').textContent = 'Requesting…';
      try {
        const key = $('a_key').value.trim();
        const r = await fetch(url(), { cache: 'no-store', headers: key ? { 'X-API-Key': key } : {} });
        const txt = await r.text(); let body; try { body = JSON.stringify(JSON.parse(txt), null, 2); } catch (e) { throw new Error('not JSON'); }
        $('a_out').textContent = `HTTP ${r.status} · mode ${r.headers.get('X-GridFlex-Mode') || '–'}\nX-GridFlex-Signature: ${r.headers.get('X-GridFlex-Signature') || '(unsigned: no server key)'}\n\n${body}`;
      } catch (e) {
        $('a_out').textContent = 'The live API runs on the Vercel deployment (api/v1.js). It is not served from a static preview or a local file.';
      }
    };
  }


  // ---------- forecast vs actual ----------
  let trackChart = null;
  function renderTrack(tr) {
    TRACK = tr; renderTrust();
    if (!tr || !tr.series) { $('track_card').hidden = true; return; }
    const live = Object.fromEntries((tr.by_lead || []).map(b => [b.lead_days, b]));
    const bt = Object.fromEntries(((tr.backtest && tr.backtest.by_lead) || []).map(b => [b.lead_days, b]));
    const v = (x, d = 1) => x == null ? '–' : Number(x).toFixed(d);
    const pct = x => x == null ? '–' : Math.round(x * 100) + '%';
    const rows = [1, 2, 3, 5, 7].filter(l => live[l] || bt[l]).map(l => {
      const L = live[l], B = bt[l];
      return `<tr><td><b>${l} day${l > 1 ? 's' : ''}</b></td><td>${L ? v(L.mae) : '–'} <span style="color:var(--text-dim)">/ ${B ? v(B.mae) : '–'}</span></td>
        <td>${L ? v(L.within_day_rank, 2) : '–'} <span style="color:var(--text-dim)">/ ${B ? v(B.within_day_rank, 2) : '–'}</span></td>
        <td>${L && L.actual_stressed_hours ? `${L.caught}/${L.actual_stressed_hours}` : '–'} <span style="color:var(--text-dim)">/ ${B ? pct(B.alarm_recall) : '–'}</span></td>
        <td style="color:var(--text-muted)">${L ? n0(L.hours) + ' h' : '–'}</td></tr>`;
    }).join('');
    $('track_table').innerHTML = `<thead><tr><th>Ahead</th><th title="Average error in score points (0–100)">Avg error</th><th title="How well it orders the hours of a day, 1 = perfect">Hour ranking</th><th title="Stressed hours flagged in advance">Stress caught</th><th>Scored</th></tr></thead><tbody>${rows}</tbody>`;
    $('track_events').innerHTML = (tr.events || []).slice(-4).reverse().map(e => {
      const ok = e.hours_flagged_d1 >= e.hours, some = e.hours_flagged_d1 > 0;
      return `<div class="feed-item" style="grid-template-columns:auto 1fr"><span class="sev ${ok ? 'info' : some ? 'warning' : 'critical'}" ${ok ? 'style="background:var(--run)"' : ''}>${ok ? 'caught' : some ? 'partly' : 'missed'}</span>
        <div style="font-size:12px"><b>${e.kind} stress · ${dd(e.start)} ${hh(e.start)} · ${e.hours} h, peak ${v(e.peak, 0)}</b><br>
        <span style="color:var(--text-muted)">${e.had_forecast ? `Day-ahead forecast peaked at ${v(e.forecast_peak_d1, 0)} and flagged ${e.hours_flagged_d1} of ${e.hours} hours.` : 'No archived day-ahead forecast for these hours.'}</span></div></div>`;
    }).join('') || '<div class="note">No stressed hours since tracking started.</div>';
    const since = tr.live_since ? dd(tr.live_since) : '–', bl = tr.baseline || {};
    $('track_desc').textContent = `Live since ${since} · ${tr.forecasts_archived} forecasts archived · scored up to ${tr.scored_until ? dd(tr.scored_until) + ' ' + hh(tr.scored_until) : '–'}. Each hour is scored against the most recent forecast issued before it.`;
    $('track_note').innerHTML = `Figures are <b>live / backtest</b> (backtest: ${tr.backtest ? esc(tr.backtest.period) : '–'}, ~9,300 hours per lead time). `
      + (bl.mae != null ? `On the same next-day hours, "same hour yesterday" averaged an error of <b>${v(bl.mae)}</b> against <b>${v(bl.model_mae_same_hours)}</b> for the model. ` : '')
      + ((tr.by_model || []).length > 1 ? `Next-day error by model version (trained until): ${tr.by_model.map(m => `${esc(m.trained_until)}: ${v(m.mae)} over ${n0(m.hours)} h`).join(' · ')}. `: '')
      + `Live samples are small for now, so read them as a check that the backtest holds, not as a new estimate. "Stress caught" means the forecast score was ≥ 70 or the stress probability ≥ 50%.`;
    const pts = k => tr.series.map(r => ({ x: r.t, y: r[k] }));
    const ds = [
      { label: 'Actual', data: pts('actual'), borderColor: '#f1f5f9', borderWidth: 2 },
      { label: 'Forecast 1 day ahead', data: pts('d1'), borderColor: '#38bdf8', borderWidth: 2, borderDash: [5, 3] },
      { label: 'Forecast 3 days ahead', data: pts('d3'), borderColor: '#a855f7', borderWidth: 1.5, borderDash: [2, 3] },
      { label: 'Stressed (70)', data: tr.series.map(r => ({ x: r.t, y: 70 })), borderColor: 'rgba(239,68,68,.6)', borderWidth: 1, borderDash: [2, 2] },
    ].map(d => Object.assign({ pointRadius: 0, fill: false, tension: 0.25, spanGaps: false }, d));
    if (trackChart) trackChart.destroy();
    trackChart = new Chart($('chart_track').getContext('2d'), { type: 'line', data: { datasets: ds }, options: {
      responsive: true, maintainAspectRatio: false, animation: false, interaction: { mode: 'index', intersect: false },
      plugins: { legend: { display: false }, tooltip: { callbacks: { label: c => `${c.dataset.label}: ${fmt(c.parsed.y, 0)}` } } },
      scales: { x: { type: 'time', time: { displayFormats: { day: 'EEE dd', hour: 'HH:mm' } }, grid: { color: 'rgba(255,255,255,0.05)' }, ticks: { color: '#64748b' } },
        y: { min: 0, max: 100, title: { display: true, text: 'Stress score', color: '#64748b' }, grid: { color: 'rgba(255,255,255,0.05)' }, ticks: { color: '#64748b' } } } } });
  }

  // ---------- research evidence (embedded, same tab) ----------
  let evidenceLoaded = false;
  function loadEvidence() {
    const fr = $('evidence_frame');
    if (evidenceLoaded) return;
    evidenceLoaded = true;
    fr.addEventListener('load', () => {
      try {
        const doc = fr.contentDocument;
        doc.querySelectorAll('a[href="index.html"], a[href="./index.html"], a[href="/"]').forEach(a => {
          const sub = a.closest('.sub'); a.remove(); if (sub) sub.innerHTML = sub.innerHTML.replace(/\s*$/, '');
        });
        doc.querySelectorAll('a[href^="http"]').forEach(a => { a.target = '_blank'; a.rel = 'noopener'; });
        doc.documentElement.style.overflow = 'hidden';
        const fit = () => { fr.style.height = Math.max(doc.documentElement.scrollHeight, doc.body.scrollHeight) + 'px'; };
        fit(); new ResizeObserver(fit).observe(doc.body); setTimeout(fit, 1500);
      } catch (e) { /* cross-origin: keep fixed height with internal scroll */ fr.style.height = '85vh'; }
    });
    fr.src = 'evidence.html?embed=1';
  }

  // ---------- wiring ----------
  function refreshQueueViews() { renderQueue(); renderGantt(); buildNomination(); syncHeatmap(); renderAlerts(); }
  function refreshAll() {
    if (LATEST) renderLiveHero(LATEST, FORECAST);
    renderStatus(); refreshQueueViews(); renderChecklist(); renderStory(); if (typeof CompUI !== 'undefined') CompUI.refresh();
    if (Ops._svcCalc) Ops._svcCalc(); if (Ops._apiSync) Ops._apiSync();
  }
  function init() {
    const sel = $('facility_select');
    const savedFac = store.get('facility', null); if (savedFac && [...sel.options].some(o => o.value === savedFac)) sel.value = savedFac;
    buildHorizon();
    loadFacility(sel.selectedOptions[0], true);
    sel.addEventListener('change', () => { store.set('facility', sel.value); loadFacility(sel.selectedOptions[0], true); loadJobs(); refreshAll(); toast(`Switched to ${FAC.name}`); });
    ['q_fac', 'q_firm', 'q_contract', 'q_ramp'].forEach(id => $(id).addEventListener('change', onFacilityInputs));
    $('j_deadline').innerHTML = H.map((h, i) => `<option value="${h.t}"${i === Math.min(H.length - 1, 72) ? ' selected' : ''}>${dd(h.t)} ${hh(h.t)}</option>`).join('');
    $('j_add').onclick = () => {
      const mw = +$('j_mw').value, mwh = +$('j_mwh').value;
      if (!(mw > 0) || !(mwh > 0)) { toast('Power and energy must be positive.'); return; }
      const cls = $('j_class').value, name = ($('j_name').value.trim() || `${CLS[cls].label.toLowerCase().replace(/\W+/g, '-')}-${JOBS.length + 1}`).slice(0, 40);
      JOBS.push({ id: 'j' + Date.now().toString(36), name, cls, mw, mwh, deadline: $('j_deadline').value, blocks: [] });
      schedule(); refreshQueueViews(); $('j_name').value = ''; toast(`Added ${name} and rescheduled the queue.`);
    };
    $('q_auto').onclick = () => { schedule(); refreshQueueViews(); toast('Queue rescheduled on the latest forecast.'); };
    $('q_reset').onclick = () => { JOBS = sampleQueue(); schedule(); refreshQueueViews(); };
    $('q_csv').onclick = () => download(`gridflex_schedule_${FAC.id}.csv`, [['delivery_start_madrid', 'job', 'class', 'mw', 'grid_advisory', 'tariff_period', 'forecast_score']]
      .concat(JOBS.flatMap(j => j.blocks.flatMap(b => [...Array(b.len)].map((_, x) => { const h = H[b.s + x]; return [new Date(h.t).toLocaleString('sv-SE', tz), j.name, j.cls, j.mw, h.act, h.period, h.score]; })))));
    $('n_imb').addEventListener('input', buildNomination);
    $('n_csv').onclick = () => download(`gridflex_nomination_${FAC.id}.csv`, [['delivery_start_madrid', 'nominated_mwh', 'planned_mwh', 'delta_mwh', 'side', 'gate_closure_madrid', 'tariff_period', 'exposure_if_untraded_eur']]
      .concat(NOM.map(r => [new Date(r.t).toLocaleString('sv-SE', tz), r.nominated.toFixed(1), r.planned.toFixed(1), r.d.toFixed(1), r.d > 0.05 ? 'BUY' : r.d < -0.05 ? 'SELL' : 'HOLD', r.gate.toLocaleString('sv-SE', tz), r.period, r.exposure.toFixed(0)])));
    $('drawer_close').onclick = () => openDrawer(false); $('drawer_backdrop').onclick = () => openDrawer(false);
    document.addEventListener('keydown', e => { if (e.key === 'Escape' && $('tab-alerts').classList.contains('open')) openDrawer(false); });
    fetch('data/scheduler_week.json', { cache: 'no-store' }).then(r => r.ok ? r.json() : null).then(w => { WEEK_STUDY = w; renderStory(); }).catch(() => {});
    $('heatmap_container').addEventListener('click', e => { const t = e.target.dataset && e.target.dataset.t; if (t) hourDetail(t); });
    setupAlerts(); setupServices(); setupApi(); if (typeof CompUI !== 'undefined') CompUI.init();
    if (SCEN2030) setup2030(SCEN2030);
    loadJobs();
    refreshAll();
    fetch('data/forecast_track.json', { cache: 'no-store' }).then(r => r.ok ? r.json() : null).then(renderTrack).catch(() => renderTrack(null));
    setInterval(() => { renderStatus(); renderAlerts(); buildNomination(); }, 60000);
  }
  return { init, render2030Week, hourDetail, toast, loadEvidence, openDrawer };
})();
