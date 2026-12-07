"""Option 3: a remote (or local) SQL database through a connection URL.

Supported URLs:

    postgresql://user:pass@host:5432/dbname   (needs psycopg 3 or psycopg2)
    postgres://...                             (same)
    sqlite:///absolute/or/relative/path.db     (stdlib; handy for tests and small installs)
    sqlite://:memory:

The schema (analytics/schema.sql) and every query here are plain, portable SQL that
also runs unchanged on Cloudflare D1, so the three backends report identical numbers.
"""

import os
import sqlite3
import threading
from urllib.parse import urlsplit

from ..core import COLUMNS
from .base import Storage, check_dimension, new_salt

SCHEMA_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "schema.sql")

# Queries are written with "?" placeholders and converted for drivers that use "%s".
Q_INSERT = f"INSERT INTO events ({', '.join(COLUMNS)}) VALUES ({', '.join('?' for _ in COLUMNS)})"
Q_SALT_INSERT = "INSERT INTO salts (day, salt) VALUES (?, ?) ON CONFLICT (day) DO NOTHING"
Q_SALT_SELECT = "SELECT salt FROM salts WHERE day = ?"
Q_SALT_PURGE = "DELETE FROM salts WHERE day < ?"
Q_DAILY = (
    "SELECT day, COUNT(*) AS views, COUNT(DISTINCT visitor) AS visitors "
    "FROM events WHERE site = ? AND day >= ? AND day <= ? GROUP BY day ORDER BY day"
)
Q_TOTALS = (
    "SELECT COUNT(*) AS views, COUNT(DISTINCT day || ':' || visitor) AS visitors "
    "FROM events WHERE site = ? AND day >= ? AND day <= ?"
)
Q_TOP = (
    "SELECT {col} AS val, COUNT(*) AS views, COUNT(DISTINCT day || ':' || visitor) AS visitors "
    "FROM events WHERE site = ? AND day >= ? AND day <= ? AND {col} <> '' "
    "GROUP BY {col} ORDER BY views DESC, visitors DESC, val ASC LIMIT ?"
)
Q_SITES = "SELECT DISTINCT site FROM events ORDER BY site"


def load_schema_statements():
    with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
        text = "\n".join(line for line in f if not line.strip().startswith("--"))
    return [s.strip() for s in text.split(";") if s.strip()]


def _connect(url):
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme == "sqlite":
        # sqlite:///rel/path.db -> "rel/path.db"; sqlite:////abs/path.db -> "/abs/path.db"
        path = url.split("://", 1)[1]
        path = path[1:] if path.startswith("/") else path
        path = path or ":memory:"
        conn = sqlite3.connect(path, check_same_thread=False)
        return conn, "qmark"
    if scheme in ("postgres", "postgresql"):
        try:
            import psycopg  # psycopg 3

            conn = psycopg.connect(url)
        except ImportError:
            try:
                import psycopg2
            except ImportError as exc:
                raise RuntimeError(
                    "PostgreSQL storage needs a driver: pip install 'psycopg[binary]' (or psycopg2-binary)"
                ) from exc
            conn = psycopg2.connect(url)
        return conn, "format"
    raise ValueError(f"unsupported database URL scheme: {scheme}")


class SQLStorage(Storage):
    def __init__(self, url):
        self.url = url
        self.conn, self.paramstyle = _connect(url)
        self._lock = threading.Lock()
        self._init_schema()

    def _q(self, sql):
        return sql.replace("?", "%s") if self.paramstyle == "format" else sql

    def _exec(self, sql, params=(), fetch=False):
        with self._lock:
            cur = self.conn.cursor()
            try:
                cur.execute(self._q(sql), params)
                rows = cur.fetchall() if fetch else None
                self.conn.commit()
                return rows
            except Exception:
                self.conn.rollback()
                raise
            finally:
                cur.close()

    def _init_schema(self):
        for stmt in load_schema_statements():
            self._exec(stmt)

    def record(self, event):
        d = event.to_dict()
        self._exec(Q_INSERT, tuple(d[c] for c in COLUMNS))

    def salt_for_day(self, day):
        self._exec(Q_SALT_INSERT, (day, new_salt()))
        self._exec(Q_SALT_PURGE, (day,))
        return self._exec(Q_SALT_SELECT, (day,), fetch=True)[0][0]

    def daily(self, site, start, end):
        rows = self._exec(Q_DAILY, (site, start, end), fetch=True)
        return {r[0]: {"views": int(r[1]), "visitors": int(r[2])} for r in rows}

    def totals(self, site, start, end):
        r = self._exec(Q_TOTALS, (site, start, end), fetch=True)[0]
        return {"views": int(r[0] or 0), "visitors": int(r[1] or 0)}

    def top(self, site, start, end, dimension, limit=10):
        col = check_dimension(dimension)  # whitelisted column name, safe to format in
        rows = self._exec(Q_TOP.format(col=col), (site, start, end, int(limit)), fetch=True)
        return [{"value": r[0], "views": int(r[1]), "visitors": int(r[2])} for r in rows]

    def sites(self):
        return [r[0] for r in self._exec(Q_SITES, fetch=True)]

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass
