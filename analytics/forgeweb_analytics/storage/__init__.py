"""Pluggable storage backends.

    open_storage("jsonl:./analytics-data")          option 2, local JSON store
    open_storage("postgresql://u:p@host/db")        option 3, remote database
    open_storage("sqlite:///analytics.db")          option 3 on SQLite

Option 1 (Cloudflare Worker + D1) runs at the edge, see analytics/cloudflare/.
ForgeWeb reads its numbers through the stats API (see forgeweb_analytics.client).
"""

from .base import DIMENSIONS, Storage
from .jsonl import JsonlStorage


def open_storage(url):
    if not url:
        raise ValueError("no storage URL configured")
    for prefix in ("jsonl:", "json:", "file:"):
        if url.startswith(prefix):
            path = url[len(prefix):]
            if path.startswith("//"):
                path = path[2:]
            return JsonlStorage(path or "analytics-data")
    if url.split(":", 1)[0].lower() in ("sqlite", "postgres", "postgresql"):
        from .sql import SQLStorage

        return SQLStorage(url)
    raise ValueError(f"unsupported storage URL: {url!r}")


__all__ = ["DIMENSIONS", "Storage", "JsonlStorage", "open_storage"]
