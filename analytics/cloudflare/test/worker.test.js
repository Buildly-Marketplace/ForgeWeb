import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import vm from 'node:vm';

import worker from '../src/worker.js';
import { D1Store } from '../src/d1store.js';
import * as core from '../src/core.js';
import { makeD1 } from './fake-d1.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..', '..');
const SCHEMA = path.join(root, 'schema.sql');
const FIXTURES = path.join(root, 'tests', 'fixtures');
const UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15';
const TOKEN = 'worker-test-token';

function makeEnv() {
  return {
    DB: makeD1(SCHEMA),
    SITES: JSON.stringify({ demo: { origins: ['https://example.com'] } }),
    STATS_TOKEN: TOKEN,
    STATS_CORS_ORIGINS: 'http://localhost:8000',
    RETENTION_DAYS: '0',
  };
}

function makeCtx() {
  const pending = [];
  return { pending, waitUntil: (p) => pending.push(p), flush: () => Promise.all(pending) };
}

function beacon(body, { origin = 'https://example.com', ua = UA } = {}) {
  return new Request('https://fwa.example.workers.dev/collect', {
    method: 'POST',
    body: typeof body === 'string' ? body : JSON.stringify(body),
    headers: { Origin: origin, 'User-Agent': ua, 'Content-Type': 'text/plain', 'CF-Connecting-IP': '203.0.113.7' },
  });
}

function api(pathq, token = TOKEN, origin) {
  const headers = token ? { Authorization: `Bearer ${token}` } : {};
  if (origin) headers.Origin = origin;
  return new Request('https://fwa.example.workers.dev' + pathq, { headers });
}

test('collect → stats round trip, with filtering', async () => {
  const env = makeEnv();
  const ctx = makeCtx();
  let r = await worker.fetch(beacon({ s: 'demo', p: '/pricing/?q=1', r: 'https://www.google.com/s', w: 390, u: { source: 'News' } }), env, ctx);
  assert.equal(r.status, 204);
  assert.equal(r.headers.get('Access-Control-Allow-Origin'), 'https://example.com');
  assert.equal(r.headers.get('Set-Cookie'), null);
  assert.equal((await worker.fetch(beacon({ s: 'demo', p: '/' }, { ua: 'Googlebot/2.1' }), env, ctx)).status, 202);
  assert.equal((await worker.fetch(beacon({ s: 'demo', p: '/' }, { origin: 'https://evil.com' }), env, ctx)).status, 403);
  assert.equal((await worker.fetch(beacon({ s: 'nope', p: '/' }), env, ctx)).status, 403);
  assert.equal((await worker.fetch(beacon('{bad'), env, ctx)).status, 400);
  assert.equal((await worker.fetch(beacon('x'.repeat(5000)), env, ctx)).status, 413);
  await ctx.flush();

  const rows = env.DB.raw.prepare('SELECT * FROM events').all();
  assert.equal(rows.length, 1);
  assert.equal(rows[0].path, '/pricing/');
  assert.equal(rows[0].referrer, 'google.com');
  assert.equal(rows[0].utm_source, 'news');
  assert.equal(rows[0].device, 'mobile');
  assert.ok(!JSON.stringify(rows).includes('203.0.113.7'));
  assert.ok(!JSON.stringify(rows).includes('Safari'));

  r = await worker.fetch(api('/api/stats?site=demo&days=7'), env, ctx);
  assert.equal(r.status, 200);
  const rep = await r.json();
  assert.equal(rep.totals['7d'].views, 1);
  assert.deepEqual(rep.top_pages, [{ path: '/pricing/', views: 1, visitors: 1 }]);
  assert.equal(rep.daily.length, 7);
});

test('stats API auth, CORS and errors', async () => {
  const env = makeEnv();
  const ctx = makeCtx();
  assert.equal((await worker.fetch(api('/api/sites', null), env, ctx)).status, 401);
  assert.equal((await worker.fetch(api('/api/sites', 'wrong'), env, ctx)).status, 401);
  const ok = await worker.fetch(api('/api/sites', TOKEN, 'http://localhost:8000'), env, ctx);
  assert.deepEqual(await ok.json(), { sites: ['demo'] });
  assert.equal(ok.headers.get('Access-Control-Allow-Origin'), 'http://localhost:8000');
  const other = await worker.fetch(api('/api/sites', TOKEN, 'https://evil.com'), env, ctx);
  assert.equal(other.headers.get('Access-Control-Allow-Origin'), null);
  assert.equal((await worker.fetch(api('/api/stats?site=unknown'), env, ctx)).status, 404);
  assert.equal((await worker.fetch(api('/api/stats?site=demo&end=bad'), env, ctx)).status, 400);
  const sum = await (await worker.fetch(api('/api/summary?end=2026-12-07'), env, ctx)).json();
  assert.equal(sum.sites[0].site, 'demo');
  const pre = await worker.fetch(new Request('https://x/collect', { method: 'OPTIONS', headers: { Origin: 'https://example.com' } }), env, ctx);
  assert.equal(pre.status, 204);
  assert.equal(pre.headers.get('Access-Control-Allow-Methods'), 'POST, OPTIONS');
  delete env.STATS_TOKEN;
  assert.equal((await worker.fetch(api('/api/sites'), env, ctx)).status, 503);
});

test('daily salt rotates and old salts are deleted', async () => {
  const env = makeEnv();
  const store = new D1Store(env.DB);
  const a = await store.saltForDay('2026-12-06');
  assert.equal(await store.saltForDay('2026-12-06'), a);
  const b = await store.saltForDay('2026-12-07');
  assert.notEqual(a, b);
  assert.deepEqual(env.DB.raw.prepare('SELECT day FROM salts').all().map((r) => r.day), ['2026-12-07']);
});

test('report matches the golden fixture shared with the Python backends', async () => {
  const env = makeEnv();
  const store = new D1Store(env.DB);
  const events = JSON.parse(readFileSync(path.join(FIXTURES, 'events.json'), 'utf8'));
  for (const e of events) await store.record(e);
  const expected = JSON.parse(readFileSync(path.join(FIXTURES, 'expected_report.json'), 'utf8'));
  const got = await core.buildReport(store, 'demo', { end: '2026-12-07', days: 28 });
  got.generated_at = null;
  assert.deepEqual(got, expected);
});

test('scheduled purge honours RETENTION_DAYS', async () => {
  const env = makeEnv();
  const store = new D1Store(env.DB);
  await store.record({ site: 'demo', day: '2020-01-01', ts: 0, path: '/', referrer: '', utm_source: '', utm_medium: '', utm_campaign: '', device: '', visitor: 'x' });
  await store.purge('2026-12-07', 0);
  assert.equal(env.DB.raw.prepare('SELECT COUNT(*) AS n FROM events').get().n, 1);
  await store.purge('2026-12-07', 400);
  assert.equal(env.DB.raw.prepare('SELECT COUNT(*) AS n FROM events').get().n, 0);
});

test('normalizers match the Python implementation', () => {
  assert.equal(core.normalizePath('/docs/index.html?x'), '/docs/');
  assert.equal(core.normalizePath('https://example.com/x/y'), '/x/y');
  assert.equal(core.normalizePath('//a///b'), '/a/b');
  assert.equal(core.normalizeReferrer('https://www.Google.com/search?q=secret'), 'google.com');
  assert.equal(core.normalizeReferrer('example.com', 'www.example.com'), '');
  assert.equal(core.normalizeReferrer('localhost'), '');
  assert.equal(core.deviceBucket(800), 'tablet');
  assert.ok(core.isBot('curl/8.4.0'));
  assert.ok(!core.isBot(UA));
});

// ---- beacon -------------------------------------------------------------------

function runBeacon(file, { href = 'https://example.com/pricing/?utm_source=News&utm_campaign=dec&email=a@b.c', referrer = 'https://www.google.com/search?q=private', attrs, webdriver = false, global } = {}) {
  const sent = [];
  const url = new URL(href);
  const script = {
    getAttribute: (k) => (attrs || { 'data-site': 'demo', 'data-collector': 'https://c.example/collect' })[k] ?? null,
    hasAttribute: (k) => k in (attrs || {}),
  };
  const ctx = {
    window: {},
    document: { currentScript: script, referrer, visibilityState: 'visible', cookie: '' },
    navigator: { webdriver, sendBeacon: (u, blob) => (sent.push({ u, blob }), true) },
    location: url,
    screen: { width: 1440 },
    URL,
    URLSearchParams,
    Blob,
    fetch: () => Promise.resolve(),
  };
  if (global) ctx.window.FW_ANALYTICS = global;
  ctx.window.document = ctx.document;
  vm.createContext(ctx);
  vm.runInContext(readFileSync(path.join(root, 'beacon', file), 'utf8'), ctx);
  return { sent, ctx };
}

for (const file of ['fw-analytics.js', 'fw-analytics.min.js']) {
  test(`beacon ${file} sends only the allowed fields`, async () => {
    const { sent, ctx } = runBeacon(file);
    assert.equal(sent.length, 1);
    assert.equal(sent[0].u, 'https://c.example/collect');
    assert.equal(sent[0].blob.type, 'text/plain');
    const payload = JSON.parse(await sent[0].blob.text());
    assert.deepEqual(payload, { s: 'demo', p: '/pricing/', r: 'www.google.com', u: { source: 'News', campaign: 'dec' }, w: 1440 });
    assert.equal(ctx.document.cookie, '');
    assert.equal(typeof ctx.window.fwa, 'function');
  });

  test(`beacon ${file} skips bots, localhost and missing config`, () => {
    assert.equal(runBeacon(file, { webdriver: true }).sent.length, 0);
    assert.equal(runBeacon(file, { href: 'http://localhost:8000/' }).sent.length, 0);
    assert.equal(runBeacon(file, { attrs: {} }).sent.length, 0);
    const local = runBeacon(file, { href: 'http://localhost:8000/', attrs: { 'data-site': 'demo', 'data-collector': 'http://localhost:8790/collect', 'data-local': '' } });
    assert.equal(local.sent.length, 1);
    const viaGlobal = runBeacon(file, { attrs: {}, global: { site: 'g', collector: 'https://g/collect' } });
    assert.equal(viaGlobal.sent[0].u, 'https://g/collect');
  });

  test(`beacon ${file} drops same-site referrers`, async () => {
    const { sent } = runBeacon(file, { referrer: 'https://example.com/other' });
    assert.equal(JSON.parse(await sent[0].blob.text()).r, '');
  });
}

test('minified beacon stays around 1 KB', () => {
  const size = readFileSync(path.join(root, 'beacon', 'fw-analytics.min.js')).length;
  assert.ok(size < 1300, `min beacon is ${size} bytes`);
});

test('import fills history without double counting live days', async () => {
  const env = makeEnv();
  const ctx = makeCtx();
  const post = (body, token = TOKEN) =>
    worker.fetch(new Request('https://fwa.example.workers.dev/api/import', {
      method: 'POST', body: JSON.stringify(body),
      headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    }), env, ctx);
  const today = core.utcDay(new Date());
  const yday = core.addDays(today, -1);
  const old = core.addDays(today, -3);

  assert.equal((await post({ site: 'demo', source: 'cloudflare', days: [] }, null)).status, 401);
  assert.equal((await post({ site: 'nope', source: 'cloudflare', days: [] })).status, 404);
  assert.equal((await post({ site: 'demo', source: 'Bad Source', days: [] })).status, 400);
  let r = await post({ site: 'demo', source: 'cloudflare', days: [
    { date: old, views: 40, visitors: 30 }, { date: today, views: 99, visitors: 99 }, { date: 'bad', views: 1 }] });
  assert.deepEqual(await r.json(), { ok: true, site: 'demo', source: 'cloudflare', imported: 2, skipped: 1 });
  await post({ site: 'demo', source: 'ga4', days: [{ date: old, views: 25, visitors: 20 }, { date: yday, views: 7, visitors: 5 }] });

  await worker.fetch(beacon({ s: 'demo', p: '/' }), env, ctx);   // today has a live view
  await ctx.flush();

  const rep = await (await worker.fetch(api('/api/stats?site=demo&days=7'), env, ctx)).json();
  const byDay = Object.fromEntries(rep.daily.map((d) => [d.date, d.views]));
  assert.equal(byDay[old], 40);       // larger source wins, not 40 + 25
  assert.equal(byDay[yday], 7);
  assert.equal(byDay[today], 1);      // live events replace imported numbers for that day
  assert.equal(rep.totals['7d'].views, 48);
  // re-importing a day replaces it
  await post({ site: 'demo', source: 'cloudflare', days: [{ date: old, views: 10, visitors: 9 }] });
  const rep2 = await (await worker.fetch(api('/api/stats?site=demo&days=7'), env, ctx)).json();
  assert.equal(rep2.daily.find((d) => d.date === old).views, 25);
});
