// D1 implementation of the storage interface. The SQL is the same portable SQL as
// forgeweb_analytics/storage/sql.py, run against analytics/schema.sql.

import { COLUMNS, DIMENSIONS } from './core.js';

const Q_INSERT = `INSERT INTO events (${COLUMNS.join(', ')}) VALUES (${COLUMNS.map(() => '?').join(', ')})`;
const Q_DAILY =
  'SELECT day, COUNT(*) AS views, COUNT(DISTINCT visitor) AS visitors ' +
  'FROM events WHERE site = ? AND day >= ? AND day <= ? GROUP BY day ORDER BY day';
const Q_TOTALS =
  "SELECT COUNT(*) AS views, COUNT(DISTINCT day || ':' || visitor) AS visitors " +
  'FROM events WHERE site = ? AND day >= ? AND day <= ?';
// Imported days: the largest source per day, only where the site has no events of its own.
const Q_IMPORTED =
  'SELECT day, MAX(views) AS views, MAX(visitors) AS visitors FROM imported_daily ' +
  'WHERE site = ? AND day >= ? AND day <= ? ' +
  'AND day NOT IN (SELECT DISTINCT day FROM events WHERE site = ? AND day >= ? AND day <= ?) ' +
  'GROUP BY day ORDER BY day';
const Q_IMPORT =
  'INSERT INTO imported_daily (site, day, source, views, visitors) VALUES (?, ?, ?, ?, ?) ' +
  'ON CONFLICT (site, day, source) DO UPDATE SET views = excluded.views, visitors = excluded.visitors';
const qTop = (col) =>
  `SELECT ${col} AS val, COUNT(*) AS views, COUNT(DISTINCT day || ':' || visitor) AS visitors ` +
  `FROM events WHERE site = ? AND day >= ? AND day <= ? AND ${col} <> '' ` +
  `GROUP BY ${col} ORDER BY views DESC, visitors DESC, val ASC LIMIT ?`;

function randomSalt() {
  const b = new Uint8Array(32);
  crypto.getRandomValues(b);
  return [...b].map((x) => x.toString(16).padStart(2, '0')).join('');
}

export class D1Store {
  constructor(db) {
    this.db = db;
    this._salt = null; // per-isolate cache: { day, salt }
  }

  async record(ev) {
    await this.db.prepare(Q_INSERT).bind(...COLUMNS.map((c) => ev[c])).run();
  }

  async saltForDay(day) {
    if (this._salt && this._salt.day === day) return this._salt.salt;
    await this.db.batch([
      this.db.prepare('INSERT INTO salts (day, salt) VALUES (?, ?) ON CONFLICT (day) DO NOTHING').bind(day, randomSalt()),
      this.db.prepare('DELETE FROM salts WHERE day < ?').bind(day),
    ]);
    const row = await this.db.prepare('SELECT salt FROM salts WHERE day = ?').bind(day).first();
    this._salt = { day, salt: row.salt };
    return row.salt;
  }

  async imported(site, start, end) {
    const { results } = await this.db.prepare(Q_IMPORTED).bind(site, start, end, site, start, end).all();
    return results;
  }

  async daily(site, start, end) {
    const { results } = await this.db.prepare(Q_DAILY).bind(site, start, end).all();
    const out = {};
    for (const r of results) out[r.day] = { views: Number(r.views), visitors: Number(r.visitors) };
    for (const r of await this.imported(site, start, end)) {
      out[r.day] = { views: Number(r.views), visitors: Number(r.visitors) };
    }
    return out;
  }

  async totals(site, start, end) {
    const r = await this.db.prepare(Q_TOTALS).bind(site, start, end).first();
    let views = Number((r && r.views) || 0);
    let visitors = Number((r && r.visitors) || 0);
    for (const d of await this.imported(site, start, end)) {
      views += Number(d.views);
      visitors += Number(d.visitors);
    }
    return { views, visitors };
  }

  // rows: [{date, views, visitors}] from another analytics service (re-importing a day replaces it).
  async importDaily(site, source, rows) {
    const stmts = rows.map((r) =>
      this.db.prepare(Q_IMPORT).bind(site, r.date, source, Math.max(0, r.views | 0), Math.max(0, r.visitors | 0)),
    );
    if (stmts.length) await this.db.batch(stmts);
    return stmts.length;
  }

  async top(site, start, end, dimension, limit = 10) {
    const col = DIMENSIONS[dimension];
    if (!col) throw new RangeError(`unknown dimension: ${dimension}`);
    const { results } = await this.db.prepare(qTop(col)).bind(site, start, end, limit).all();
    return results.map((r) => ({ value: r.val, views: Number(r.views), visitors: Number(r.visitors) }));
  }

  async purge(today, retentionDays) {
    const stmts = [this.db.prepare('DELETE FROM salts WHERE day < ?').bind(today)];
    if (retentionDays > 0) {
      const d = new Date(today + 'T00:00:00Z');
      d.setUTCDate(d.getUTCDate() - retentionDays);
      stmts.push(this.db.prepare('DELETE FROM events WHERE day < ?').bind(d.toISOString().slice(0, 10)));
    }
    await this.db.batch(stmts);
  }
}
