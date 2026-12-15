# Managing several sites with one ForgeWeb

One ForgeWeb checkout can manage every site in its `sites/` folder, so site repos no longer
need their own ForgeWeb submodule or copy.

```
ForgeWeb/
├── admin/            admin tools (shared)
├── sites/            site checkouts, each its own git repo (gitignored)
│   ├── example-web/
│   └── another-web/
└── sites-data/       each site's admin state (gitignored)
    ├── example/      forgeweb.db, site-config.json, branding-config.json, .env
    └── another/
```

Multi-site mode is on when the `sites/` folder exists. Without it, ForgeWeb works as before:
it manages the repo it sits in.

## Setup

1. Clone site repos into `sites/`.
2. Start ForgeWeb (`./ops/startup.sh`) and open `/admin/`. Pick a site; switch from the sidebar.

`python3 admin/sites.py list` shows the sites and the folder each one publishes.

## Site registry (optional)

With no registry, every folder in `sites/` is a site. Its id is the folder name and it
publishes `docs/` if that exists, otherwise the repo root. A registry adds names, URLs and
publish folders. Put it at `ForgeWeb/sites.yaml`, or point to a list you already have:

```
FORGEWEB_SITES_FILE=~/somewhere/fleet/sites.yaml     # in ForgeWeb/.env
```

| Field | Meaning |
|---|---|
| `id` | letters, digits, `-` and `_`; also the name of the folder in `sites-data/` |
| `name`, `url` | shown in the admin |
| `local` | the checkout: absolute, or relative to the parent of the registry's folder |
| `publish_dir` | published folder in the repo; `.` for the repo root |
| `forgeweb` | `null` hides the site from ForgeWeb |

Other fields are ignored. Entries whose checkout is not in this install's `sites/` folder are
skipped, so several ForgeWeb installs can share one registry. `.yaml` needs PyYAML; `.json`
does not. Edits show up on the next page load.

## Settings

In `ForgeWeb/.env`:

| Variable | Default |
|---|---|
| `PORT` | `8000` (give each install its own) |
| `FORGEWEB_SITES_FILE` | `sites.yaml` if present |
| `FORGEWEB_SITES_DIR` | `sites` |
| `FORGEWEB_DATA_DIR` | `sites-data` |

Site-specific variables (`LOGO_PATH`, `BRAND_PRIMARY_COLOR`, …) go in `sites-data/<id>/.env`.
`WEBSITE_ROOT` is for single-site installs only; use `publish_dir` instead.

## Moving a site off its embedded copy

The admin database and config are gitignored, so they exist only in the embedded copy.
Copy them before deleting it:

```bash
python3 admin/sites.py import-state --site example --from sites/example-web/ForgeWeb
```

The old copy is only read. Existing state is kept unless you add `--replace`. Then remove the
submodule from the site repo: `git rm ForgeWeb` (and `.gitmodules` if it is empty).

## How a request finds its site

- Admin pages send `X-ForgeWeb-Site: <id>` with every API call, and their links carry `?fw_site=<id>`.
  A tab always writes to the site it was opened for, even after another tab switches.
- Page views and previews without either use the site opened last.
- A write that names no site is refused (400).
- `GET /api/sites` lists the sites.

Helper scripts (`sync_db.py`, `import_*.py`, `regenerate-index.py`, `database.py`) take
`--site <id>` or `FORGEWEB_SITE`.
