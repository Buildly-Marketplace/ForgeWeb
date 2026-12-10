-- ForgeWeb Analytics schema.
-- One portable schema for Cloudflare D1 (SQLite), SQLite and PostgreSQL.
-- Never add IP or user-agent columns: the visitor column is a daily-salted hash.

CREATE TABLE IF NOT EXISTS events (
    site         TEXT    NOT NULL,
    day          TEXT    NOT NULL,
    ts           BIGINT  NOT NULL,
    path         TEXT    NOT NULL,
    referrer     TEXT    NOT NULL DEFAULT '',
    utm_source   TEXT    NOT NULL DEFAULT '',
    utm_medium   TEXT    NOT NULL DEFAULT '',
    utm_campaign TEXT    NOT NULL DEFAULT '',
    device       TEXT    NOT NULL DEFAULT '',
    visitor      TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_site_day ON events (site, day);

-- Holds only the current UTC day's salt. Older salts are deleted as soon as a
-- new day starts, which makes earlier visitor hashes impossible to recompute.
CREATE TABLE IF NOT EXISTS salts (
    day  TEXT PRIMARY KEY,
    salt TEXT NOT NULL
);

-- Daily totals copied in from an analytics service a site used before (Cloudflare Web
-- Analytics, GA4, ...), so its history isn't lost. Reports use them only for days with no
-- events of their own, and take the larger source when several cover the same day.
CREATE TABLE IF NOT EXISTS imported_daily (
    site     TEXT    NOT NULL,
    day      TEXT    NOT NULL,
    source   TEXT    NOT NULL,
    views    INTEGER NOT NULL DEFAULT 0,
    visitors INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (site, day, source)
);
