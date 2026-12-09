"""ForgeWeb admin integration: settings, beacon injection, stats via the admin client."""

import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "admin"))

import analytics_api  # noqa: E402

PAGE = "<!DOCTYPE html><html><head><title>x</title></head><body>hi</body></html>"


class AdminAnalyticsTest(unittest.TestCase):
    def setUp(self):
        self.admin = tempfile.mkdtemp()
        self.data = tempfile.mkdtemp()
        with open(os.path.join(self.admin, "site-config.json"), "w") as f:
            json.dump({"site": {"name": "Demo"}}, f)
        os.environ.pop("FW_ANALYTICS_TOKEN", None)

    def tearDown(self):
        shutil.rmtree(self.admin, ignore_errors=True)
        shutil.rmtree(self.data, ignore_errors=True)

    def test_settings_roundtrip_and_token_never_public(self):
        saved = analytics_api.save_settings(self.admin, {
            "enabled": True, "site_id": "demo", "collector_url": "https://c.example/collect",
            "mode": "api", "stats_url": "https://c.example", "stats_token": "s3cret"})
        self.assertEqual(saved["stats_token"], "s3cret")
        # blank token keeps the saved one
        analytics_api.save_settings(self.admin, {"stats_token": "", "site_id": "demo2"})
        s = analytics_api.load_settings(self.admin)
        self.assertEqual((s["stats_token"], s["site_id"]), ("s3cret", "demo2"))
        pub = analytics_api.public_settings(s)
        self.assertNotIn("s3cret", json.dumps(pub))
        self.assertTrue(pub["has_token"])
        self.assertIn('data-site="demo2"', pub["snippet"])
        with open(os.path.join(self.admin, "site-config.json")) as f:
            self.assertEqual(json.load(f)["site"], {"name": "Demo"})  # other config untouched

    def test_validation(self):
        for bad in ({"site_id": "../x"}, {"mode": "cloud"}, {"collector_url": "javascript:alert(1)"}):
            with self.assertRaises(ValueError):
                analytics_api.save_settings(self.admin, bad)

    def test_env_token_wins(self):
        os.environ["FW_ANALYTICS_TOKEN"] = "from-env"
        try:
            self.assertEqual(analytics_api.load_settings(self.admin)["stats_token"], "from-env")
        finally:
            del os.environ["FW_ANALYTICS_TOKEN"]

    def test_inject_is_idempotent_and_removable(self):
        s = {"enabled": True, "site_id": "demo", "collector_url": "https://c.example/collect"}
        once = analytics_api.inject(PAGE, s)
        self.assertEqual(once.count("data-forgeweb-analytics"), 1)
        self.assertIn('window.FW_ANALYTICS={"site": "demo", "collector": "https://c.example/collect"}', once)
        self.assertLess(once.index("data-forgeweb-analytics"), once.index("</head>"))
        twice = analytics_api.inject(once, dict(s, collector_url="https://new.example/collect"))
        self.assertEqual(twice.count("data-forgeweb-analytics"), 1)
        self.assertIn("new.example", twice)
        off = analytics_api.inject(twice, dict(s, enabled=False))
        self.assertNotIn("data-forgeweb-analytics", off)
        self.assertEqual(off, PAGE)
        self.assertEqual(analytics_api.inject("<p>fragment</p>", s), "<p>fragment</p>")

    def test_inject_keeps_head_indentation(self):
        s = {"enabled": True, "site_id": "demo", "collector_url": "https://c.example/collect"}
        page = "<html>\n  <head>\n    <title>x</title>\n  </head>\n  <body></body>\n</html>\n"
        out = analytics_api.inject(page, s)
        self.assertIn("\n    <script data-forgeweb-analytics>", out)
        self.assertIn("</script>\n  </head>\n", out)
        self.assertEqual(analytics_api.inject(out, dict(s, enabled=False)), page)

    def test_snippet_escapes_script_breakout(self):
        s = {"enabled": True, "site_id": "demo", "collector_url": "https://c.example/</script><script>alert(1)"}
        self.assertNotIn("</script><script>", analytics_api.snippet(s).split("window.FW_ANALYTICS=", 1)[1].split(";", 1)[0])

    def test_local_mode_with_sample_data(self):
        analytics_api.save_settings(self.admin, {"mode": "local", "site_id": "demo", "storage": "jsonl:" + self.data})
        s = analytics_api.load_settings(self.admin)
        site, n = analytics_api.seed_sample(s, days=14)
        self.assertEqual(site, "demo")
        self.assertGreater(n, 0)
        with self.assertRaises(ValueError):
            analytics_api.seed_sample(s)  # refuses to pile sample data on top of existing data
        rep = analytics_api.stats(s, days=7)
        self.assertEqual(len(rep["daily"]), 7)
        self.assertGreater(rep["totals"]["7d"]["views"], 0)

    def test_copy_beacon(self):
        analytics_api.copy_beacon(self.data)
        self.assertTrue(os.path.exists(os.path.join(self.data, "assets", "js", "fw-analytics.min.js")))


if __name__ == "__main__":
    unittest.main()
