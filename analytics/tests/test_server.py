"""Collector + stats API, both in-process and over real HTTP."""

import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from forgeweb_analytics import client  # noqa: E402
from forgeweb_analytics.config import Config, load_config  # noqa: E402
from forgeweb_analytics.server import AnalyticsApp, make_handler  # noqa: E402
from forgeweb_analytics.storage import JsonlStorage  # noqa: E402

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
TOKEN = "test-token-123"


def body(**kw):
    return json.dumps(kw).encode()


class AppTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        cfg = Config(
            storage="jsonl:" + self.dir,
            stats_token=TOKEN,
            sites={"demo": {"origins": ["https://example.com"]}},
            stats_cors_origins=["http://localhost:8000"],
        )
        self.app = AnalyticsApp(cfg)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def collect(self, data, origin="https://example.com", ua=UA):
        return self.app.collect(data, origin=origin, user_agent=ua, ip="203.0.113.5")

    def test_collect_and_report(self):
        self.assertEqual(self.collect(body(s="demo", p="/", w=1440))[0], 204)
        self.assertEqual(self.collect(body(s="demo", p="/about/", r="https://google.com/x"))[0], 204)
        self.assertEqual(self.collect(body(s="demo", p="/"), ua="Googlebot/2.1")[0], 202)
        self.assertEqual(self.collect(body(s="demo", p="/"), origin="https://evil.com")[0], 403)
        self.assertEqual(self.collect(body(s="other", p="/"))[0], 403)
        self.assertEqual(self.collect(b"not json")[0], 400)
        self.assertEqual(self.collect(b"x" * 5000)[0], 413)

        status, rep = self.app.api("/api/stats", "site=demo&days=7", f"Bearer {TOKEN}")
        self.assertEqual(status, 200)
        self.assertEqual(rep["totals"]["7d"]["views"], 2)
        self.assertEqual(rep["totals"]["7d"]["visitors"], 1)
        self.assertEqual(rep["top_referrers"], [{"referrer": "google.com", "views": 1, "visitors": 1}])
        self.assertEqual(rep["devices"], [{"device": "desktop", "views": 1, "visitors": 1}])

    def test_no_ip_or_ua_on_disk(self):
        self.collect(body(s="demo", p="/"))
        blob = ""
        for root, _, files in os.walk(self.dir):
            for f in files:
                with open(os.path.join(root, f)) as fh:
                    blob += fh.read()
        self.assertNotIn("203.0.113.5", blob)
        self.assertNotIn("Chrome", blob)

    def test_api_auth(self):
        self.assertEqual(self.app.api("/api/sites", "", None)[0], 401)
        self.assertEqual(self.app.api("/api/sites", "", "Bearer wrong")[0], 401)
        self.assertEqual(self.app.api("/api/sites", "", f"Bearer {TOKEN}"), (200, {"sites": ["demo"]}))
        self.assertEqual(self.app.api("/api/stats", "site=../x", f"Bearer {TOKEN}")[0], 404)
        self.assertEqual(self.app.api("/api/stats", "site=demo&end=bad", f"Bearer {TOKEN}")[0], 400)
        status, summary = self.app.api("/api/summary", "", f"Bearer {TOKEN}")
        self.assertEqual((status, summary["sites"][0]["site"]), (200, "demo"))
        self.app.config.stats_token = ""
        self.assertEqual(self.app.api("/api/sites", "", f"Bearer {TOKEN}")[0], 503)

    def test_cors(self):
        self.assertEqual(self.app.collect_cors("https://example.com")["Access-Control-Allow-Origin"], "https://example.com")
        self.assertNotIn("Access-Control-Allow-Origin", self.app.collect_cors("https://evil.com"))
        self.assertEqual(self.app.stats_cors("http://localhost:8000")["Access-Control-Allow-Headers"], "Authorization")
        self.assertNotIn("Access-Control-Allow-Origin", self.app.stats_cors("https://example.com"))


class HttpTest(unittest.TestCase):
    """Runs the real server on a free port and talks to it like a browser and like ForgeWeb."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cfg_path = os.path.join(cls.dir, "analytics.json")
        with open(cfg_path, "w") as f:
            json.dump({"storage": "jsonl:data", "stats_token": TOKEN,
                       "sites": {"demo": ["https://example.com"]}}, f)
        cfg = load_config(cfg_path)
        assert cfg.storage == "jsonl:" + os.path.join(cls.dir, "data")
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(AnalyticsApp(cfg)))
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.dir, ignore_errors=True)

    def req(self, path, data=None, headers=None, method=None):
        r = urllib.request.Request(self.base + path, data=data, headers=headers or {}, method=method)
        try:
            with urllib.request.urlopen(r) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def test_beacon_flow(self):
        status, headers, _ = self.req("/collect", method="OPTIONS", headers={"Origin": "https://example.com"})
        self.assertEqual((status, headers.get("Access-Control-Allow-Origin")), (204, "https://example.com"))
        status, headers, _ = self.req(
            "/collect", data=body(s="demo", p="/hello", u={"source": "newsletter"}),
            headers={"Origin": "https://example.com", "User-Agent": UA, "Content-Type": "text/plain"},
        )
        self.assertEqual(status, 204)
        self.assertNotIn("Set-Cookie", headers)

        status, _, raw = self.req("/api/stats?site=demo&days=1", headers={"Authorization": f"Bearer {TOKEN}"})
        self.assertEqual(status, 200)
        rep = json.loads(raw)
        self.assertEqual(rep["top_pages"][0]["path"], "/hello")
        self.assertEqual(rep["top_sources"][0]["source"], "newsletter")

        # ForgeWeb's admin client in api mode
        rep2 = client.fetch_report({"mode": "api", "stats_url": self.base, "stats_token": TOKEN, "site_id": "demo"}, days=1)
        self.assertEqual(rep2["totals"]["7d"]["views"], 1)
        with self.assertRaises(client.StatsError) as cm:
            client.fetch_report({"mode": "api", "stats_url": self.base, "stats_token": "bad", "site_id": "demo"})
        self.assertEqual(cm.exception.status, 401)

    def test_beacon_js_served(self):
        status, headers, raw = self.req("/fw-analytics.min.js")
        self.assertEqual(status, 200)
        self.assertIn("sendBeacon", raw.decode())
        self.assertLess(len(raw), 1300)


class ClientUserAgentTest(unittest.TestCase):
    def test_api_client_names_itself(self):
        """Cloudflare 403s urllib's default user-agent, so the client must send its own."""
        seen = {}

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"sites": []}'

        def fake_urlopen(req, timeout=None):
            seen["ua"] = req.get_header("User-agent")
            return Resp()

        real = client.urllib.request.urlopen
        client.urllib.request.urlopen = fake_urlopen
        try:
            client.fetch_sites({"mode": "api", "stats_url": "https://stats.example", "stats_token": "t"})
        finally:
            client.urllib.request.urlopen = real
        self.assertTrue(seen["ua"].startswith("ForgeWeb-Analytics/"))


class ClientLocalTest(unittest.TestCase):
    def test_local_mode(self):
        d = tempfile.mkdtemp()
        try:
            from forgeweb_analytics import sample

            sample.generate(JsonlStorage(d), site="demo", days=10, end="2026-12-07", base_visitors=3)
            rep = client.fetch_report({"mode": "local", "storage": "jsonl:" + d, "site_id": "demo"}, end="2026-12-07")
            self.assertGreater(rep["totals"]["7d"]["views"], 0)
            self.assertEqual(client.fetch_sites({"mode": "local", "storage": "jsonl:" + d}), ["demo"])
            with self.assertRaises(client.StatsError):
                client.fetch_report({"mode": "api"}, site="demo")
        finally:
            shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()
