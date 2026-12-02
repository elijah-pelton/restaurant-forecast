import { test } from 'node:test';
import assert from 'node:assert/strict';
import worker, { months, slice, merge, history, parseQuery } from '../src/index.js';

function fakeR2() {
  const m = new Map();
  return {
    m,
    async get(k) { const v = m.get(k); return v ? { customMetadata: v.meta, json: async () => JSON.parse(v.body) } : null; },
    async put(k, body, o) { m.set(k, { body, meta: (o && o.customMetadata) || {} }); },
  };
}
function hours(s, e) {
  const t = []; for (let d = Date.parse(s); d <= Date.parse(e); d += 86400000) for (let h = 0; h < 24; h++) t.push(new Date(d).toISOString().slice(0, 10) + 'T' + String(h).padStart(2, '0') + ':00');
  return t;
}
function fakeUpstream(calls) {
  return async (url) => {
    const u = new URL(url); calls.push(u);
    const time = hours(u.searchParams.get('start_date'), u.searchParams.get('end_date'));
    const hourly = { time };
    for (const v of u.searchParams.get('hourly').split(',')) hourly[v] = time.map((_, i) => i);
    return new Response(JSON.stringify({ latitude: +u.searchParams.get('latitude'), longitude: +u.searchParams.get('longitude'), timezone: 'X', hourly }));
  };
}
const NOW = Date.parse('2026-12-02T12:00:00Z');

test('months spans calendar months', () => {
  assert.deepEqual(months('2025-11-15', '2026-02-01'), ['2025-11', '2025-12', '2026-01', '2026-02']);
});

test('slice and merge keep exactly the asked dates', () => {
  const j = { hourly: { time: hours('2026-01-30', '2026-02-02'), a: hours('2026-01-30', '2026-02-02').map((_, i) => i) } };
  const s = slice(j, '2026-01-31', '2026-02-01');
  assert.equal(s.hourly.time.length, 48);
  assert.equal(s.hourly.time[0], '2026-01-31T00:00');
  const m = merge([slice(j, '2026-01-30', '2026-01-31'), slice(j, '2026-02-01', '2026-02-02')], '2026-01-31', '2026-02-01');
  assert.deepEqual(m.hourly.time, s.hourly.time);
  assert.deepEqual(m.hourly.a, s.hourly.a);
});

test('position is rounded to the area and variables are checked', () => {
  const q = parseQuery(new URLSearchParams('latitude=39.9612&longitude=-82.9988&timezone=America/New_York&hourly=temperature_2m&start_date=2026-01-01&end_date=2026-02-01'), 'archive');
  assert.equal(q.lat, 40); assert.equal(q.lon, -83);
  assert.throws(() => parseQuery(new URLSearchParams('latitude=1&longitude=1&hourly=evil&start_date=2026-01-01&end_date=2026-01-02'), 'archive'), /hourly/);
  assert.throws(() => parseQuery(new URLSearchParams('latitude=1&longitude=1&hourly=temperature_2m&start_date=2024-01-01&end_date=2026-01-02'), 'archive'), /at most/);
  assert.throws(() => parseQuery(new URLSearchParams('latitude=1&longitude=1&hourly=temperature_2m_previous_day1&start_date=2026-01-01&end_date=2026-01-02'), 'archive'), /previous/);
});

test('second request for an area is served from the saved copy', async () => {
  const calls = []; globalThis.fetch = fakeUpstream(calls);
  const env = { WEATHER: fakeR2() };
  const q = { lat: 40, lon: -83, tz: 'America/New_York', hourly: ['temperature_2m'], start: '2025-03-10', end: '2025-06-05' };
  const a = await history('archive', q, env, NOW);
  assert.equal(calls.length, 1, 'one upstream request for the run of 4 months');
  assert.equal(calls[0].searchParams.get('start_date'), '2025-03-01');
  assert.equal(calls[0].searchParams.get('end_date'), '2025-06-30');
  assert.equal(a.hourly.time[0], '2025-03-10T00:00');
  assert.equal(a.hourly.time.at(-1), '2025-06-05T23:00');
  assert.equal(env.WEATHER.m.size, 4);
  const b = await history('archive', { ...q, start: '2025-04-01', end: '2025-04-30' }, env, NOW);
  assert.equal(calls.length, 1, 'no new upstream request');
  assert.equal(b.hourly.time.length, 30 * 24);
});

test('the current month is re-fetched after a few hours, old months are kept', async () => {
  const calls = []; globalThis.fetch = fakeUpstream(calls);
  const env = { WEATHER: fakeR2() };
  const q = { lat: 40, lon: -83, tz: 'GMT', hourly: ['temperature_2m'], start: '2026-10-01', end: '2026-12-01' };
  await history('archive', q, env, NOW);
  assert.equal(calls.at(-1).searchParams.get('end_date'), '2026-12-02', 'never asks past today');
  await history('archive', q, env, NOW + 3600e3);
  assert.equal(calls.length, 1);
  await history('archive', q, env, NOW + 7 * 3600e3);
  assert.equal(calls.length, 2);
  assert.equal(calls[1].searchParams.get('start_date'), '2026-11-01', 'November and December still settling; October is final');
});

test('the worker answers with CORS for allowed sites only', async () => {
  const calls = []; globalThis.fetch = fakeUpstream(calls);
  const env = { WEATHER: fakeR2(), ALLOWED_ORIGINS: 'https://good.example' };
  const url = 'https://w.example/archive?latitude=40&longitude=-83&timezone=GMT&hourly=temperature_2m&start_date=2025-01-01&end_date=2025-01-02';
  const ok = await worker.fetch(new Request(url, { headers: { origin: 'https://good.example' } }), env, {});
  assert.equal(ok.status, 200);
  assert.equal(ok.headers.get('access-control-allow-origin'), 'https://good.example');
  const bad = await worker.fetch(new Request(url, { headers: { origin: 'https://bad.example' } }), env, {});
  assert.equal(bad.headers.get('access-control-allow-origin'), null);
  const post = await worker.fetch(new Request(url, { method: 'POST' }), env, {});
  assert.equal(post.status, 405);
});
