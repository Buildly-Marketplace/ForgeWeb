"""Regenerate the golden fixtures shared by the Python and Worker tests.

    python tests/make_fixtures.py

events.json is deterministic sample traffic; expected_report.json is the stats API
response for it, computed with the JSON backend. Every backend must reproduce it.
"""

import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from forgeweb_analytics import sample, stats  # noqa: E402
from forgeweb_analytics.storage import JsonlStorage  # noqa: E402

END = "2026-12-07"


class ListStore:
    def __init__(self):
        self.rows = []

    def record(self, e):
        self.rows.append(e.to_dict())


def main():
    store = ListStore()
    sample.generate(store, site="demo", days=60, end=END, base_visitors=6, seed=11)
    with open(os.path.join(HERE, "fixtures", "events.json"), "w") as f:
        json.dump(store.rows, f, separators=(",", ":"))
    with tempfile.TemporaryDirectory() as d:
        js = JsonlStorage(d)
        from forgeweb_analytics.core import Event

        for r in store.rows:
            js.record(Event(**r))
        report = stats.build_report(js, "demo", end=END, days=28)
    report["generated_at"] = None
    with open(os.path.join(HERE, "fixtures", "expected_report.json"), "w") as f:
        json.dump(report, f, indent=1)
    print(f"{len(store.rows)} events")


if __name__ == "__main__":
    main()
