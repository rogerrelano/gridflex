// Shared logic for the GridFlex serverless API (no dependencies, Node 18+).
// Reads the static JSON the hourly GitHub Action publishes and tailors it to one facility.
const crypto = require('crypto');

const num = (v, d, lo = -Infinity, hi = Infinity) => {
  const x = v === undefined || v === '' ? d : Number(v);
  if (!Number.isFinite(x)) throw new RangeError('not a number');
  return Math.min(hi, Math.max(lo, x));
};

function params(q) {
  const facility_mw = num(q.facility_mw, 500, 1, 5000);
  const firm_mw = num(q.firm_mw, Math.round(facility_mw * 0.4), 0, facility_mw);
  return {
    facility_id: String(q.facility_id || 'facility-01').slice(0, 64).replace(/[^\w.-]/g, ''),
    facility_mw, firm_mw,
    contracted_mw: num(q.contracted_mw, facility_mw, firm_mw, 5000),
    ppa_share: num(q.ppa_share, 0.7, 0, 1),
    ppa_strike: num(q.ppa_strike, 38, 0, 500),
    ramp_mw_min: num(q.ramp_mw_min, 20, 0.1, 1000),
    current_mw: q.current_mw === undefined ? null : num(q.current_mw, 0, 0, 5000),
    hours: Math.round(num(q.hours, 48, 1, 168)),
  };
}

// CNMC 6.2TD access tariff + levies, same simplification as src/gridstress/scheduler.py
function tariff(date) {
  const f = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/Madrid', hour: 'numeric', hourCycle: 'h23', weekday: 'short', month: 'numeric' });
  const parts = Object.fromEntries(f.formatToParts(date).map(p => [p.type, p.value]));
  const h = +parts.hour, m = +parts.month, weekend = parts.weekday === 'Sat' || parts.weekday === 'Sun';
  const winter = [1, 2, 11, 12].includes(m), summer = [6, 7, 8].includes(m);
  if (weekend || h < 8) return { period: 'P6', eur_mwh: 6.9 };
  if (winter && [9, 10, 11, 12, 13, 18, 19, 20, 21].includes(h)) return { period: 'P1', eur_mwh: 41.0 };
  if (summer && [10, 11, 12, 13, 18, 19, 20].includes(h)) return { period: 'P1', eur_mwh: 38.5 };
  return { period: winter || summer ? 'P2' : 'P3', eur_mwh: winter || summer ? 28.5 : 17.0 };
}

function action(surplus, shortage, pStress = 0) {
  if (shortage >= 70) return { action: 'PAUSE_FLEXIBLE_LOAD', flex_frac: 0, training: 'DRAIN_FLEXIBLE_QUEUE' };
  if (shortage >= 40 || (pStress >= 0.5 && shortage > surplus)) return { action: 'LIMIT_FLEXIBLE_COMPUTE', flex_frac: 0.35, training: 'THROTTLE' };
  if (surplus >= 50 && shortage < 35) return { action: 'DISPATCH_FULL_WORKLOAD', flex_frac: 1, training: 'BOOST_MAX_COMPUTE' };
  return { action: 'NORMAL_OPERATION', flex_frac: 0.6, training: 'NOMINAL_EXECUTION' };
}

function setpoint(p, a) {
  const headroom = Math.max(0, Math.min(p.facility_mw, p.contracted_mw) - p.firm_mw);
  return Math.round((p.firm_mw + headroom * a.flex_frac) * 10) / 10;
}

function dispatch(p, latest) {
  const a = action(latest.surplus_score || 0, latest.shortage_score || 0);
  const target = setpoint(p, a);
  const t = tariff(new Date(latest.time));
  const spot = latest.price ?? 65;
  const delivered = (1 - p.ppa_share) * spot + p.ppa_share * p.ppa_strike + t.eur_mwh;
  const from = p.current_mw ?? setpoint(p, action(0, 0));
  const age_min = Math.round((Date.now() - new Date(latest.updated_at || latest.time)) / 60000);
  return {
    facility_id: p.facility_id,
    data_time: latest.time,
    data_age_minutes: age_min,
    stale: age_min > 120,
    grid: { score: latest.score, surplus_score: latest.surplus_score, shortage_score: latest.shortage_score,
            level: latest.level, kind: latest.kind, driver: latest.top_driver, sync_gw: latest.sync_gw,
            spot_eur_mwh: spot, tariff_period: t.period },
    instruction: {
      action: a.action,
      // a stale feed never asks for more load: hold firm + nominal
      target_mw: age_min > 120 ? Math.min(target, setpoint(p, action(0, 0))) : target,
      firm_mw: p.firm_mw, contracted_mw: p.contracted_mw,
      ramp: { from_mw: from, max_mw_per_min: p.ramp_mw_min,
              minutes: Math.ceil(Math.abs(target - from) / p.ramp_mw_min), curve: 'trapezoidal' },
      partitions: { inference: 'NOMINAL_100_PCT', pretraining: a.training,
                    allow_new_batch: ['DISPATCH_FULL_WORKLOAD', 'NORMAL_OPERATION'].includes(a.action) },
    },
    economics: { delivered_eur_mwh: +delivered.toFixed(2), tariff_eur_mwh: t.eur_mwh, ppa_share: p.ppa_share },
  };
}

function forecastView(p, fc) {
  const now = Date.now();
  const hours = fc.hourly.filter(h => new Date(h.t) > now - 3600e3).slice(0, p.hours).map(h => {
    const a = action(h.surplus, h.shortage, h.p_stressed);
    return { t: h.t, score: h.score, surplus: h.surplus, shortage: h.shortage, p_stressed: h.p_stressed,
             action: a.action, target_mw: setpoint(p, a), tariff_period: tariff(new Date(h.t)).period };
  });
  return { facility_id: p.facility_id, issued_at: fc.issued_at, hours };
}

function nominationView(p, fc, imbalance = 5) {
  const f = forecastView(p, fc).hours;
  const flex = Math.max(0, Math.min(p.facility_mw, p.contracted_mw) - p.firm_mw), util = 0.6;
  const byDay = {};
  f.forEach(h => (byDay[h.t.slice(0, 10)] = byDay[h.t.slice(0, 10)] || []).push(h));
  const rows = [];
  for (const hrs of Object.values(byDay)) {
    let need = flex * util * hrs.length;
    const want = h => h.surplus - h.shortage - tariff(new Date(h.t)).eur_mwh - (h.shortage >= 70 ? 1000 : 0);
    const plan = new Map();
    [...hrs].sort((a, b) => want(b) - want(a)).forEach(h => { const a = Math.max(0, Math.min(flex, need)); plan.set(h.t, a); need -= a; });
    hrs.forEach(h => {
      const nominated = p.firm_mw + flex * util, planned = p.firm_mw + plan.get(h.t), d = planned - nominated;
      rows.push({ delivery_start: h.t, nominated_mwh: +nominated.toFixed(1), planned_mwh: +planned.toFixed(1),
                  delta_mwh: +d.toFixed(1), side: d > 0 ? 'BUY' : d < 0 ? 'SELL' : 'HOLD',
                  gate_closure: new Date(new Date(h.t) - 3600e3).toISOString(),
                  exposure_if_untraded_eur: Math.round(Math.abs(d) * imbalance) });
    });
  }
  return { facility_id: p.facility_id, market: 'MIC intraday continuous, gate closure H-60min', hours: rows };
}

function sign(body) {
  const key = process.env.GRIDFLEX_HMAC_KEY;
  return key ? 'hmac_sha256:' + crypto.createHmac('sha256', key).update(body).digest('hex') : null;
}

function authorised(req) {
  const keys = (process.env.GRIDFLEX_API_KEYS || '').split(',').map(s => s.trim()).filter(Boolean);
  if (!keys.length) return { ok: true, mode: 'demo' };
  const given = req.headers['x-api-key'] || '';
  const ok = keys.some(k => k.length === given.length && crypto.timingSafeEqual(Buffer.from(k), Buffer.from(given)));
  return { ok, mode: 'authenticated' };
}

module.exports = { params, tariff, action, setpoint, dispatch, forecastView, nominationView, sign, authorised };
