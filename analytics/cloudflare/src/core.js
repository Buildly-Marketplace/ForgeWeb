// Pure helpers shared by the Worker and its tests. Mirrors forgeweb_analytics/core.py
// and forgeweb_analytics/stats.py; keep them in step (the parity test checks this).

export const MAX_BODY_BYTES = 4096;
const MAX_PATH_LEN = 300;
const MAX_UTM_LEN = 100;

export const BOT_RE = new RegExp(
  'bot|crawl|spider|slurp|scrap|fetch|preview|monitor|uptime|lighthouse|pagespeed|' +
    'headless|phantom|puppeteer|playwright|selenium|curl|wget|httpie|python-|requests|' +
    'aiohttp|go-http|java/|okhttp|axios|node-fetch|undici|libwww|facebookexternalhit|' +
    'embedly|whatsapp|telegram|discord|skype|bitly|feed|rss|archive|validator',
  'i'
);
export const SITE_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
const HOST_RE = /^[a-z0-9.-]{1,253}$/;

export const COLUMNS = ['site', 'day', 'ts', 'path', 'referrer', 'utm_source', 'utm_medium', 'utm_campaign', 'device', 'visitor'];

export const DIMENSIONS = {
  path: 'path',
  referrer: 'referrer',
  source: 'utm_source',
  medium: 'utm_medium',
  campaign: 'utm_campaign',
  device: 'device',
};

export class Rejected extends Error {
  constructor(reason, status = 400) {
    super(reason);
    this.reason = reason;
    this.status = status;
  }
}

export function isBot(ua) {
  if (!ua || ua.length < 10) return true;
  return BOT_RE.test(ua);
}

export async function visitorHash(salt, site, ip, ua) {
  const data = new TextEncoder().encode(`${salt}|${site}|${ip || ''}|${ua || ''}`);
  const digest = await crypto.subtle.digest('SHA-256', data);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('').slice(0, 16);
}

export function deviceBucket(width) {
  const w = Math.trunc(Number(width));
  if (!Number.isFinite(w) || w <= 0) return '';
  if (w < 768) return 'mobile';
  if (w < 1024) return 'tablet';
  return 'desktop';
}

export function normalizePath(path) {
  if (typeof path !== 'string' || !path) return '/';
  let p = path.split('#')[0].split('?')[0].trim();
  if (!p.startsWith('/')) {
    try {
      p = new URL(p).pathname || '/';
    } catch (e) {
      /* not a URL: keep as is */
    }
    if (!p.startsWith('/')) p = '/' + p;
  }
  if (p.endsWith('/index.html')) p = p.slice(0, -'index.html'.length);
  p = p.replace(/\/{2,}/g, '/');
  return p.slice(0, MAX_PATH_LEN);
}

export function bareHost(host) {
  let h = (host || '').trim().toLowerCase().replace(/\.+$/, '');
  if (h.startsWith('www.')) h = h.slice(4);
  return h;
}

export function normalizeReferrer(ref, ownHost = '') {
  if (typeof ref !== 'string' || !ref) return '';
  let r = ref.trim().toLowerCase();
  if (r.includes('://')) {
    try {
      r = new URL(r).hostname || '';
    } catch (e) {
      r = '';
    }
  }
  r = bareHost(r.split('/')[0].split(':')[0]);
  if (!r || !HOST_RE.test(r) || !r.includes('.')) return '';
  if (ownHost && r === bareHost(ownHost)) return '';
  return r;
}

export function cleanUtm(v) {
  if (typeof v !== 'string') return '';
  // eslint-disable-next-line no-control-regex
  return v.trim().toLowerCase().slice(0, MAX_UTM_LEN).replace(/[\x00-\x1f]/g, '');
}

export function originAllowed(origin, allowed) {
  if (!allowed || !allowed.length) return false;
  if (allowed.includes('*')) return true;
  if (!origin) return false;
  const o = origin.replace(/\/+$/, '').toLowerCase();
  return allowed.some((a) => o === a.replace(/\/+$/, '').toLowerCase());
}

export function parseSites(raw) {
  let sites = raw;
  if (typeof sites === 'string') {
    try {
      sites = JSON.parse(sites || '{}');
    } catch (e) {
      sites = {};
    }
  }
  if (Array.isArray(sites)) {
    sites = Object.fromEntries(sites.filter((s) => s && s.id).map((s) => [s.id, { origins: s.origins || [] }]));
  }
  const out = {};
  for (const [id, spec] of Object.entries(sites || {})) {
    const origins = Array.isArray(spec) ? spec : (spec && spec.origins) || [];
    out[id] = { origins: origins.filter((o) => typeof o === 'string').map((o) => o.replace(/\/+$/, '')) };
  }
  return out;
}

export function utcDay(now) {
  return now.toISOString().slice(0, 10);
}

/** Validate a beacon payload and build the event row. Throws Rejected. */
export async function buildEvent(payload, { sites, origin, userAgent, ip, saltForDay, now }) {
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) throw new Rejected('bad payload');
  const site = payload.s || payload.site;
  if (typeof site !== 'string' || !SITE_ID_RE.test(site)) throw new Rejected('bad site');
  if (!Object.prototype.hasOwnProperty.call(sites, site)) throw new Rejected('unknown site', 403);
  if (!originAllowed(origin, sites[site].origins)) throw new Rejected('origin not allowed', 403);
  if (isBot(userAgent)) throw new Rejected('bot', 202);

  now = now || new Date();
  const day = utcDay(now);
  let ownHost = '';
  if (origin && origin !== 'null') {
    try {
      ownHost = new URL(origin).hostname;
    } catch (e) {
      /* ignore */
    }
  }
  let utm = payload.u || payload.utm || {};
  if (typeof utm !== 'object' || Array.isArray(utm)) utm = {};
  const salt = await saltForDay(day);
  return {
    site,
    day,
    ts: Math.floor(now.getTime() / 1000),
    path: normalizePath(payload.p || payload.path),
    referrer: normalizeReferrer(payload.r || payload.referrer, ownHost),
    utm_source: cleanUtm(utm.source),
    utm_medium: cleanUtm(utm.medium),
    utm_campaign: cleanUtm(utm.campaign),
    device: deviceBucket(payload.w || payload.width),
    visitor: await visitorHash(salt, site, ip, userAgent),
  };
}

// ---- reporting --------------------------------------------------------------

export function addDays(iso, n) {
  const d = new Date(iso + 'T00:00:00Z');
  if (Number.isNaN(d.getTime()) || !/^\d{4}-\d{2}-\d{2}$/.test(iso)) throw new RangeError(`bad date: ${iso}`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

export function dayRange(end, days) {
  return [addDays(end, -(days - 1)), addDays(end, 0)];
}

function change(cur, prev) {
  if (!prev) return null;
  return Math.round(((cur - prev) / prev) * 10000) / 10000;
}

export function clampDays(days, dflt = 28) {
  const n = parseInt(days, 10);
  if (Number.isNaN(n)) return dflt;
  return Math.max(1, Math.min(366, n));
}

export async function periodTotals(store, site, end, days) {
  const [start, e] = dayRange(end, days);
  const [prevStart, prevEnd] = dayRange(addDays(start, -1), days);
  const [cur, prev] = await Promise.all([store.totals(site, start, e), store.totals(site, prevStart, prevEnd)]);
  return {
    from: start,
    to: e,
    visitors: cur.visitors,
    views: cur.views,
    previous: { from: prevStart, to: prevEnd, visitors: prev.visitors, views: prev.views },
    change: { visitors: change(cur.visitors, prev.visitors), views: change(cur.views, prev.views) },
  };
}

const TOP_LISTS = [
  ['top_pages', 'path', 'path'],
  ['top_referrers', 'referrer', 'referrer'],
  ['top_sources', 'source', 'source'],
  ['top_campaigns', 'campaign', 'campaign'],
  ['devices', 'device', 'device'],
];

function isoNow(now) {
  return now.toISOString().slice(0, 19) + 'Z';
}

export async function buildReport(store, site, { end, days = 28, limit = 10, now = new Date() } = {}) {
  end = end || utcDay(now);
  days = clampDays(days);
  limit = Math.max(1, Math.min(100, parseInt(limit, 10) || 10));
  const [start, e] = dayRange(end, days);
  const byDay = await store.daily(site, start, e);
  const daily = [];
  for (let d = start; d <= e; d = addDays(d, 1)) {
    const row = byDay[d] || { views: 0, visitors: 0 };
    daily.push({ date: d, visitors: row.visitors, views: row.views });
  }
  const report = {
    site,
    generated_at: isoNow(now),
    timezone: 'UTC',
    range: { from: start, to: e, days },
    totals: {
      '7d': await periodTotals(store, site, e, 7),
      '28d': await periodTotals(store, site, e, 28),
    },
    daily,
  };
  for (const [key, dim, label] of TOP_LISTS) {
    const rows = await store.top(site, start, e, dim, limit);
    report[key] = rows.map((r) => ({ [label]: r.value, views: r.views, visitors: r.visitors }));
  }
  return report;
}

export async function buildSummary(store, sites, { end, now = new Date() } = {}) {
  end = end || utcDay(now);
  const out = [];
  for (const site of sites) {
    out.push({ site, '7d': await periodTotals(store, site, end, 7), '28d': await periodTotals(store, site, end, 28) });
  }
  return { generated_at: isoNow(now), timezone: 'UTC', to: end, sites: out };
}
