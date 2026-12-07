# ForgeWeb Analytics

First-party, cookieless web analytics for ForgeWeb sites. Full guide: [devdocs/ANALYTICS.md](../devdocs/ANALYTICS.md).

| Folder | |
|---|---|
| `beacon/` | The ~1 KB browser beacon (`fw-analytics.min.js` ships, `fw-analytics.js` is the readable source) |
| `cloudflare/` | **Option 1 (default):** Cloudflare Worker + D1 collector and stats API |
| `forgeweb_analytics/` | Python package: **option 2** local JSON store, **option 3** Postgres/SQL, self-hosted collector, report builder, CLI |
| `schema.sql` | Portable schema shared by D1, SQLite and Postgres |
| `tests/` | Python tests and golden fixtures shared with the Worker tests |

```bash
python -m forgeweb_analytics --help              # run from this folder
python -m unittest discover -s tests             # Python tests
cd cloudflare && npm test                        # Worker + beacon tests (Node 22.5+)
```

Optional dependency for PostgreSQL: `pip install "psycopg[binary]"` (or `psycopg2-binary`).
