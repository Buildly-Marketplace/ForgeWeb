"""A small self-hosted collector + stats API (stdlib only).

Routes (identical to the Cloudflare Worker):

    POST /collect              beacon endpoint (text/plain JSON body), 204 on success
    OPTIONS /collect           CORS preflight
    GET  /api/stats?site=&days=&end=&limit=   per-site report       (Bearer token)
    GET  /api/summary?end=     7d/28d totals for every configured site (Bearer token)
    GET  /api/sites            configured site ids                  (Bearer token)
    GET  /fw-analytics.min.js  the beacon, for self-hosting
    GET  /health
"""

import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import stats
from .core import MAX_BODY_BYTES, SITE_ID_RE, Rejected, build_event, origin_allowed
from .storage import open_storage

BEACON_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "beacon", "fw-analytics.min.js")


class AnalyticsApp:
    """Request handling with no HTTP server attached, so tests can call it directly."""

    def __init__(self, config, storage=None):
        self.config = config
        self.storage = storage or open_storage(config.storage)

    # -- CORS ------------------------------------------------------------
    def collect_cors(self, origin):
        if origin and origin_allowed(origin, list(self.config.all_origins)):
            return {
                "Access-Control-Allow-Origin": origin,
                "Access-Control-Allow-Methods": "POST, OPTIONS",
                "Access-Control-Allow-Headers": "Content-Type",
                "Access-Control-Max-Age": "86400",
                "Vary": "Origin",
            }
        return {"Vary": "Origin"}

    def stats_cors(self, origin):
        if origin and origin_allowed(origin, self.config.stats_cors_origins):
            return {
                "Access-Control-Allow-Origin": origin,
                "Access-Control-Allow-Methods": "GET, OPTIONS",
                "Access-Control-Allow-Headers": "Authorization",
                "Vary": "Origin",
            }
        return {"Vary": "Origin"}

    # -- handlers --------------------------------------------------------
    def collect(self, body, *, origin, user_agent, ip, now=None):
        """Returns (status, payload_or_None)."""
        if len(body) > MAX_BODY_BYTES:
            return 413, {"error": "too large"}
        try:
            payload = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return 400, {"error": "bad json"}
        try:
            event = build_event(
                payload,
                sites=self.config.sites,
                origin=origin,
                user_agent=user_agent,
                ip=ip,
                salt_for_day=self.storage.salt_for_day,
                now=now,
            )
        except Rejected as r:
            # Bots get a quiet 202 so they have nothing to learn from.
            return r.status, (None if r.status == 202 else {"error": r.reason})
        self.storage.record(event)
        return 204, None

    def authorized(self, auth_header):
        token = self.config.stats_token
        if not token:
            return False
        if not auth_header or not auth_header.startswith("Bearer "):
            return False
        return hmac.compare_digest(auth_header[7:].strip().encode(), token.encode())

    def api(self, path, query, auth_header):
        """Returns (status, payload)."""
        if not self.config.stats_token:
            return 503, {"error": "stats API disabled: set stats_token / FW_ANALYTICS_TOKEN"}
        if not self.authorized(auth_header):
            return 401, {"error": "unauthorized"}
        q = {k: v[-1] for k, v in parse_qs(query).items()}
        try:
            if path == "/api/sites":
                return 200, {"sites": sorted(self.config.sites.keys())}
            if path == "/api/summary":
                return 200, stats.build_summary(self.storage, sorted(self.config.sites.keys()), end=q.get("end"))
            if path == "/api/stats":
                site = q.get("site", "")
                if not SITE_ID_RE.match(site) or site not in self.config.sites:
                    return 404, {"error": "unknown site"}
                return 200, stats.build_report(
                    self.storage, site, end=q.get("end"), days=q.get("days", 28), limit=q.get("limit", 10)
                )
        except ValueError as exc:
            return 400, {"error": str(exc)}
        return 404, {"error": "not found"}


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        server_version = "ForgeWebAnalytics/1.0"

        def log_message(self, fmt, *args):  # no IPs in logs
            pass

        def _send(self, status, payload=None, headers=None, body=None, ctype="application/json"):
            self.send_response(status)
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            if payload is not None:
                body = json.dumps(payload).encode("utf-8")
            if body is not None:
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
            else:
                self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if body is not None:
                self.wfile.write(body)

        def _ip(self):
            if app.config.trust_proxy:
                fwd = self.headers.get("CF-Connecting-IP") or self.headers.get("X-Forwarded-For", "")
                if fwd:
                    return fwd.split(",")[0].strip()
            return self.client_address[0]

        def do_OPTIONS(self):
            path = urlsplit(self.path).path
            origin = self.headers.get("Origin")
            cors = app.collect_cors(origin) if path == "/collect" else app.stats_cors(origin)
            self._send(204, headers=cors)

        def do_POST(self):
            path = urlsplit(self.path).path
            origin = self.headers.get("Origin")
            if path != "/collect":
                return self._send(404, {"error": "not found"})
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY_BYTES:
                return self._send(413, {"error": "too large"}, headers=app.collect_cors(origin))
            body = self.rfile.read(length)
            status, payload = app.collect(
                body, origin=origin, user_agent=self.headers.get("User-Agent", ""), ip=self._ip()
            )
            self._send(status, payload, headers=app.collect_cors(origin))

        def do_GET(self):
            parts = urlsplit(self.path)
            origin = self.headers.get("Origin")
            if parts.path == "/health":
                return self._send(200, {"ok": True})
            if parts.path == "/fw-analytics.min.js":
                with open(BEACON_PATH, "rb") as f:
                    body = f.read()
                return self._send(
                    200,
                    body=body,
                    ctype="application/javascript",
                    headers={"Access-Control-Allow-Origin": "*"},
                )
            if parts.path.startswith("/api/"):
                status, payload = app.api(parts.path, parts.query, self.headers.get("Authorization"))
                return self._send(status, payload, headers=app.stats_cors(origin))
            self._send(404, {"error": "not found"})

    return Handler


def serve(config, host="127.0.0.1", port=8790):
    app = AnalyticsApp(config)
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    print(f"ForgeWeb Analytics collector on http://{host}:{port}  storage={config.storage}")
    print(f"  sites: {', '.join(sorted(config.sites)) or '(none - add some to analytics.json)'}")
    if not config.stats_token:
        print("  stats API disabled: set stats_token in the config or FW_ANALYTICS_TOKEN")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        app.storage.close()
