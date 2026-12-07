import os
import sys
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from forgeweb_analytics import core  # noqa: E402
from forgeweb_analytics.core import Rejected, build_event  # noqa: E402

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
SITES = {"demo": {"origins": ["https://example.com", "https://www.example.com"]}, "open": {"origins": ["*"]}}
NOW = datetime(2026, 12, 7, 15, 30, tzinfo=timezone.utc)


def ev(payload, origin="https://example.com", ua=UA, ip="203.0.113.9", now=NOW):
    return build_event(
        payload, sites=SITES, origin=origin, user_agent=ua, ip=ip, salt_for_day=lambda d: "salt-" + d, now=now
    )


class NormalizeTests(unittest.TestCase):
    def test_paths(self):
        n = core.normalize_path
        self.assertEqual(n("/a/b?x=1#top"), "/a/b")
        self.assertEqual(n("/docs/index.html"), "/docs/")
        self.assertEqual(n("//a///b"), "/a/b")
        self.assertEqual(n("https://example.com/x/y?q"), "/x/y")
        self.assertEqual(n(""), "/")
        self.assertEqual(n(None), "/")
        self.assertEqual(len(n("/" + "a" * 1000)), core.MAX_PATH_LEN)

    def test_referrers(self):
        r = core.normalize_referrer
        self.assertEqual(r("https://www.Google.com/search?q=secret"), "google.com")
        self.assertEqual(r("news.ycombinator.com"), "news.ycombinator.com")
        self.assertEqual(r("example.com", own_host="www.example.com"), "")
        self.assertEqual(r("localhost"), "")
        self.assertEqual(r("<script>"), "")
        self.assertEqual(r(42), "")

    def test_devices(self):
        self.assertEqual(core.device_bucket(375), "mobile")
        self.assertEqual(core.device_bucket(800), "tablet")
        self.assertEqual(core.device_bucket(1920), "desktop")
        self.assertEqual(core.device_bucket(None), "")
        self.assertEqual(core.device_bucket("wide"), "")

    def test_bots(self):
        for ua in ["", "short", "Googlebot/2.1", "curl/8.4.0", "python-requests/2.31",
                   "Mozilla/5.0 HeadlessChrome/120.0", "facebookexternalhit/1.1"]:
            self.assertTrue(core.is_bot(ua), ua)
        self.assertFalse(core.is_bot(UA))

    def test_origins(self):
        self.assertTrue(core.origin_allowed("https://example.com/", ["https://example.com"]))
        self.assertFalse(core.origin_allowed("https://evil.com", ["https://example.com"]))
        self.assertFalse(core.origin_allowed(None, ["https://example.com"]))
        self.assertTrue(core.origin_allowed(None, ["*"]))
        self.assertFalse(core.origin_allowed("https://example.com", []))


class BuildEventTests(unittest.TestCase):
    def test_valid_event_keeps_no_personal_data(self):
        e = ev({"s": "demo", "p": "/pricing/?email=a@b.c", "r": "https://t.co/abc",
                "u": {"source": "Newsletter", "campaign": "Dec"}, "w": 390})
        self.assertEqual(e.site, "demo")
        self.assertEqual(e.day, "2026-12-07")
        self.assertEqual(e.path, "/pricing/")
        self.assertEqual(e.referrer, "t.co")
        self.assertEqual((e.utm_source, e.utm_campaign), ("newsletter", "dec"))
        self.assertEqual(e.device, "mobile")
        self.assertEqual(len(e.visitor), 16)
        flat = str(e.to_dict())
        self.assertNotIn("203.0.113.9", flat)
        self.assertNotIn("Safari", flat)
        self.assertNotIn("a@b.c", flat)

    def test_visitor_hash_is_daily(self):
        a = ev({"s": "demo", "p": "/"})
        b = ev({"s": "demo", "p": "/other"})
        self.assertEqual(a.visitor, b.visitor)  # same person, same day
        c = ev({"s": "demo", "p": "/"}, now=datetime(2026, 12, 8, 1, tzinfo=timezone.utc))
        self.assertNotEqual(a.visitor, c.visitor)  # new day, new salt
        d = ev({"s": "demo", "p": "/"}, ip="198.51.100.1")
        self.assertNotEqual(a.visitor, d.visitor)

    def test_rejections(self):
        cases = [
            ("not a dict", {}, 400),
            ({"s": "../etc"}, {}, 400),
            ({"s": "nope"}, {}, 403),
            ({"s": "demo"}, {"origin": "https://evil.com"}, 403),
            ({"s": "demo"}, {"origin": None}, 403),
            ({"s": "demo"}, {"ua": "Googlebot/2.1 (+http://www.google.com/bot.html)"}, 202),
        ]
        for payload, kw, status in cases:
            with self.assertRaises(Rejected) as cm:
                ev(payload, **kw)
            self.assertEqual(cm.exception.status, status, (payload, kw))

    def test_wildcard_site(self):
        self.assertEqual(ev({"s": "open"}, origin="http://localhost:8000").site, "open")


if __name__ == "__main__":
    unittest.main()
