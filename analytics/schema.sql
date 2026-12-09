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
