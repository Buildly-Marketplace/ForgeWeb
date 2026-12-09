"""The storage interface every backend implements.

Backends store raw page-view events and answer a handful of aggregate queries.
All dates are UTC `YYYY-MM-DD` strings and ranges are inclusive.

Visitor counting: the visitor hash changes every day, so "visitors" over a range
is the number of distinct (day, visitor) pairs, i.e. the sum of daily unique
visitors. That is the honest number a daily-salted, cookieless design can give.
"""

import secrets
from abc import ABC, abstractmethod

# Dimensions that `top()` may group by, mapped to the event field.
DIMENSIONS = {
    "path": "path",
    "referrer": "referrer",
    "source": "utm_source",
    "medium": "utm_medium",
    "campaign": "utm_campaign",
    "device": "device",
}


def new_salt():
    return secrets.token_hex(32)


class Storage(ABC):
    """Abstract storage backend."""

    @abstractmethod
    def record(self, event):
        """Persist one `core.Event`."""

    @abstractmethod
    def salt_for_day(self, day):
        """Return the salt for `day`, creating it if needed, and drop salts of earlier days."""

    @abstractmethod
    def daily(self, site, start, end):
        """Return {day: {"views": int, "visitors": int}} for days with data in [start, end]."""

    @abstractmethod
    def totals(self, site, start, end):
        """Return {"views": int, "visitors": int} for [start, end]."""

    @abstractmethod
    def top(self, site, start, end, dimension, limit=10):
        """Return [{"value": str, "views": int, "visitors": int}] ordered by views desc.

        Empty values (direct traffic, no utm tag, unknown device) are left out.
        """

    @abstractmethod
    def sites(self):
        """Return the sorted list of site ids that have any events."""

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def check_dimension(dimension):
    if dimension not in DIMENSIONS:
        raise ValueError(f"unknown dimension: {dimension}")
    return DIMENSIONS[dimension]
