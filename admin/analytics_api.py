"""ForgeWeb admin glue for first-party analytics (see devdocs/ANALYTICS.md).

Settings live in admin/site-config.json under "analytics" (that file is gitignored):

    "analytics": {
      "enabled": true,                 # inject the beacon into pages ForgeWeb builds
      "site_id": "buildly",
      "collector_url": "https://forgeweb-analytics.<you>.workers.dev/collect",
      "mode": "api",                   # "api": read a stats API; "local": read a storage URL directly
      "stats_url": "https://forgeweb-analytics.<you>.workers.dev",
      "stats_token": "...",            # or FW_ANALYTICS_TOKEN in ForgeWeb/.env (preferred)
      "storage": "jsonl:analytics-data"  # local mode only; relative paths are inside ForgeWeb/
    }

The stats token never leaves this machine: the admin page calls ForgeWeb's own
/api/analytics/* endpoints, which call the stats API server-side.
"""

import html
import json
import os
import re
import sys

FORGE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANALYTICS_DIR = os.path.join(FORGE_DIR, "analytics")
BEACON_MIN = os.path.join(ANALYTICS_DIR, "beacon", "fw-analytics.min.js")
MARKER = "data-forgeweb-analytics"

if ANALYTICS_DIR not in sys.path:
    sys.path.insert(0, ANALYTICS_DIR)

from forgeweb_analytics import client as fwa_client  # noqa: E402
from forgeweb_analytics import sample as fwa_sample  # noqa: E402
from forgeweb_analytics.core import SITE_ID_RE  # noqa: E402
from forgeweb_analytics.storage import open_storage  # noqa: E402

DEFAULTS = {
    "enabled": False,
    "site_id": "",
    "collector_url": "",
    "mode": "local",
    "stats_url": "",
    "stats_token": "",
    "storage": "jsonl:analytics-data",
}
FIELDS = tuple(DEFAULTS.keys())


def _config_path(admin_dir):
    return os.path.join(admin_dir, "site-config.json")


def _resolve_storage(url):
    for prefix in ("jsonl:", "json:"):
        if url.startswith(prefix):
            path = url[len(prefix):]
            if not os.path.isabs(path):
                return prefix + os.path.join(FORGE_DIR, path)
    return url


def load_settings(admin_dir):
    settings = dict(DEFAULTS)
    try:
        with open(_config_path(admin_dir), "r", encoding="utf-8") as f:
            settings.update({k: v for k, v in (json.load(f).get("analytics") or {}).items() if k in FIELDS})
    except (OSError, ValueError):
        pass
    if os.environ.get("FW_ANALYTICS_TOKEN"):
        settings["stats_token"] = os.environ["FW_ANALYTICS_TOKEN"]
    return settings


def effective(settings):
    s = dict(settings)
    s["storage"] = _resolve_storage(s.get("storage") or DEFAULTS["storage"])
    return s


def save_settings(admin_dir, incoming):
    path = _config_path(admin_dir)
    try:
        with open(path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        cfg = {}
    current = dict(DEFAULTS)
    current.update(cfg.get("analytics") or {})
    for k in FIELDS:
        if k not in incoming:
            continue
        v = incoming[k]
        if k == "stats_token" and not v:
            continue  # blank means "keep the saved token"
        current[k] = bool(v) if k == "enabled" else str(v).strip()
    if current["site_id"] and not SITE_ID_RE.match(current["site_id"]):
        raise ValueError("site id may use letters, digits, '.', '_' and '-' only")
    if current["mode"] not in ("api", "local"):
        raise ValueError("mode must be 'api' or 'local'")
    for k in ("collector_url", "stats_url"):
        if current[k] and not re.match(r"^https?://", current[k]):
            raise ValueError(f"{k} must start with http:// or https://")
    cfg["analytics"] = current
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    return current


def public_settings(settings):
    """Settings safe to send to the browser: the token is replaced by a flag."""
    out = {k: v for k, v in settings.items() if k != "stats_token"}
    out["has_token"] = bool(settings.get("stats_token"))
    out["token_from_env"] = bool(os.environ.get("FW_ANALYTICS_TOKEN"))
    out["snippet"] = snippet(settings, inline=False)
    return out


def snippet(settings, inline=True):
    """The beacon tag for a page. Inline (default) needs no extra file or path."""
    site, url = settings.get("site_id"), settings.get("collector_url")
    if not site or not url:
        return ""
    if inline:
        with open(BEACON_MIN, "r", encoding="utf-8") as f:
            beacon = f.read().strip()
        cfg = json.dumps({"site": site, "collector": url}).replace("</", "<\\/")
        return f"<script {MARKER}>window.FW_ANALYTICS={cfg};\n{beacon}</script>"
    return (
        f'<script defer {MARKER} src="/assets/js/fw-analytics.min.js" '
        f'data-site="{html.escape(site)}" data-collector="{html.escape(url)}"></script>'
    )


_EXISTING = re.compile(r"[ \t]*<script[^>]*\b" + MARKER + r"\b[^>]*>.*?</script>[ \t]*\n?", re.IGNORECASE | re.DOTALL)


def inject(page_html, settings):
    """Add (or refresh, or remove) the beacon in a built page. Idempotent."""
    if not isinstance(page_html, str) or "</head>" not in page_html.lower():
        return page_html
    page_html = _EXISTING.sub("", page_html)
    if not settings.get("enabled"):
        return page_html
    tag = snippet(settings)
    if not tag:
        return page_html
    idx = page_html.lower().rfind("</head>")
    line_start = page_html.rfind("\n", 0, idx) + 1
    indent = page_html[line_start:idx]
    if indent.strip():  # </head> shares a line with other markup
        return page_html[:idx] + tag + "\n" + page_html[idx:]
    # Own line: put the tag on the line above, one level deeper than </head>.
    return page_html[:line_start] + indent + "  " + tag + "\n" + page_html[line_start:]


def copy_beacon(website_root):
    dest_dir = os.path.join(website_root, "assets", "js")
    os.makedirs(dest_dir, exist_ok=True)
    with open(BEACON_MIN, "rb") as src, open(os.path.join(dest_dir, "fw-analytics.min.js"), "wb") as dst:
        dst.write(src.read())


def stats(settings, days=28, site=None):
    return fwa_client.fetch_report(effective(settings), site=site, days=days)


def seed_sample(settings, days=60):
    s = effective(settings)
    if s.get("mode") != "local":
        raise ValueError("sample data can only be written in local mode")
    site = s.get("site_id") or "demo"
    st = open_storage(s["storage"])
    try:
        if site in st.sites():
            raise ValueError(f"site '{site}' already has data in {s['storage']}; not adding sample traffic on top")
        return site, fwa_sample.generate(st, site=site, days=days)
    finally:
        st.close()


StatsError = fwa_client.StatsError
