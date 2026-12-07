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

  async daily(site, start, end) {
    const { results } = await this.db.prepare(Q_DAILY).bind(site, start, end).all();
    const out = {};
    for (const r of results) out[r.day] = { views: Number(r.views), visitors: Number(r.visitors) };
    return out;
  }

  async totals(site, start, end) {
    const r = await this.db.prepare(Q_TOTALS).bind(site, start, end).first();
    return { views: Number((r && r.views) || 0), visitors: Number((r && r.visitors) || 0) };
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
