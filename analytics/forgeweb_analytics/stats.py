"""Turns storage aggregates into the stats API response.

The Cloudflare Worker (analytics/cloudflare/src/worker.js) builds exactly the same
shape; keep the two in step. See devdocs/ANALYTICS.md for the documented contract.
"""

from datetime import date, timedelta

from .core import utc_now

TOP_LISTS = (
    ("top_pages", "path", "path"),
    ("top_referrers", "referrer", "referrer"),
    ("top_sources", "source", "source"),
    ("top_campaigns", "campaign", "campaign"),
    ("devices", "device", "device"),
)
MAX_DAYS = 366


def day_range(end, days):
    """Inclusive (start, end) ISO dates for `days` days ending on `end`."""
    end_d = date.fromisoformat(end)
    return (end_d - timedelta(days=days - 1)).isoformat(), end_d.isoformat()


def _change(cur, prev):
    if not prev:
        return None
    return round((cur - prev) / prev, 4)


def period_totals(storage, site, end, days):
    start, end = day_range(end, days)
    prev_end = (date.fromisoformat(start) - timedelta(days=1)).isoformat()
    prev_start, prev_end = day_range(prev_end, days)
    cur = storage.totals(site, start, end)
    prev = storage.totals(site, prev_start, prev_end)
    return {
        "from": start,
        "to": end,
        "visitors": cur["visitors"],
        "views": cur["views"],
        "previous": {"from": prev_start, "to": prev_end, "visitors": prev["visitors"], "views": prev["views"]},
        "change": {
            "visitors": _change(cur["visitors"], prev["visitors"]),
            "views": _change(cur["views"], prev["views"]),
        },
    }


def clamp_days(days, default=28):
    try:
        days = int(days)
    except (TypeError, ValueError):
        return default
    return max(1, min(MAX_DAYS, days))


def today():
    return utc_now().strftime("%Y-%m-%d")


def build_report(storage, site, end=None, days=28, limit=10):
    end = end or today()
    days = clamp_days(days)
    limit = max(1, min(100, int(limit or 10)))
    start, end = day_range(end, days)

    by_day = storage.daily(site, start, end)
    daily = []
    d, last = date.fromisoformat(start), date.fromisoformat(end)
    while d <= last:
        key = d.isoformat()
        row = by_day.get(key, {"views": 0, "visitors": 0})
        daily.append({"date": key, "visitors": row["visitors"], "views": row["views"]})
        d += timedelta(days=1)

    report = {
        "site": site,
        "generated_at": utc_now().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "timezone": "UTC",
        "range": {"from": start, "to": end, "days": days},
        "totals": {
            "7d": period_totals(storage, site, end, 7),
            "28d": period_totals(storage, site, end, 28),
        },
        "daily": daily,
    }
    for key, dimension, label in TOP_LISTS:
        rows = storage.top(site, start, end, dimension, limit)
        report[key] = [{label: r["value"], "views": r["views"], "visitors": r["visitors"]} for r in rows]
    return report


def build_summary(storage, sites, end=None):
    """7-day and 28-day totals for many sites in one call (for fleet dashboards)."""
    end = end or today()
    out = []
    for site in sites:
        out.append(
            {
                "site": site,
                "7d": period_totals(storage, site, end, 7),
                "28d": period_totals(storage, site, end, 28),
            }
        )
    return {"generated_at": utc_now().strftime("%Y-%m-%dT%H:%M:%SZ"), "timezone": "UTC", "to": end, "sites": out}
