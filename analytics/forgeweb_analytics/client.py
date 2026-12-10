"""How ForgeWeb's admin reads analytics, whatever backend collects them.

    mode "api":   call a stats API (the Cloudflare Worker, or a self-hosted collector)
                  with a Bearer token that stays on the local machine.
    mode "local": open a storage URL directly (JSON store, SQLite or Postgres) and
                  build the report in-process. No collector needs to be running.
"""

import json
import urllib.error
import urllib.parse
import urllib.request

from . import stats
from .storage import open_storage


class StatsError(Exception):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


# Cloudflare answers urllib's default "Python-urllib/x.y" user-agent with 403
# (Browser Integrity Check), so name the client explicitly.
USER_AGENT = "ForgeWeb-Analytics/1.0 (+https://github.com/Buildly-Marketplace/ForgeWeb)"


def _get_json(url, token, timeout=15):
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("error", e.reason)
        except Exception:
            msg = e.reason
        raise StatsError(f"stats API returned {e.code}: {msg}", e.code)
    except (urllib.error.URLError, TimeoutError) as e:
        raise StatsError(f"stats API unreachable: {e}")


def fetch_report(settings, site=None, days=28, end=None):
    """`settings` is ForgeWeb's `analytics` config block (see devdocs/ANALYTICS.md)."""
    site = site or settings.get("site_id")
    if not site:
        raise StatsError("no site id configured", 400)
    mode = settings.get("mode", "api")
    if mode == "local":
        storage = open_storage(settings.get("storage") or "jsonl:analytics-data")
        try:
            return stats.build_report(storage, site, end=end, days=days)
        finally:
            storage.close()
    base = (settings.get("stats_url") or "").rstrip("/")
    token = settings.get("stats_token") or ""
    if not base or not token:
        raise StatsError("stats_url and stats_token are required in api mode", 400)
    q = {"site": site, "days": days}
    if end:
        q["end"] = end
    return _get_json(f"{base}/api/stats?{urllib.parse.urlencode(q)}", token)


def fetch_sites(settings):
    mode = settings.get("mode", "api")
    if mode == "local":
        storage = open_storage(settings.get("storage") or "jsonl:analytics-data")
        try:
            return storage.sites()
        finally:
            storage.close()
    base = (settings.get("stats_url") or "").rstrip("/")
    token = settings.get("stats_token") or ""
    if not base or not token:
        raise StatsError("stats_url and stats_token are required in api mode", 400)
    return _get_json(f"{base}/api/sites", token).get("sites", [])
