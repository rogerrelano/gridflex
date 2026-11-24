// GET /api/v1?view=dispatch|forecast|nomination&facility_mw=500&firm_mw=200&contracted_mw=480&ppa_share=0.7
// Header X-API-Key when GRIDFLEX_API_KEYS is set; response signed in X-GridFlex-Signature
// when GRIDFLEX_HMAC_KEY is set (verified by scripts/gridflex_agent.py).
const core = require('./_core');

async function load(req, file) {
  const host = req.headers['x-forwarded-host'] || req.headers.host;
  const proto = req.headers['x-forwarded-proto'] || (/^(localhost|127\.0\.0\.1)(:\d+)?$/.test(host) ? 'http' : 'https');
  const r = await fetch(`${proto}://${host}/data/${file}`, { cache: 'no-store' });
  if (!r.ok) throw new Error(`upstream ${file} ${r.status}`);
  return r.json();
}

module.exports = async (req, res) => {
  const send = (code, obj) => {
    const body = JSON.stringify(obj);
    const sig = core.sign(body);
    res.setHeader('Content-Type', 'application/json');
    res.setHeader('Cache-Control', 'no-store');
    res.setHeader('Access-Control-Allow-Origin', '*');
    if (sig) res.setHeader('X-GridFlex-Signature', sig);
    res.statusCode = code; res.end(body);
  };
  const auth = core.authorised(req);
  res.setHeader('X-GridFlex-Mode', auth.mode);
  if (!auth.ok) return send(401, { error: 'invalid or missing X-API-Key' });
  let p;
  const q = Object.fromEntries(new URL(req.url, 'http://x').searchParams);
  try { p = core.params(q); } catch (e) { return send(400, { error: 'invalid numeric parameter' }); }
  const view = q.view || 'dispatch';
  try {
    if (view === 'dispatch') return send(200, core.dispatch(p, await load(req, 'latest.json')));
    if (view === 'forecast') return send(200, core.forecastView(p, await load(req, 'forecast.json')));
    if (view === 'nomination') return send(200, core.nominationView(p, await load(req, 'forecast.json')));
    return send(400, { error: 'view must be dispatch, forecast or nomination' });
  } catch (e) {
    // upstream failure: tell the agent to hold firm load rather than guess
    return send(503, { error: 'data unavailable', fail_safe: { target_mw: p.firm_mw, action: 'HOLD_FIRM_BASELINE' } });
  }
};
