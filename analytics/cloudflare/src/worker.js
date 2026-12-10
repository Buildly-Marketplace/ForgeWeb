// ForgeWeb Analytics — Cloudflare Worker + D1 collector and stats API (storage option 1).
//
// Bindings (see wrangler.toml):
//   DB                  D1 database with analytics/schema.sql applied
//   SITES               JSON: {"site-id": {"origins": ["https://example.com"]}}
//   STATS_TOKEN         secret (wrangler secret put STATS_TOKEN): Bearer token for /api/*
//   STATS_CORS_ORIGINS  comma-separated origins allowed to call /api/* from a browser
//   RETENTION_DAYS      delete raw events older than this many days (0 = keep forever)

import {
  MAX_BODY_BYTES,
  Rejected,
  SITE_ID_RE,
  buildEvent,
  buildReport,
  buildSummary,
  originAllowed,
  parseSites,
  utcDay,
} from './core.js';
import { D1Store } from './d1store.js';

let store = null;
function getStore(env) {
  if (!store || store.db !== env.DB) store = new D1Store(env.DB);
  return store;
}

function json(status, body, headers = {}) {
  return new Response(body === null ? null : JSON.stringify(body), {
    status,
    headers: {
      ...(body === null ? {} : { 'Content-Type': 'application/json' }),
      'Cache-Control': 'no-store',
      ...headers,
    },
  });
}

function list(v) {
  return String(v || '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
}

function collectCors(origin, sites) {
  const all = Object.values(sites).flatMap((s) => s.origins);
  if (origin && originAllowed(origin, all)) {
    return {
      'Access-Control-Allow-Origin': origin,
      'Access-Control-Allow-Methods': 'POST, OPTIONS',
      'Access-Control-Allow-Headers': 'Content-Type',
      'Access-Control-Max-Age': '86400',
      Vary: 'Origin',
    };
  }
  return { Vary: 'Origin' };
}

function statsCors(origin, env) {
  if (origin && originAllowed(origin, list(env.STATS_CORS_ORIGINS))) {
    return {
      'Access-Control-Allow-Origin': origin,
      'Access-Control-Allow-Methods': 'GET, OPTIONS',
      'Access-Control-Allow-Headers': 'Authorization',
      Vary: 'Origin',
    };
  }
  return { Vary: 'Origin' };
}

async function safeEqual(a, b) {
  const enc = new TextEncoder();
  const [ha, hb] = await Promise.all([crypto.subtle.digest('SHA-256', enc.encode(a)), crypto.subtle.digest('SHA-256', enc.encode(b))]);
  const x = new Uint8Array(ha);
  const y = new Uint8Array(hb);
  let diff = 0;
  for (let i = 0; i < x.length; i++) diff |= x[i] ^ y[i];
  return diff === 0;
}

async function handleCollect(request, env, ctx, sites) {
  const origin = request.headers.get('Origin');
  const cors = collectCors(origin, sites);
  const len = Number(request.headers.get('Content-Length') || 0);
  if (len > MAX_BODY_BYTES) return json(413, { error: 'too large' }, cors);
  const text = await request.text();
  if (text.length > MAX_BODY_BYTES) return json(413, { error: 'too large' }, cors);
  let payload;
  try {
    payload = JSON.parse(text);
  } catch (e) {
    return json(400, { error: 'bad json' }, cors);
  }
  const s = getStore(env);
  try {
    const event = await buildEvent(payload, {
      sites,
      origin,
      userAgent: request.headers.get('User-Agent') || '',
      ip: request.headers.get('CF-Connecting-IP') || '',
      saltForDay: (day) => s.saltForDay(day),
    });
    ctx.waitUntil(s.record(event));
    return json(204, null, cors);
  } catch (err) {
    if (err instanceof Rejected) return json(err.status, err.status === 202 ? null : { error: err.reason }, cors);
    throw err;
  }
}

const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;
const SOURCE_RE = /^[a-z0-9][a-z0-9_-]{0,31}$/;

// POST /api/import {site, source, days: [{date, views, visitors}]}: daily totals from an
// analytics service the site used before. Same Bearer token as the stats API.
async function handleImport(request, env, sites) {
  if (!env.STATS_TOKEN) return json(503, { error: 'stats API disabled: wrangler secret put STATS_TOKEN' });
  const auth = request.headers.get('Authorization') || '';
  if (!auth.startsWith('Bearer ') || !(await safeEqual(auth.slice(7).trim(), env.STATS_TOKEN))) {
    return json(401, { error: 'unauthorized' });
  }
  let body;
  try {
    body = await request.json();
  } catch {
    return json(400, { error: 'body must be JSON' });
  }
  const { site, source, days } = body || {};
  if (!SITE_ID_RE.test(site || '') || !(site in sites)) return json(404, { error: 'unknown site' });
  if (!SOURCE_RE.test(source || '')) return json(400, { error: 'source must be a short lowercase id, e.g. cloudflare' });
  if (!Array.isArray(days) || days.length > 1000) return json(400, { error: 'days must be a list of at most 1000 entries' });
  const rows = days.filter((d) => d && DAY_RE.test(d.date || ''));
  const n = await getStore(env).importDaily(site, source, rows);
  return json(200, { ok: true, site, source, imported: n, skipped: days.length - n });
}

async function handleApi(url, request, env, sites) {
  const cors = statsCors(request.headers.get('Origin'), env);
  if (!env.STATS_TOKEN) return json(503, { error: 'stats API disabled: wrangler secret put STATS_TOKEN' }, cors);
  const auth = request.headers.get('Authorization') || '';
  if (!auth.startsWith('Bearer ') || !(await safeEqual(auth.slice(7).trim(), env.STATS_TOKEN))) {
    return json(401, { error: 'unauthorized' }, cors);
  }
  const q = url.searchParams;
  const ids = Object.keys(sites).sort();
  const s = getStore(env);
  try {
    if (url.pathname === '/api/sites') return json(200, { sites: ids }, cors);
    if (url.pathname === '/api/summary') return json(200, await buildSummary(s, ids, { end: q.get('end') || undefined }), cors);
    if (url.pathname === '/api/stats') {
      const site = q.get('site') || '';
      if (!SITE_ID_RE.test(site) || !ids.includes(site)) return json(404, { error: 'unknown site' }, cors);
      const report = await buildReport(s, site, {
        end: q.get('end') || undefined,
        days: q.get('days') || 28,
        limit: q.get('limit') || 10,
      });
      return json(200, report, cors);
    }
  } catch (err) {
    if (err instanceof RangeError) return json(400, { error: err.message }, cors);
    throw err;
  }
  return json(404, { error: 'not found' }, cors);
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const sites = parseSites(env.SITES);
    if (request.method === 'OPTIONS') {
      const origin = request.headers.get('Origin');
      return json(204, null, url.pathname === '/collect' ? collectCors(origin, sites) : statsCors(origin, env));
    }
    if (url.pathname === '/collect' && request.method === 'POST') return handleCollect(request, env, ctx, sites);
    if (url.pathname === '/api/import' && request.method === 'POST') return handleImport(request, env, sites);
    if (url.pathname.startsWith('/api/') && request.method === 'GET') return handleApi(url, request, env, sites);
    if (url.pathname === '/health') return json(200, { ok: true });
    return json(404, { error: 'not found' });
  },

  async scheduled(event, env, ctx) {
    ctx.waitUntil(getStore(env).purge(utcDay(new Date()), parseInt(env.RETENTION_DAYS || '0', 10) || 0));
  },
};
