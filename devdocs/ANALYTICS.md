# ForgeWeb Analytics

First-party, privacy-friendly web analytics for static sites built with ForgeWeb.

- **No cookies**, nothing in `localStorage`/`sessionStorage`, no fingerprinting.
- **No personal data kept.** IP and user-agent are used only to compute a visitor hash
  with a random salt that is replaced every UTC day and then deleted. Neither is stored.
- **Bots filtered** (user-agent rules on the server, `navigator.webdriver` in the browser).
- **Allowlisted**: each site id accepts page views only from the origins you list.
- **Small**: the beacon is about 1 KB (≈700 bytes gzipped) and uses `navigator.sendBeacon`.

```
 static site (any host)                      collector (public)                        reporting
 ┌──────────────────────┐   POST /collect   ┌──────────────────────────────┐  GET /api/*  ┌────────────────────┐
 │ fw-analytics.min.js  │ ────────────────▶ │ validate → hash → store      │ ◀─────────── │ ForgeWeb admin     │
 │ path, referrer host, │   text/plain JSON │ option 1 Worker + D1         │ Bearer token │ (Analytics page),  │
 │ utm_*, screen width  │                   │ option 2 Python + JSON files │              │ fleet dashboards   │
 └──────────────────────┘                   │ option 3 Python + Postgres   │              └────────────────────┘
                                            └──────────────────────────────┘
```

ForgeWeb's admin runs only on your machine and sites are static, so the collector must be
a public endpoint. **Option 1 (Cloudflare Worker + D1) is the default** and the one to deploy
for production. Options 2 and 3 are for development and self-hosting.

## Code map

| Path | What |
|---|---|
| `analytics/beacon/fw-analytics.js` | Readable beacon source |
| `analytics/beacon/fw-analytics.min.js` | Shipped beacon (≈1 KB) |
| `analytics/schema.sql` | One portable schema for D1, SQLite and Postgres |
| `analytics/cloudflare/` | Option 1: Worker (`src/`), `wrangler.toml`, Node tests |
| `analytics/forgeweb_analytics/` | Python package: validation (`core.py`), storage backends (`storage/`), report builder (`stats.py`), self-hosted collector (`server.py`), ForgeWeb client (`client.py`), CLI |
| `analytics/tests/` | Python tests and the golden fixtures shared with the Worker tests |
| `admin/analytics_api.py` | ForgeWeb admin glue: settings, beacon injection, stats proxy |
| `admin/templates/analytics.html` | The admin **Analytics** page |

## The beacon

ForgeWeb adds it automatically (see [ForgeWeb integration](#forgeweb-integration)). For
any other page, add one tag before `</head>`:

```html
<script defer src="/assets/js/fw-analytics.min.js"
        data-site="buildly"
        data-collector="https://forgeweb-analytics.<you>.workers.dev/collect"></script>
```

or inline it, which needs no extra file (this is what ForgeWeb injects):

```html
<script data-forgeweb-analytics>
window.FW_ANALYTICS={"site":"buildly","collector":"https://forgeweb-analytics.<you>.workers.dev/collect"};
/* contents of analytics/beacon/fw-analytics.min.js */
</script>
```

`python -m forgeweb_analytics snippet --site buildly --collector https://…/collect` prints the
tag. Options:

| Attribute / `FW_ANALYTICS` key | Meaning |
|---|---|
| `data-site` / `site` | Site id, must be in the collector's allowlist |
| `data-collector` / `collector` | Full URL of the collector's `/collect` |
| `data-local` / `local: true` | Also count visits on `localhost`/`127.*` (skipped by default) |

`window.fwa('/virtual/path')` records an extra page view (for client-side navigation).

What is sent, as a `text/plain` JSON body (a CORS "simple" request, so no preflight):

```json
{"s": "buildly", "p": "/pricing/", "r": "www.google.com", "u": {"source": "newsletter", "campaign": "dec"}, "w": 1440}
```

- `p` is `location.pathname` only, never the query string or fragment.
- `r` is the referrer's **host only**, and only when it differs from the page's host.
- `u` holds `utm_source`, `utm_medium`, `utm_campaign`, `utm_term`, `utm_content` if present
  (the collector stores source, medium and campaign).
- `w` is `screen.width`; the collector stores only a bucket: `mobile` (< 768),
  `tablet` (< 1024) or `desktop`.

## What the collector stores

One row per page view (`analytics/schema.sql`):

| Column | Example | Notes |
|---|---|---|
| `site` | `buildly` | |
| `day` | `2026-12-07` | UTC |
| `ts` | `1796679462` | Unix seconds |
| `path` | `/pricing/` | `…/index.html` becomes `…/`; max 300 chars |
| `referrer` | `google.com` | Host, lower-case, `www.` removed; empty for direct or same-site |
| `utm_source`, `utm_medium`, `utm_campaign` | `newsletter` | Lower-case, max 100 chars |
| `device` | `desktop` | `mobile`, `tablet`, `desktop` or empty |
| `visitor` | `7b03b941276ce7eb` | `sha256(daily_salt | site | ip | user_agent)`, first 16 hex chars |

The salt table only ever holds the current day's random salt. When a new day starts the old
salt is deleted, so a hash cannot be recomputed or linked to the next day's hash.
Consequently **"visitors" for a range is the sum of daily unique visitors** (distinct
`(day, visitor)` pairs). The same person on three days counts three times. This is the
honest number a cookieless, daily-salted design can give.

Collector rules, in order: body ≤ 4 KB and valid JSON (else `400`/`413`); site id known
(else `403`); request `Origin` in that site's `origins` (else `403`); not a bot (else a silent
`202`, nothing stored); otherwise store and return `204`. CORS: `/collect` reflects the origin
when it belongs to any configured site; `/api/*` reflects only origins in
`STATS_CORS_ORIGINS` / `stats_cors_origins`.

## Stats API

Read-only, identical on all backends. Every call needs `Authorization: Bearer <token>`.
Without a configured token the API answers `503`; with a wrong one, `401`.

### `GET /api/stats?site=<id>&days=28&end=YYYY-MM-DD&limit=10`

`days` (1–366, default 28) sets the range for `daily` and the top lists. `end` defaults to
today (UTC). `totals` always covers the 7 and 28 days ending on `end`, each with the
previous period of the same length. `change` is a fraction (`0.2` = +20%), or `null` when the
previous period had no data.

```json
{
  "site": "buildly",
  "generated_at": "2026-12-07T21:40:00Z",
  "timezone": "UTC",
  "range": {"from": "2026-11-10", "to": "2026-12-07", "days": 28},
  "totals": {
    "7d":  {"from": "2026-12-01", "to": "2026-12-07", "visitors": 345, "views": 611,
            "previous": {"from": "2026-11-24", "to": "2026-11-30", "visitors": 367, "views": 610},
            "change": {"visitors": -0.0599, "views": 0.0016}},
    "28d": {"from": "2026-11-10", "to": "2026-12-07", "visitors": 1350, "views": 2266,
            "previous": {"from": "2026-10-13", "to": "2026-11-09", "visitors": 1121, "views": 1852},
            "change": {"visitors": 0.2043, "views": 0.2235}}
  },
  "daily": [{"date": "2026-11-10", "visitors": 41, "views": 70}],
  "top_pages":     [{"path": "/", "views": 1036, "visitors": 789}],
  "top_referrers": [{"referrer": "google.com", "views": 250, "visitors": 250}],
  "top_sources":   [{"source": "newsletter", "views": 146, "visitors": 146}],
  "top_campaigns": [{"campaign": "december-update", "views": 146, "visitors": 146}],
  "devices":       [{"device": "desktop", "views": 1184, "visitors": 709}]
}
```

`daily` has one entry per day in the range, zero-filled. Top lists are ordered by views and
leave out empty values (direct traffic, untagged visits).

### `GET /api/summary?end=YYYY-MM-DD`

7-day and 28-day totals for every configured site in one call, for fleet dashboards:

```json
{"generated_at": "…", "timezone": "UTC", "to": "2026-12-07",
 "sites": [{"site": "buildly", "7d": {…same as totals.7d…}, "28d": {…}}]}
```

### `GET /api/sites`

`{"sites": ["buildly", "foundry", …]}`: the configured site ids.

Errors are JSON `{"error": "…"}`: `400` bad `end`, `401` bad token, `404` unknown site.

## Option 1: Cloudflare Worker + D1 (default)

Everything is in `analytics/cloudflare/`. You deploy with your own Cloudflare login
(`wrangler login` opens a browser for OAuth); no API token is needed.

1. **Log in and create the database**

   ```bash
   cd ForgeWeb/analytics/cloudflare
   npx wrangler login
   npx wrangler d1 create forgeweb-analytics
   ```

   Copy the printed `database_id` into `wrangler.toml` (`[[d1_databases]]`).

2. **Create the tables**

   ```bash
   npx wrangler d1 execute forgeweb-analytics --remote --file=../schema.sql
   ```

3. **List your sites** in `wrangler.toml` → `[vars] SITES`: each site id with the exact
   origins its pages are served from (scheme + host, no path):

   ```toml
   SITES = '{"buildly": {"origins": ["https://www.buildly.io", "https://buildly.io"]}, "foundry": {"origins": ["https://foundry.example"]}}'
   STATS_CORS_ORIGINS = "http://localhost:8000"
   ```

   If you'd rather not commit your site list to a shared repo, copy `wrangler.toml` to
   `wrangler.local.toml` (gitignored) and deploy with `npx wrangler deploy -c wrangler.local.toml`.

4. **Set the stats token** (any long random string; `python -m forgeweb_analytics token`
   makes one). Wrangler prompts for it, so it never lands in a file:

   ```bash
   npx wrangler secret put STATS_TOKEN
   ```

5. **Deploy**

   ```bash
   npx wrangler deploy
   ```

   Wrangler prints the URL, e.g. `https://forgeweb-analytics.<you>.workers.dev`. The beacon's
   collector is that URL + `/collect`; the stats API base is the URL itself.

6. **Check it**

   ```bash
   curl https://forgeweb-analytics.<you>.workers.dev/health
   curl -H "Authorization: Bearer $TOKEN" "https://forgeweb-analytics.<you>.workers.dev/api/sites"
   ```

A daily cron (in `wrangler.toml`) deletes old salts and, if `RETENTION_DAYS` > 0, raw
events older than that. To use a custom domain, add a route in the Cloudflare dashboard or
a `routes` entry in `wrangler.toml`. The free tiers of Workers and D1 cover small and
medium sites comfortably.

Local development: `npx wrangler dev` plus
`npx wrangler d1 execute forgeweb-analytics --local --file=../schema.sql`.
Tests: `cd analytics/cloudflare && npm test` (Node 22.5+; uses `node:sqlite` as a D1
stand-in, no install needed).

## Option 2: local JSON store

A stdlib-only Python collector that writes one JSON line per page view:

```
analytics-data/events/<site>/<YYYY-MM-DD>.jsonl
analytics-data/salts.json            (today's salt only)
```

```bash
cd ForgeWeb/analytics
cat > analytics.json <<'EOF'
{
  "storage": "jsonl:analytics-data",
  "stats_token": "<long random string>",
  "sites": {"demo": {"origins": ["http://demo.localhost:8000"]}},
  "stats_cors_origins": []
}
EOF
python -m forgeweb_analytics serve --config analytics.json --port 8790
```

It serves the same routes as the Worker (`/collect`, `/api/stats`, `/api/summary`,
`/api/sites`, `/health`) plus `/fw-analytics.min.js`. Behind a reverse proxy set
`"trust_proxy": true` so the client IP comes from `CF-Connecting-IP`/`X-Forwarded-For`.
Environment overrides: `FW_ANALYTICS_CONFIG`, `FW_ANALYTICS_STORAGE`, `FW_ANALYTICS_TOKEN`,
`FW_ANALYTICS_SITES`.

Sample data for demos: `python -m forgeweb_analytics seed --storage jsonl:analytics-data --site demo`.
Print a report without a server: `python -m forgeweb_analytics report --storage jsonl:analytics-data --site demo`.

Fine for development and small self-hosted sites (queries scan the day files in range).

## Option 3: remote database

Same collector, pointed at a database URL. PostgreSQL first; the SQL is portable.

```json
{"storage": "postgresql://analytics:…@db.example.com:5432/analytics", …}
```

Install a driver: `pip install "psycopg[binary]"` (or `psycopg2-binary`). Tables are created
on first start from `analytics/schema.sql`. `sqlite:///path/to/analytics.db` also works,
with no extra dependency.

## ForgeWeb integration

Open **Admin → Analytics → Setup**:

| Field | Meaning |
|---|---|
| Add the beacon to every page | When on, ForgeWeb injects the inline beacon before `</head>` of every page it generates or saves (site setup, page editor, file saves). Turning it off removes it on the next save. Injection is idempotent: the tag carries `data-forgeweb-analytics` and is replaced, never duplicated. |
| Site id, Collector URL | Written into the injected beacon. |
| Read stats from | **Stats API** (the Worker or a self-hosted collector, with its base URL and token) or **Local storage** (a storage URL ForgeWeb opens directly; default `jsonl:analytics-data` inside `ForgeWeb/`). |
| Stats token | Saved in `admin/site-config.json` (gitignored). `FW_ANALYTICS_TOKEN` in `ForgeWeb/.env` takes precedence. The browser never receives it: the page calls ForgeWeb's `/api/analytics/stats`, which calls the stats API server-side. |

In local mode, **Load sample data** fills the store with 60 days of demo traffic so the page
can be tried without a collector.

ForgeWeb admin endpoints (same-origin only; cross-site requests get `403`):

| Endpoint | |
|---|---|
| `GET /api/analytics/config` | Settings without the token (`has_token` instead) plus the snippet |
| `POST /api/analytics/config` | Save settings (blank `stats_token` keeps the saved one) |
| `GET /api/analytics/stats?days=28` | The stats API response for the configured site |
| `POST /api/analytics/seed-sample` | Local mode only: write sample traffic (refuses if the site already has data) |

`assets/js/shared-header.js` also has a `forgewebAnalytics` block for sites that load the
shared header instead of being built by ForgeWeb; it injects the beacon by `src` unless the
page already carries one.

## Tests

```bash
cd ForgeWeb/analytics
python -m unittest discover -s tests                  # core, JSON, SQLite, collector, admin glue
FW_ANALYTICS_TEST_PG_URL=postgresql://localhost/fwa_test python -m unittest discover -s tests   # + Postgres
cd cloudflare && npm test                             # Worker, D1 SQL, beacon (source and minified)
```

`tests/fixtures/events.json` and `expected_report.json` are shared: every backend, including
the Worker, must produce exactly the expected report. Regenerate with
`python tests/make_fixtures.py` after an intentional change to the report.

## Limits and choices

- Days are UTC.
- Visitors over a range are summed daily uniques (see above).
- No per-IP rate limiting in the collector; add a Cloudflare rate-limiting rule on
  `/collect` if a site attracts abuse.
- Referrer paths are never kept, so "which Reddit thread" is not available; use utm tags.
- Do Not Track / Global Privacy Control are not consulted, because nothing personal is
  collected or kept. Add a check in the beacon if a site's policy requires it.
