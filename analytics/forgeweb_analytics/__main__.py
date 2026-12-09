"""Command line: python -m forgeweb_analytics <command>

    serve   [--config analytics.json] [--host 127.0.0.1] [--port 8790]
    seed    --storage jsonl:./analytics-data [--site demo] [--days 60]
    report  --storage URL --site ID [--days 28] [--end YYYY-MM-DD]
    token   print a new random stats token
    snippet --site ID --collector URL   print the beacon <script> tag
"""

import argparse
import json
import secrets
import sys

from . import sample, stats
from .config import load_config
from .server import serve
from .storage import open_storage


def main(argv=None):
    p = argparse.ArgumentParser(prog="forgeweb_analytics", description="ForgeWeb first-party analytics")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="run the self-hosted collector + stats API")
    s.add_argument("--config", default=None)
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8790)

    s = sub.add_parser("seed", help="write sample traffic")
    s.add_argument("--storage", required=True)
    s.add_argument("--site", default="demo")
    s.add_argument("--days", type=int, default=60)
    s.add_argument("--visitors", type=int, default=40)

    s = sub.add_parser("report", help="print a stats report as JSON")
    s.add_argument("--storage", required=True)
    s.add_argument("--site", required=True)
    s.add_argument("--days", type=int, default=28)
    s.add_argument("--end", default=None)

    sub.add_parser("token", help="print a new random stats token")

    s = sub.add_parser("snippet", help="print the beacon script tag")
    s.add_argument("--site", required=True)
    s.add_argument("--collector", required=True, help="collector URL ending in /collect")
    s.add_argument("--src", default="/assets/js/fw-analytics.min.js")

    a = p.parse_args(argv)
    if a.cmd == "serve":
        serve(load_config(a.config), a.host, a.port)
    elif a.cmd == "seed":
        with open_storage(a.storage) as st:
            n = sample.generate(st, site=a.site, days=a.days, base_visitors=a.visitors)
        print(f"wrote {n} sample page views for site '{a.site}' to {a.storage}")
    elif a.cmd == "report":
        with open_storage(a.storage) as st:
            json.dump(stats.build_report(st, a.site, end=a.end, days=a.days), sys.stdout, indent=2)
            print()
    elif a.cmd == "token":
        print(secrets.token_urlsafe(32))
    elif a.cmd == "snippet":
        print(f'<script defer src="{a.src}" data-site="{a.site}" data-collector="{a.collector}"></script>')
    return 0


if __name__ == "__main__":
    sys.exit(main())
