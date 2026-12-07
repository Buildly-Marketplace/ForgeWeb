"""Every storage backend must store events and aggregate them identically.

Backends tested: JSON store, SQLite, and PostgreSQL when FW_ANALYTICS_TEST_PG_URL
points at a scratch database (it will create and drop the tables), e.g.

    FW_ANALYTICS_TEST_PG_URL=postgresql://localhost:5432/fwa_test python -m unittest discover tests
"""

import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from forgeweb_analytics import stats  # noqa: E402
from forgeweb_analytics.core import Event  # noqa: E402
from forgeweb_analytics.storage import JsonlStorage, open_storage  # noqa: E402

PG_URL = os.environ.get("FW_ANALYTICS_TEST_PG_URL")

with open(os.path.join(HERE, "fixtures", "events.json")) as f:
    FIXTURE_EVENTS = [Event(**r) for r in json.load(f)]
with open(os.path.join(HERE, "fixtures", "expected_report.json")) as f:
    EXPECTED = json.load(f)


def E(day, path, visitor, **kw):
    return Event(site=kw.pop("site", "s1"), day=day, ts=0, path=path, visitor=visitor, **kw)


class BackendContract:
    """Mixin: subclasses provide make_storage() and cleanup()."""

    def setUp(self):
        self.st = self.make_storage()

    def tearDown(self):
        self.st.close()
        self.cleanup()

    def test_daily_and_totals(self):
        for e in [
            E("2026-12-01", "/", "a"), E("2026-12-01", "/x", "a"), E("2026-12-01", "/", "b"),
            E("2026-12-02", "/", "a"),  # "a" on a new day is a new daily visitor
            E("2026-12-02", "/", "c", site="s2"),
        ]:
            self.st.record(e)
        self.assertEqual(
            self.st.daily("s1", "2026-12-01", "2026-12-07"),
            {"2026-12-01": {"views": 3, "visitors": 2}, "2026-12-02": {"views": 1, "visitors": 1}},
        )
        self.assertEqual(self.st.totals("s1", "2026-12-01", "2026-12-07"), {"views": 4, "visitors": 3})
        self.assertEqual(self.st.totals("s1", "2026-12-02", "2026-12-02"), {"views": 1, "visitors": 1})
        self.assertEqual(self.st.totals("s1", "2025-01-01", "2025-01-02"), {"views": 0, "visitors": 0})
        self.assertEqual(self.st.sites(), ["s1", "s2"])

    def test_top_skips_empty_and_orders(self):
        for e in [
            E("2026-12-01", "/a", "1", referrer="google.com"),
            E("2026-12-01", "/a", "2", referrer="google.com"),
            E("2026-12-01", "/b", "3", referrer="bing.com"),
            E("2026-12-01", "/b", "3"),
            E("2026-12-01", "/c", "4"),
        ]:
            self.st.record(e)
        self.assertEqual(
            self.st.top("s1", "2026-12-01", "2026-12-01", "path"),
            [{"value": "/a", "views": 2, "visitors": 2}, {"value": "/b", "views": 2, "visitors": 1},
             {"value": "/c", "views": 1, "visitors": 1}],
        )
        self.assertEqual(
            self.st.top("s1", "2026-12-01", "2026-12-01", "referrer", limit=1),
            [{"value": "google.com", "views": 2, "visitors": 2}],
        )
        with self.assertRaises(ValueError):
            self.st.top("s1", "2026-12-01", "2026-12-01", "visitor")

    def test_salt_rotates_daily(self):
        s1 = self.st.salt_for_day("2026-12-01")
        self.assertEqual(self.st.salt_for_day("2026-12-01"), s1)
        s2 = self.st.salt_for_day("2026-12-02")
        self.assertNotEqual(s1, s2)
        self.assertGreaterEqual(len(s1), 32)

    def test_report_matches_golden_fixture(self):
        for e in FIXTURE_EVENTS:
            self.st.record(e)
        report = stats.build_report(self.st, "demo", end="2026-12-07", days=28)
        report["generated_at"] = None
        self.assertEqual(report, EXPECTED)


class JsonlBackendTest(BackendContract, unittest.TestCase):
    def make_storage(self):
        self.dir = tempfile.mkdtemp()
        return open_storage("jsonl:" + self.dir)

    def cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_rejects_traversal_site_ids(self):
        with self.assertRaises(ValueError):
            self.st.daily("../../etc", "2026-12-01", "2026-12-01")

    def test_tolerates_torn_lines(self):
        self.st.record(E("2026-12-01", "/", "a"))
        with open(os.path.join(self.dir, "events", "s1", "2026-12-01.jsonl"), "a") as f:
            f.write('{"site": "s1", "day"')
        self.assertEqual(self.st.totals("s1", "2026-12-01", "2026-12-01"), {"views": 1, "visitors": 1})


class SQLiteBackendTest(BackendContract, unittest.TestCase):
    def make_storage(self):
        self.dir = tempfile.mkdtemp()
        return open_storage(f"sqlite:///{self.dir}/a.db")

    def cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)


@unittest.skipUnless(PG_URL, "set FW_ANALYTICS_TEST_PG_URL to test PostgreSQL")
class PostgresBackendTest(BackendContract, unittest.TestCase):
    def make_storage(self):
        st = open_storage(PG_URL)
        st._exec("DELETE FROM events")
        st._exec("DELETE FROM salts")
        return st

    def cleanup(self):
        st = open_storage(PG_URL)
        st._exec("DROP TABLE IF EXISTS events")
        st._exec("DROP TABLE IF EXISTS salts")
        st.close()


class OpenStorageTest(unittest.TestCase):
    def test_urls(self):
        d = tempfile.mkdtemp()
        try:
            self.assertIsInstance(open_storage("jsonl:" + d), JsonlStorage)
            self.assertIsInstance(open_storage("json://" + d), JsonlStorage)
            with self.assertRaises(ValueError):
                open_storage("mysql://x")
            with self.assertRaises(ValueError):
                open_storage("")
        finally:
            shutil.rmtree(d)


class StatsTest(unittest.TestCase):
    def test_periods_and_change(self):
        d = tempfile.mkdtemp()
        try:
            st = JsonlStorage(d)
            st.record(E("2026-12-07", "/", "a"))
            st.record(E("2026-12-06", "/", "b"))
            st.record(E("2026-11-30", "/", "c"))  # previous 7-day period
            r = stats.build_report(st, "s1", end="2026-12-07", days=7)
            t7 = r["totals"]["7d"]
            self.assertEqual((t7["from"], t7["to"]), ("2026-12-01", "2026-12-07"))
            self.assertEqual(t7["previous"]["from"], "2026-11-24")
            self.assertEqual((t7["visitors"], t7["previous"]["visitors"]), (2, 1))
            self.assertEqual(t7["change"]["visitors"], 1.0)
            self.assertEqual(len(r["daily"]), 7)
            self.assertEqual(r["daily"][-1], {"date": "2026-12-07", "visitors": 1, "views": 1})
            empty = stats.build_report(st, "none", end="2026-12-07")
            self.assertIsNone(empty["totals"]["28d"]["change"]["views"])
            self.assertEqual(stats.clamp_days("999"), 366)
            self.assertEqual(stats.clamp_days("x"), 28)
            with self.assertRaises(ValueError):
                stats.build_report(st, "s1", end="not-a-date")
        finally:
            shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()
