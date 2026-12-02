// Saved-weather service for the forecasting app.
//
// Answers /archive, /previous and /forecast with the same query parameters and JSON shape as Open-Meteo, and keeps a saved copy
// per area in R2, so the second visitor from an area does not wait for the downloads.
//
// - The area is the visitor's map position rounded to 0.1 degree (about 11 km). Only the rounded position is sent on or stored.
// - Past weather is saved by calendar month. A month is kept for good once it is old enough not to be revised; recent months are
//   re-fetched after a few hours.
// - Missing months are fetched from Open-Meteo in one request per run of months, then split for saving.
// - The live forecast (/forecast) is kept in the edge cache for one hour.

const VARS = ['temperature_2m', 'apparent_temperature', 'precipitation', 'snowfall', 'wind_speed_10m', 'snow_depth'];
const VAR_RE = new RegExp(`^(${VARS.join('|')})(_previous_day[1-7])?$`);
const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const MAX_SPAN_DAYS = 400;
const SETTLE_DAYS = { archive: 10, previous: 3 };   // a month whose last day is older than this is final
const RECENT_TTL_MS = 6 * 3600 * 1000;               // re-fetch a still-changing month after 6 hours
const DAY = 86400000;

export default {
  async fetch(request, env, ctx) {
    const cors = corsHeaders(request, env);
    if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers: cors });
    if (request.method !== 'GET') return json({ error: 'GET only' }, 405, cors);
    const url = new URL(request.url);
    const kind = url.pathname.replace(/^\/+|\/+$/g, '');
    try {
      const q = parseQuery(url.searchParams, kind);
      if (kind === 'forecast') return await forecast(q, env, ctx, cors);
      if (kind === 'archive' || kind === 'previous') return json(await history(kind, q, env), 200, cors);
      return json({ error: 'unknown path; use /archive, /previous or /forecast' }, 404, cors);
    } catch (e) {
      const status = e.status || 502;
      return json({ error: e.message || String(e) }, status, cors);
    }
  },
};

export class HttpError extends Error { constructor(status, msg) { super(msg); this.status = status; } }

export function parseQuery(sp, kind) {
  const lat = Number(sp.get('latitude')), lon = Number(sp.get('longitude'));
  if (!Number.isFinite(lat) || !Number.isFinite(lon) || Math.abs(lat) > 90 || Math.abs(lon) > 180) throw new HttpError(400, 'bad latitude/longitude');
  const tz = sp.get('timezone') || 'GMT';
  if (!/^[A-Za-z_]+(\/[A-Za-z_+\-0-9]+){0,2}$/.test(tz) && tz !== 'auto') throw new HttpError(400, 'bad timezone');
  const hourly = (sp.get('hourly') || '').split(',').filter(Boolean);
  if (!hourly.length || hourly.length > 60 || !hourly.every((v) => VAR_RE.test(v))) throw new HttpError(400, 'bad hourly variables');
  if (kind !== 'previous' && hourly.some((v) => v.includes('_previous_day'))) throw new HttpError(400, 'previous_day variables only on /previous');
  const q = { lat: snap(lat), lon: snap(lon), tz, hourly: [...new Set(hourly)].sort() };
  if (kind === 'forecast') {
    q.past_days = clampInt(sp.get('past_days'), 0, 7, 0);
    q.forecast_days = clampInt(sp.get('forecast_days'), 1, 16, 16);
    return q;
  }
  const s = sp.get('start_date'), e = sp.get('end_date');
  if (!DATE_RE.test(s || '') || !DATE_RE.test(e || '')) throw new HttpError(400, 'start_date and end_date must be YYYY-MM-DD');
  if (e < s) throw new HttpError(400, 'end_date before start_date');
  if ((Date.parse(e) - Date.parse(s)) / DAY > MAX_SPAN_DAYS) throw new HttpError(400, `at most ${MAX_SPAN_DAYS} days per request`);
  q.start = s; q.end = e;
  return q;
}

const snap = (v) => Math.round(v * 10) / 10;
function clampInt(v, lo, hi, d) { const n = parseInt(v, 10); return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : d; }

function upstreamBase(kind, env) {
  const pre = env.OPEN_METEO_API_KEY ? 'customer-' : '';
  return { archive: `https://${pre}archive-api.open-meteo.com/v1/archive`, previous: `https://${pre}previous-runs-api.open-meteo.com/v1/forecast`,
    forecast: `https://${pre}api.open-meteo.com/v1/forecast` }[kind];
}

async function upstream(kind, params, env) {
  const u = new URL(upstreamBase(kind, env));
  for (const [k, v] of Object.entries(params)) u.searchParams.set(k, String(v));
  if (env.OPEN_METEO_API_KEY) u.searchParams.set('apikey', env.OPEN_METEO_API_KEY);
  for (let i = 0; i < 3; i++) {
    const r = await fetch(u.toString(), { headers: { 'user-agent': 'restaurant-forecast-weather-cache' } });
    if (r.ok) return r.json();
    if (r.status !== 429 && r.status < 500) throw new HttpError(r.status, `weather service said ${r.status}`);
    if (i < 2) await new Promise((res) => setTimeout(res, 1500 * (i + 1)));
  }
  throw new HttpError(503, 'weather service busy, try again shortly');
}

// ---------- past weather, saved by month
export function months(start, end) {
  const out = []; let y = +start.slice(0, 4), m = +start.slice(5, 7);
  const ey = +end.slice(0, 4), em = +end.slice(5, 7);
  while (y < ey || (y === ey && m <= em)) { out.push(`${y}-${String(m).padStart(2, '0')}`); m++; if (m > 12) { m = 1; y++; } }
  return out;
}
const monthStart = (ym) => `${ym}-01`;
function monthEnd(ym) { const [y, m] = ym.split('-').map(Number); return new Date(Date.UTC(y, m, 0)).toISOString().slice(0, 10); }
async function varsHash(vars) {
  const d = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(vars.join(',')));
  return [...new Uint8Array(d)].slice(0, 6).map((b) => b.toString(16).padStart(2, '0')).join('');
}
const keyFor = (kind, q, h, ym) => `v1/${kind}/${q.lat.toFixed(1)}_${q.lon.toFixed(1)}/${q.tz.replace(/\//g, '~')}/${h}/${ym}.json`;

export async function history(kind, q, env, now = Date.now()) {
  const today = new Date(now).toISOString().slice(0, 10);
  const yms = months(q.start, q.end <= today ? q.end : today);
  const h = await varsHash(q.hourly);
  const have = {}, missing = [];
  for (const ym of yms) {
    const obj = await env.WEATHER.get(keyFor(kind, q, h, ym));
    if (obj) {
      const meta = obj.customMetadata || {};
      if (meta.final === '1' || now - Number(meta.fetched || 0) < RECENT_TTL_MS) { have[ym] = await obj.json(); continue; }
    }
    missing.push(ym);
  }
  // one upstream request per run of consecutive missing months
  const runs = [];
  for (const ym of missing) {
    const last = runs[runs.length - 1];
    if (last && months(last[last.length - 1], ym).length === 2) last.push(ym); else runs.push([ym]);
  }
  for (const run of runs) {
    const s = monthStart(run[0]);
    const e = minDate(monthEnd(run[run.length - 1]), today);
    const j = await upstream(kind, { latitude: q.lat, longitude: q.lon, timezone: q.tz, hourly: q.hourly.join(','), start_date: s, end_date: e }, env);
    for (const ym of run) {
      const part = slice(j, monthStart(ym), monthEnd(ym));
      const settled = (now - Date.parse(monthEnd(ym))) / DAY > SETTLE_DAYS[kind];
      await env.WEATHER.put(keyFor(kind, q, h, ym), JSON.stringify(part), { customMetadata: { final: settled ? '1' : '0', fetched: String(now) } });
      have[ym] = part;
    }
  }
  return merge(yms.map((ym) => have[ym]), q.start, q.end);
}
const minDate = (a, b) => (a < b ? a : b);

// keep only the hours whose date falls in [s, e]
export function slice(j, s, e) {
  const t = (j.hourly && j.hourly.time) || [];
  const keep = t.map((x) => { const d = x.slice(0, 10); return d >= s && d <= e; });
  const hourly = {};
  for (const [k, arr] of Object.entries(j.hourly || {})) hourly[k] = arr.filter((_, i) => keep[i]);
  return { latitude: j.latitude, longitude: j.longitude, timezone: j.timezone, utc_offset_seconds: j.utc_offset_seconds,
    hourly_units: j.hourly_units, hourly };
}

export function merge(parts, s, e) {
  const ok = parts.filter(Boolean);
  if (!ok.length) return { hourly: { time: [] } };
  const out = { ...ok[0], hourly: {} };
  for (const k of Object.keys(ok[0].hourly)) out.hourly[k] = ok.flatMap((p) => p.hourly[k] || []);
  return slice(out, s, e);
}

// ---------- live forecast, edge cache for an hour
async function forecast(q, env, ctx, cors) {
  const params = { latitude: q.lat, longitude: q.lon, timezone: q.tz, hourly: q.hourly.join(','), past_days: q.past_days, forecast_days: q.forecast_days };
  const cacheKey = new Request('https://weather-cache.internal/forecast?' + new URLSearchParams(params).toString());
  const cache = typeof caches !== 'undefined' ? caches.default : null;
  if (cache) {
    const hit = await cache.match(cacheKey);
    if (hit) return new Response(hit.body, { headers: { ...Object.fromEntries(hit.headers), ...cors } });
  }
  const body = JSON.stringify(await upstream('forecast', params, env));
  const res = new Response(body, { headers: { 'content-type': 'application/json', 'cache-control': 'public, max-age=3600' } });
  if (cache) ctx.waitUntil(cache.put(cacheKey, res.clone()));
  return new Response(body, { headers: { 'content-type': 'application/json', ...cors } });
}

function corsHeaders(request, env) {
  const allowed = (env.ALLOWED_ORIGINS || '').split(',').map((s) => s.trim()).filter(Boolean);
  const origin = request.headers.get('origin') || '';
  const ok = !allowed.length || allowed.includes(origin);
  return ok && origin ? { 'access-control-allow-origin': origin, vary: 'origin', 'access-control-allow-methods': 'GET, OPTIONS' } : {};
}
const json = (o, status, headers) => new Response(JSON.stringify(o), { status, headers: { 'content-type': 'application/json', ...headers } });
