"""Separate SQLite file for edge data (never the trading database / ledger).

One generic table. Every row has:
  ts            exchange timestamp of the observation (ms)
  available_at  earliest moment the value could be KNOWN (ms) - queries with `as_of_ms`
                only ever return rows with available_at <= as_of_ms (no look-ahead).
Rules for available_at (conservative, documented assumptions):
  * period series (OI hist, long/short, taker volume): ts + period length, because Binance does not
    state whether `timestamp` marks the start or the end of the bucket; we assume the worse case.
  * point snapshots (open interest now, premium index, liquidation events): ts.
  * data collected LIVE additionally uses max(rule, fetched_at): we cannot have known it before we asked.
    Backfilled history (fetched_at=None) uses the rule only.
"""
import json
import os
import sqlite3
import threading

import config
from timestamp_utils import integer_vector


def _ms(value, name, *, positive=False):
    return int(integer_vector([value], name, positive=positive)[0])


def default_path():
    explicit = os.getenv("EDGE_DB_PATH")
    if explicit:
        return explicit
    return os.path.join(os.path.dirname(config.DB_PATH) or ".", "edge_data.db")


def _ensure_separate_from_trading_db(path):
    """Reject path aliases (including symlinks/hardlinks) to the paper ledger."""
    candidate = os.path.realpath(os.path.abspath(os.fspath(path)))
    trading = os.path.realpath(os.path.abspath(os.fspath(config.DB_PATH)))
    if candidate == trading:
        raise ValueError("EDGE_DB_PATH must be separate from the paper-trading database")
    try:
        if os.path.exists(candidate) and os.path.exists(trading) and os.path.samefile(candidate, trading):
            raise ValueError("EDGE_DB_PATH must not alias the paper-trading database")
    except OSError as exc:
        raise ValueError("cannot verify EDGE_DB_PATH isolation from the paper-trading database: %s" % exc) from exc


def make_row(kind, symbol, ts, payload, period="", lag_ms=0, uid="", fetched_at=None):
    ts = _ms(ts, "ts")
    lag_ms = _ms(lag_ms, "lag_ms")
    avail = _ms(ts + lag_ms, "available_at")
    if fetched_at is not None:
        avail = max(avail, _ms(fetched_at, "fetched_at"))
    return {"kind": kind, "symbol": symbol, "period": period or "", "ts": ts, "available_at": avail,
            "uid": str(uid), "payload": payload}


class EdgeStore:
    def __init__(self, path=None):
        self.path = path or default_path()
        _ensure_separate_from_trading_db(self.path)
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        self._lock = threading.Lock()
        db = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        self._db = db
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(
                "CREATE TABLE IF NOT EXISTS edge_series("
                "kind TEXT NOT NULL, symbol TEXT NOT NULL, period TEXT NOT NULL DEFAULT '', "
                "ts INTEGER NOT NULL, available_at INTEGER NOT NULL, uid TEXT NOT NULL DEFAULT '', "
                "payload TEXT NOT NULL, PRIMARY KEY(kind, symbol, period, ts, uid))")
            db.execute("CREATE INDEX IF NOT EXISTS idx_edge_avail ON edge_series(kind, symbol, period, available_at)")
            db.commit()
        except BaseException:
            # Constructor failures must not leak a live SQLite handle.
            try:
                db.close()
            except Exception:
                pass
            raise

    def insert_rows(self, rows):
        """Idempotent (duplicates ignored). Returns the number of NEW rows."""
        data = [(r["kind"], r["symbol"], r["period"], r["ts"], r["available_at"], r["uid"],
                 json.dumps(r["payload"], separators=(",", ":"), sort_keys=True)) for r in rows]
        if not data:
            return 0
        with self._lock:
            before = self._db.total_changes
            try:
                self._db.executemany("INSERT OR IGNORE INTO edge_series VALUES (?,?,?,?,?,?,?)", data)
                self._db.commit()
            except BaseException:
                # executemany() may have inserted earlier rows before a later
                # statement fails. Never leave that partial batch pending for a
                # future call to commit accidentally.
                if self._db.in_transaction:
                    self._db.rollback()
                raise
            return self._db.total_changes - before

    def fetch(self, kind, symbol, period="", start_ms=None, end_ms=None, as_of_ms=None, limit=None):
        """Rows oldest-first. as_of_ms enforces point-in-time visibility; limit keeps the NEWEST rows."""
        sql = "SELECT ts, available_at, uid, payload FROM edge_series WHERE kind=? AND symbol=? AND period=?"
        args = [kind, symbol, period or ""]
        if start_ms is not None:
            start_ms = _ms(start_ms, "start_ms")
            sql += " AND ts>=?"; args.append(start_ms)
        if end_ms is not None:
            end_ms = _ms(end_ms, "end_ms")
            sql += " AND ts<=?"; args.append(end_ms)
        if start_ms is not None and end_ms is not None and end_ms < start_ms:
            raise ValueError("end_ms must be greater than or equal to start_ms")
        if as_of_ms is not None:
            sql += " AND available_at<=?"; args.append(_ms(as_of_ms, "as_of_ms"))
        sql += " ORDER BY ts DESC, uid DESC"
        if limit is not None:
            limit = _ms(limit, "limit")
            sql += " LIMIT ?"; args.append(limit)
        with self._lock:
            found = self._db.execute(sql, args).fetchall()
        return [{"ts": ts, "available_at": av, "uid": uid, **json.loads(p)} for ts, av, uid, p in reversed(found)]

    def count(self, kind=None):
        with self._lock:
            if kind:
                return self._db.execute("SELECT COUNT(*) FROM edge_series WHERE kind=?", (kind,)).fetchone()[0]
            return self._db.execute("SELECT COUNT(*) FROM edge_series").fetchone()[0]

    def close(self):
        with self._lock:
            self._db.close()
