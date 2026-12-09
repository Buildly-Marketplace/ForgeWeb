"""Option 2: local JSON store.

Layout under the root directory:

    events/<site>/<YYYY-MM-DD>.jsonl   one JSON object per page view
    salts.json                         {"day": "...", "salt": "..."} (today only)

Good for development and small self-hosted sites. Queries scan the day files in
the requested range, which is fine for thousands of views a day per site.
"""

import json
import os
import threading
from collections import defaultdict
from datetime import date, timedelta

from ..core import COLUMNS, SITE_ID_RE, Event
from .base import Storage, check_dimension, new_salt


def _days(start, end):
    d, last = date.fromisoformat(start), date.fromisoformat(end)
    while d <= last:
        yield d.isoformat()
        d += timedelta(days=1)


class JsonlStorage(Storage):
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.events_dir = os.path.join(self.root, "events")
        os.makedirs(self.events_dir, exist_ok=True)
        self._lock = threading.Lock()

    # -- writing ---------------------------------------------------------
    def _file(self, site, day):
        if not SITE_ID_RE.match(site or ""):
            raise ValueError("bad site id")
        return os.path.join(self.events_dir, site, f"{day}.jsonl")

    def record(self, event):
        path = self._file(event.site, event.day)
        line = json.dumps(event.to_dict(), separators=(",", ":")) + "\n"
        with self._lock:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(line)

    def salt_for_day(self, day):
        path = os.path.join(self.root, "salts.json")
        with self._lock:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if data.get("day") == day and data.get("salt"):
                    return data["salt"]
            except (OSError, ValueError):
                pass
            # New day (or first run): replace, which discards yesterday's salt.
            data = {"day": day, "salt": new_salt()}
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, path)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            return data["salt"]

    # -- reading ---------------------------------------------------------
    def _iter(self, site, start, end):
        for day in _days(start, end):
            path = self._file(site, day)
            if not os.path.exists(path):
                continue
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue  # a torn write; skip it
                    yield Event(**{k: row.get(k, "") for k in COLUMNS})

    def daily(self, site, start, end):
        views = defaultdict(int)
        visitors = defaultdict(set)
        for e in self._iter(site, start, end):
            views[e.day] += 1
            visitors[e.day].add(e.visitor)
        return {d: {"views": views[d], "visitors": len(visitors[d])} for d in views}

    def totals(self, site, start, end):
        views, visitors = 0, set()
        for e in self._iter(site, start, end):
            views += 1
            visitors.add((e.day, e.visitor))
        return {"views": views, "visitors": len(visitors)}

    def top(self, site, start, end, dimension, limit=10):
        field = check_dimension(dimension)
        views = defaultdict(int)
        visitors = defaultdict(set)
        for e in self._iter(site, start, end):
            value = getattr(e, field)
            if not value:
                continue
            views[value] += 1
            visitors[value].add((e.day, e.visitor))
        rows = [{"value": v, "views": views[v], "visitors": len(visitors[v])} for v in views]
        rows.sort(key=lambda r: (-r["views"], -r["visitors"], r["value"]))
        return rows[:limit]

    def sites(self):
        if not os.path.isdir(self.events_dir):
            return []
        return sorted(
            d for d in os.listdir(self.events_dir) if os.path.isdir(os.path.join(self.events_dir, d))
        )
