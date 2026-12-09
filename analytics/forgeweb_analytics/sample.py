"""Deterministic sample traffic, for demos, the admin view and tests."""

import hashlib
import random
from datetime import date, datetime, timedelta, timezone

from .core import Event

PAGES = [
    ("/", 40), ("/about/", 10), ("/pricing/", 9), ("/blog/", 8), ("/blog/first-party-analytics/", 7),
    ("/contact/", 5), ("/docs/", 6), ("/blog/static-sites/", 4), ("/careers/", 2),
]
REFERRERS = [("", 45), ("google.com", 25), ("news.ycombinator.com", 6), ("linkedin.com", 8),
             ("duckduckgo.com", 5), ("github.com", 6), ("bing.com", 3), ("reddit.com", 2)]
SOURCES = [("", 80), ("newsletter", 10), ("linkedin", 6), ("youtube", 4)]
CAMPAIGNS = {"newsletter": "december-update", "linkedin": "launch", "youtube": "livestream"}
DEVICES = [("desktop", 55), ("mobile", 38), ("tablet", 7)]


def _pick(rng, weighted):
    return rng.choices([v for v, _ in weighted], weights=[w for _, w in weighted])[0]


def generate(storage, site="demo", days=60, end=None, base_visitors=40, seed=7):
    """Write `days` days of plausible traffic ending on `end` (default: today UTC). Returns views written."""
    rng = random.Random(f"{seed}:{site}")
    end_d = date.fromisoformat(end) if end else datetime.now(timezone.utc).date()
    written = 0
    for i in range(days - 1, -1, -1):
        d = end_d - timedelta(days=i)
        weekday_factor = 0.6 if d.weekday() >= 5 else 1.0
        growth = 1 + (days - i) / (days * 2)  # gentle upward trend
        visitors = max(1, int(rng.gauss(base_visitors * weekday_factor * growth, base_visitors * 0.15)))
        for v in range(visitors):
            visitor = hashlib.sha256(f"{site}{d}{v}{seed}".encode()).hexdigest()[:16]
            source = _pick(rng, SOURCES)
            ref = _pick(rng, REFERRERS) if not source else ""
            device = _pick(rng, DEVICES)
            for n in range(1 + int(rng.expovariate(0.9))):
                ts = datetime(d.year, d.month, d.day, rng.randrange(24), rng.randrange(60), tzinfo=timezone.utc)
                storage.record(
                    Event(
                        site=site,
                        day=d.isoformat(),
                        ts=int(ts.timestamp()),
                        path=_pick(rng, PAGES),
                        referrer=ref if n == 0 else "",
                        utm_source=source if n == 0 else "",
                        utm_medium=("email" if source == "newsletter" else "social") if source and n == 0 else "",
                        utm_campaign=CAMPAIGNS.get(source, "") if n == 0 else "",
                        device=device,
                        visitor=visitor,
                    )
                )
                written += 1
    return written
