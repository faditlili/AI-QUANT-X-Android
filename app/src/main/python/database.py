"""SQLite persistence for the VIRTUAL portfolio only.

Every money movement happens inside ONE `BEGIN IMMEDIATE` transaction and is mirrored in the
append-only `ledger` table, so cash can always be reconciled:  cash == initial_balance + sum(ledger).
The database is also the last line of defence for the risk limits: create_position() re-validates
every hard limit (accounting.check_portfolio_limits) inside the transaction, so no code path can
open a position that breaks them, even when two opens race.
"""
import json
import logging
import math
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import accounting
import config

log = logging.getLogger(__name__)


def utc_now():
    return datetime.now(timezone.utc).isoformat()


_NEW_COLUMNS = {
    "strategy": "TEXT", "initial_stop": "REAL", "initial_quantity": "REAL",
    "partial_pnl": "REAL DEFAULT 0", "initial_risk": "REAL", "mark_price": "REAL", "mark_time": "REAL",
    "scale_out_done": "INTEGER DEFAULT 0", "partial_gross": "REAL DEFAULT 0", "partial_fees": "REAL DEFAULT 0",
    "funding_paid": "REAL DEFAULT 0", "fees_total": "REAL", "leverage": "REAL DEFAULT 1",
    "liquidation_price": "REAL",
}


class Database:
    def __init__(self, db_path=None, initial_balance=None):
        self.path = str(db_path or config.DB_PATH)
        self.fallback_used = False
        if self.path != ":memory:":
            try:
                Path(self.path).parent.mkdir(parents=True, exist_ok=True)
                probe = Path(self.path).parent / ".write_test"
                probe.write_text("ok")
                probe.unlink()
            except OSError:
                fallback = Path("./data/ai_quant_x.db")
                log.warning("DB path %s not writable; using %s (NOT persistent on Railway).", self.path, fallback)
                fallback.parent.mkdir(parents=True, exist_ok=True)
                self.path = str(fallback)
                self.fallback_used = True
        self.lock = threading.RLock()
        # autocommit mode: transactions are managed explicitly in _tx()
        self.conn = sqlite3.connect(self.path, check_same_thread=False, timeout=20, isolation_level=None)
        self._closed = False
        try:
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.execute("PRAGMA foreign_keys=ON")
            self.conn.execute("PRAGMA busy_timeout=20000")
            self._schema()
            start = float(initial_balance or config.INITIAL_BALANCE)
            with self._tx():
                if not self.conn.execute("SELECT 1 FROM state WHERE key='initial_balance'").fetchone():
                    for k in ("initial_balance", "daily_baseline", "cash_balance"):
                        self.conn.execute("INSERT OR IGNORE INTO state(key,value) VALUES(?,?)", (k, str(start)))
                self._migrate_ledger()
        except BaseException:
            # __init__ has no returned Database instance for callers to close if setup fails.
            # Release the SQLite handle here while preserving the original initialization error.
            try:
                self.conn.close()
            except Exception:
                log.exception("Failed to close SQLite connection after initialization error")
            raise

    # ------------------------------------------------------------------ infrastructure
    @contextmanager
    def _tx(self):
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
                self.conn.execute("COMMIT")
            except BaseException:
                # A failed COMMIT can leave SQLite in a live transaction just like a
                # failed statement. Roll it back before allowing this connection to be reused.
                if self.conn.in_transaction:
                    try:
                        self.conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        log.exception("Failed to roll back SQLite write transaction")
                raise

    @contextmanager
    def _read_tx(self):
        """Give multi-query reports one consistent WAL snapshot across DB connections."""
        with self.lock:
            self.conn.execute("BEGIN")
            try:
                yield self.conn
                self.conn.execute("COMMIT")
            except BaseException:
                if self.conn.in_transaction:
                    try:
                        self.conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        log.exception("Failed to roll back SQLite read transaction")
                raise

    def _schema(self):
        with self.lock:
            try:
                self.conn.executescript("""
            BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS positions(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL, source TEXT NOT NULL,
                  side TEXT NOT NULL, quantity REAL NOT NULL, entry_price REAL NOT NULL,
                  stop_price REAL NOT NULL, target_price REAL NOT NULL, margin_used REAL NOT NULL,
                  risk_amount REAL NOT NULL, opening_fee REAL NOT NULL, status TEXT NOT NULL,
                  opened_at TEXT NOT NULL, closed_at TEXT, exit_price REAL, gross_pnl REAL,
                  net_pnl REAL, closing_fee REAL, exit_reason TEXT, metadata TEXT,
                  CHECK(source IN ('spot','futures')), CHECK(side IN ('LONG','SHORT'))
                );
                CREATE INDEX IF NOT EXISTS idx_positions_status ON positions(status);
                CREATE TABLE IF NOT EXISTS decisions(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, source TEXT, action TEXT,
                  score REAL, reason TEXT, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS equity_snapshots(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, equity REAL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS intel_log(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, symbol TEXT NOT NULL, source TEXT NOT NULL,
                  interval TEXT NOT NULL, candle_ts INTEGER, close REAL, data_quality TEXT, regime TEXT, volatility_state TEXT,
                  regime_strength REAL, vol_event TEXT, vol_direction TEXT, reversal_stage TEXT, reversal_direction TEXT,
                  evidence TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_intel_symbol ON intel_log(symbol, source, candle_ts);
                CREATE TABLE IF NOT EXISTS ledger(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, kind TEXT NOT NULL,
                  position_id INTEGER, amount REAL NOT NULL, cash_after REAL NOT NULL, note TEXT
                );
                CREATE TABLE IF NOT EXISTS funding_events(
                  position_id INTEGER NOT NULL, funding_time_ms INTEGER NOT NULL,
                  amount REAL NOT NULL, created_at TEXT NOT NULL,
                  PRIMARY KEY(position_id, funding_time_ms)
                );
                """)
                cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(positions)").fetchall()}
                for name, decl in _NEW_COLUMNS.items():
                    if name not in cols:
                        self.conn.execute(f"ALTER TABLE positions ADD COLUMN {name} {decl}")
                # Back-fill rows written by older versions (idempotent).
                self.conn.execute("UPDATE positions SET initial_quantity=quantity WHERE initial_quantity IS NULL")
                self.conn.execute("UPDATE positions SET initial_stop=stop_price WHERE initial_stop IS NULL")
                self.conn.execute("""UPDATE positions SET initial_risk=initial_quantity*ABS(entry_price-initial_stop)
                                     WHERE initial_risk IS NULL""")
                self.conn.execute("UPDATE positions SET partial_pnl=0 WHERE partial_pnl IS NULL")
                self.conn.execute("UPDATE positions SET partial_gross=0 WHERE partial_gross IS NULL")
                self.conn.execute("UPDATE positions SET partial_fees=0 WHERE partial_fees IS NULL")
                self.conn.execute("UPDATE positions SET funding_paid=0 WHERE funding_paid IS NULL")
                self.conn.execute("UPDATE positions SET scale_out_done=CASE WHEN quantity<initial_quantity THEN 1 ELSE 0 END WHERE scale_out_done IS NULL")
                # Legacy marks lived in the state table as 'mark:<id>'.
                for r in self.conn.execute("SELECT id, entry_price FROM positions WHERE mark_price IS NULL").fetchall():
                    legacy = self.conn.execute("SELECT value FROM state WHERE key=?", (f"mark:{r['id']}",)).fetchone()
                    try:
                        mark = float(legacy["value"]) if legacy else float(r["entry_price"])
                    except (TypeError, ValueError, OverflowError):
                        mark = float(r["entry_price"])
                    # Legacy state values predate mark validation. Never migrate a corrupt mark
                    # into the portfolio valuation path; use the validated entry price instead.
                    if not accounting.is_valid_price(mark):
                        mark = float(r["entry_price"])
                    self.conn.execute("UPDATE positions SET mark_price=? WHERE id=?", (mark, r["id"]))
                self.conn.execute("DELETE FROM state WHERE key LIKE 'mark:%'")

                self.conn.execute("COMMIT")
            except BaseException:
                if self.conn.in_transaction:
                    try:
                        self.conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        log.exception("Failed to roll back SQLite schema migration")
                raise

    def _migrate_ledger(self):
        """Databases created before the ledger existed: record the historic cash difference once."""
        if self.conn.execute("SELECT 1 FROM ledger LIMIT 1").fetchone():
            return
        cash = float(self._state(self.conn, "cash_balance", 0))
        initial = float(self._state(self.conn, "initial_balance", cash))
        if abs(cash - initial) > 1e-9:
            self.conn.execute("INSERT INTO ledger(created_at,kind,position_id,amount,cash_after,note) VALUES(?,?,?,?,?,?)",
                              (utc_now(), "MIGRATION", None, cash - initial, cash,
                               "cash movements before the ledger existed"))

    @staticmethod
    def _state(conn, key, default=None):
        r = conn.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default

    @staticmethod
    def _put_state(conn, key, value):
        conn.execute("INSERT INTO state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, str(value)))

    def _cash_move(self, conn, delta, kind, pid=None, note=None):
        cash = float(self._state(conn, "cash_balance", 0)) + delta
        if not math.isfinite(cash):
            raise ValueError("Non-finite cash balance")
        self._put_state(conn, "cash_balance", repr(cash))
        conn.execute("INSERT INTO ledger(created_at,kind,position_id,amount,cash_after,note) VALUES(?,?,?,?,?,?)",
                     (utc_now(), kind, pid, delta, cash, note))
        return cash

    @staticmethod
    def _equity_of(cash, rows):
        margin = sum(float(r["margin_used"]) for r in rows)
        unreal = 0.0
        for r in rows:
            mark = r["mark_price"] if r["mark_price"] else r["entry_price"]
            unreal += accounting.gross_pnl(r["side"], r["entry_price"], float(mark), r["quantity"])
        return cash + margin + unreal, margin, unreal

    # ------------------------------------------------------------------ key/value state
    def get_state(self, key, default=None):
        with self.lock:
            return self._state(self.conn, key, default)

    def set_state(self, key, value):
        with self.lock:
            self._put_state(self.conn, key, value)

    def delete_state(self, key):
        """Remove a state key entirely (distinct from set_state(key, None), which would store the literal
        string "None" — a truthy value that callers checking `if db.get_state(...):` would misread as set)."""
        with self.lock:
            self.conn.execute("DELETE FROM state WHERE key=?", (key,))

    def refresh_daily_baseline(self):
        today = datetime.now(timezone.utc).date().isoformat()
        with self._tx() as c:
            if self._state(c, "daily_baseline_date") != today:
                cash = float(self._state(c, "cash_balance", config.INITIAL_BALANCE))
                rows = c.execute("SELECT * FROM positions WHERE status='OPEN'").fetchall()
                self._put_state(c, "daily_baseline", repr(self._equity_of(cash, rows)[0]))
                self._put_state(c, "daily_baseline_date", today)
            return float(self._state(c, "daily_baseline", config.INITIAL_BALANCE))

    def get_peak_equity(self):
        # Read the equity inputs and advance the high-water mark in one write
        # transaction. A read-then-set across separate calls can overwrite a
        # newer peak when another Database instance updates the portfolio.
        with self._tx() as c:
            cash = float(self._state(c, "cash_balance", self._state(c, "initial_balance", config.INITIAL_BALANCE)))
            rows = c.execute("SELECT * FROM positions WHERE status='OPEN'").fetchall()
            equity = self._equity_of(cash, rows)[0]
            previous = float(self._state(c, "peak_equity", equity))
            peak = max(previous, equity)
            self._put_state(c, "peak_equity", repr(peak))
            return peak

    def reset_peak(self, equity=None):
        """Reset the high-water mark atomically for compatibility with older callers.

        When equity is omitted, read cash and open positions under the same write
        transaction that stores the new peak. Explicit values are validated before
        they can poison drawdown calculations with NaN or infinity.
        """
        if equity is not None and not accounting.is_valid_number(equity):
            raise ValueError("Invalid peak equity")
        with self._tx() as c:
            if equity is None:
                cash = float(self._state(c, "cash_balance", self._state(c, "initial_balance", config.INITIAL_BALANCE)))
                rows = c.execute("SELECT * FROM positions WHERE status='OPEN'").fetchall()
                eq = self._equity_of(cash, rows)[0]
            else:
                eq = float(equity)
            if not math.isfinite(eq):
                raise ValueError("Invalid peak equity")
            self._put_state(c, "peak_equity", repr(eq))
            return eq

    def _check_drawdown_protection_in_transaction(self, c, max_drawdown_pct, pause_seconds, current_time, equity=None):
        """Evaluate/update drawdown state using a caller-owned write transaction."""
        if equity is None:
            cash = float(self._state(c, "cash_balance", self._state(c, "initial_balance", config.INITIAL_BALANCE)))
            rows = c.execute("SELECT * FROM positions WHERE status='OPEN'").fetchall()
            equity = self._equity_of(cash, rows)[0]

        until = float(self._state(c, "dd_block_until", "0"))
        if until > 0:
            if current_time < until:
                return True, "Maximum drawdown pause"
            # Cooldown expired: reset the high-water mark and clear the pause atomically.
            self._put_state(c, "peak_equity", repr(equity))
            self._put_state(c, "dd_block_until", "0")
            return False, ""

        peak = max(float(self._state(c, "peak_equity", equity)), equity)
        self._put_state(c, "peak_equity", repr(peak))
        if peak > 0 and (peak - equity) / peak * 100 >= max_drawdown_pct:
            self._put_state(c, "dd_block_until", repr(current_time + pause_seconds))
            return True, "Maximum drawdown reached"
        return False, ""

    def check_drawdown_protection(self, max_drawdown_pct, pause_seconds, now=None):
        """Evaluate and update drawdown protection from one consistent SQLite snapshot."""
        try:
            limit = float(max_drawdown_pct)
            pause = float(pause_seconds)
            current_time = time.time() if now is None else float(now)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Invalid drawdown protection parameters") from exc
        if not (math.isfinite(limit) and 0 < limit <= 100
                and math.isfinite(pause) and pause > 0
                and math.isfinite(current_time) and current_time >= 0):
            raise ValueError("Invalid drawdown protection parameters")

        with self._tx() as c:
            return self._check_drawdown_protection_in_transaction(c, limit, pause, current_time)

    # ------------------------------------------------------------------ reads
    def get_portfolio(self):
        with self._read_tx() as c:
            cash = float(self._state(c, "cash_balance", self._state(c, "initial_balance", config.INITIAL_BALANCE)))
            rows = c.execute("SELECT * FROM positions WHERE status='OPEN'").fetchall()
            realized = float(self._state(c, "realized_pnl", 0))
        equity, margin, unreal = self._equity_of(cash, rows)
        return {"cash_balance": cash, "open_margin": margin, "unrealized_pnl": unreal, "realized_pnl": realized,
                "equity": equity, "open_count": len(rows),
                "open_risk": accounting.total_open_risk([dict(r) for r in rows])}

    def get_open_positions(self):
        with self.lock:
            rows = self.conn.execute("SELECT * FROM positions WHERE status='OPEN' ORDER BY opened_at, id").fetchall()
        return [dict(r) for r in rows]

    def get_position(self, pid):
        with self.lock:
            r = self.conn.execute("SELECT * FROM positions WHERE id=?", (pid,)).fetchone()
        return dict(r) if r else None

    def get_recent_trades(self, limit=50):
        with self.lock:
            rows = self.conn.execute("SELECT * FROM positions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def get_closed_trades(self, limit=5000):
        with self.lock:
            rows = self.conn.execute("SELECT * FROM positions WHERE status='CLOSED' ORDER BY closed_at DESC, id DESC LIMIT ?",
                                     (limit,)).fetchall()
        return [dict(r) for r in rows]

    def get_recent_decisions(self, limit=50):
        with self.lock:
            rows = self.conn.execute("SELECT * FROM decisions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def equity_history(self, limit=2000):
        with self.lock:
            rows = self.conn.execute("SELECT equity, created_at FROM equity_snapshots ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in reversed(rows)]

    def get_ledger(self, limit=200):
        with self.lock:
            rows = self.conn.execute("SELECT * FROM ledger ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ writes: open / stop / mark
    def create_position(self, data):
        """Open a position atomically. Raises ValueError if ANY hard limit would be broken."""
        for k in ("quantity", "entry_price", "stop_price", "target_price", "margin_used"):
            if isinstance(data[k], bool) or not accounting.is_valid_price(float(data[k])):
                raise ValueError(f"Invalid {k}")
        if isinstance(data["opening_fee"], bool):
            raise ValueError("Invalid opening_fee")
        if not accounting.is_valid_number(float(data["opening_fee"])) or float(data["opening_fee"]) < 0:
            raise ValueError("Invalid opening_fee")
        side, entry, stop = data["side"], float(data["entry_price"]), float(data["stop_price"])
        target = float(data["target_price"])
        sign = accounting.side_sign(side)
        if sign * (entry - stop) <= 0:
            raise ValueError("Stop is on the wrong side of entry")
        if sign * (target - entry) <= 0:
            raise ValueError("Target is on the wrong side of entry")
        raw_initial_stop = data.get("initial_stop")
        if isinstance(raw_initial_stop, bool):
            raise ValueError("Invalid initial_stop")
        try:
            initial_stop = stop if raw_initial_stop is None else float(raw_initial_stop)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("Invalid initial_stop") from None
        if not accounting.is_valid_price(initial_stop) or sign * (entry - initial_stop) <= 0:
            raise ValueError("Invalid initial_stop")
        expected_initial_risk = float(data["quantity"]) * abs(entry - initial_stop)
        supplied_initial_risk = data.get("initial_risk")
        if isinstance(supplied_initial_risk, bool):
            raise ValueError("Invalid initial_risk")
        if supplied_initial_risk is not None:
            try:
                supplied_initial_risk = float(supplied_initial_risk)
            except (TypeError, ValueError, OverflowError):
                raise ValueError("Invalid initial_risk") from None
            if (not accounting.is_valid_number(supplied_initial_risk) or supplied_initial_risk <= 0
                    or not math.isclose(supplied_initial_risk, expected_initial_risk, rel_tol=1e-9, abs_tol=1e-9)):
                raise ValueError("Invalid initial_risk")

        # Validate collateral metadata at the persistence boundary, not only in RiskManager.
        source = data.get("source")
        if source not in ("spot", "futures"):
            raise ValueError("Invalid source")
        raw_leverage = data.get("leverage", 1.0)
        if raw_leverage is None:
            raw_leverage = 1.0
        if (not accounting.is_valid_number(raw_leverage)
                or raw_leverage < 1.0 or raw_leverage > 20.0):
            raise ValueError("Invalid leverage")
        leverage = float(raw_leverage)
        if source == "spot" and leverage != 1.0:
            raise ValueError("Invalid leverage")
        quantity = float(data["quantity"])
        expected_margin = quantity * entry / leverage
        supplied_margin = float(data["margin_used"])
        if not math.isclose(supplied_margin, expected_margin, rel_tol=1e-8, abs_tol=1e-8):
            raise ValueError("Invalid margin_used")
        raw_liquidation_price = data.get("liquidation_price")
        if source == "futures":
            expected_liquidation_price = accounting.liquidation_price(side, entry, leverage)
            if raw_liquidation_price is not None:
                if (not accounting.is_valid_price(raw_liquidation_price)
                        or not math.isclose(float(raw_liquidation_price), expected_liquidation_price,
                                            rel_tol=1e-8, abs_tol=1e-8)):
                    raise ValueError("Invalid liquidation_price")
            liquidation_price = expected_liquidation_price
            if sign * (stop - liquidation_price) <= 0:
                raise ValueError("Stop lies beyond the liquidation price")
        else:
            if raw_liquidation_price is not None:
                raise ValueError("Invalid liquidation_price")
            liquidation_price = None

        if not isinstance(data, dict) or not accounting.is_valid_symbol(data.get("symbol")):
            raise ValueError("Invalid symbol")

        with self._tx() as c:
            cash = float(self._state(c, "cash_balance", config.INITIAL_BALANCE))
            rows = c.execute("SELECT * FROM positions WHERE status='OPEN'").fetchall()
            equity, _, _ = self._equity_of(cash, rows)
            # The risk-manager preflight is advisory: another scanner or database
            # connection can trigger drawdown protection before this insert commits.
            # Enforce the persisted drawdown gate again under this same write lock.
            blocked, why = self._check_drawdown_protection_in_transaction(
                c, config.MAX_DRAWDOWN_PCT, config.DRAWDOWN_PAUSE_SECONDS, time.time(), equity=equity)
            if blocked:
                # Persist the protection state even though this admission is rejected.
                # Commit only the drawdown/cooldown update, then raise outside the
                # transaction's rollback path. BEGIN IMMEDIATE still serializes this
                # decision against competing writers.
                c.execute("COMMIT")
                raise ValueError(why)
            positions = [dict(r) for r in rows]
            # Never trust a caller-supplied risk number: require it to be finite, then
            # recompute and keep the larger. max(NaN, true_risk) is NaN in Python and
            # would make the downstream `>` risk-cap comparison false.
            if isinstance(data.get("risk_amount"), bool):
                raise ValueError("Invalid risk_amount")
            try:
                supplied_risk = float(data["risk_amount"])
            except (KeyError, TypeError, ValueError, OverflowError):
                raise ValueError("Invalid risk_amount")
            if not accounting.is_valid_number(supplied_risk) or supplied_risk < 0:
                raise ValueError("Invalid risk_amount")
            true_risk = accounting.stop_risk(side, entry, stop, float(data["quantity"]), data["source"],
                                             entry_fee=float(data["opening_fee"]))
            risk = max(supplied_risk, true_risk)
            today = datetime.now(timezone.utc).date().isoformat()
            if self._state(c, "daily_baseline_date") != today:
                self._put_state(c, "daily_baseline", repr(equity))
                self._put_state(c, "daily_baseline_date", today)
            baseline = float(self._state(c, "daily_baseline", equity))
            cand = {"symbol": data["symbol"], "source": data["source"], "side": side,
                    "margin_used": float(data["margin_used"]), "opening_fee": float(data["opening_fee"]), "risk_amount": risk}
            ok, why = accounting.check_portfolio_limits(
                equity=equity, cash=cash, positions=positions, cand=cand, daily_change=equity - baseline,
                daily_limit=baseline * config.DAILY_LOSS_LIMIT_PCT / 100.0)
            if not ok:
                raise ValueError(why)
            # the entry fee is paid the moment the position opens (already out of equity), so the stored
            # open risk excludes it; only the admission check above counted it
            stored_risk = accounting.stop_risk(side, entry, stop, quantity, source)
            cur = c.execute("""INSERT INTO positions
                (symbol,source,side,quantity,initial_quantity,entry_price,stop_price,target_price,margin_used,
                 risk_amount,initial_risk,opening_fee,status,opened_at,metadata,strategy,initial_stop,
                 mark_price,mark_time,leverage,liquidation_price)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'OPEN',?,?,?,?,?,?,?,?)""",
                (data["symbol"], data["source"], side, data["quantity"], data["quantity"], entry, stop,
                 data["target_price"], data["margin_used"], stored_risk,
                 expected_initial_risk, data["opening_fee"],
                 utc_now(), json.dumps(data.get("metadata", {})), data.get("strategy"),
                 initial_stop, entry, time.time(),
                 leverage, liquidation_price))
            pid = cur.lastrowid
            self._cash_move(c, -(float(data["margin_used"]) + float(data["opening_fee"])), "OPEN", pid,
                            f"{data['source']} {data['symbol']} {side}")
        return self.get_position(pid)

    def update_stop(self, pid, stop, allow_loosen=False):
        """Move the stop without allowing it to cross the position's liquidation boundary."""
        if isinstance(stop, bool):
            raise ValueError("Invalid stop")
        try:
            stop = float(stop)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("Invalid stop") from None
        if not accounting.is_valid_price(stop):
            raise ValueError("Invalid stop")
        with self._tx() as c:
            row = c.execute("SELECT * FROM positions WHERE id=? AND status='OPEN'", (pid,)).fetchone()
            if not row:
                return False
            sign = accounting.side_sign(row["side"])
            if not allow_loosen and sign * (stop - row["stop_price"]) < -1e-12:
                return False
            liquidation = row["liquidation_price"]
            if liquidation is not None and sign * (stop - liquidation) <= 0:
                raise ValueError("Stop lies beyond the liquidation price")
            risk = accounting.stop_risk(row["side"], row["entry_price"], stop, row["quantity"], row["source"])
            c.execute("UPDATE positions SET stop_price=?, risk_amount=? WHERE id=?", (stop, risk, pid))
        return True

    def mark_position(self, pid, price):
        if isinstance(price, bool):
            return False
        try:
            price = float(price)
        except (TypeError, ValueError, OverflowError):
            return False
        if not accounting.is_valid_price(price):
            return False
        with self.lock:
            cursor = self.conn.execute(
                "UPDATE positions SET mark_price=?, mark_time=? WHERE id=? AND status='OPEN'",
                (price, time.time(), pid))
            return cursor.rowcount == 1

    # ------------------------------------------------------------------ writes: partial / full close / funding
    def partial_close(self, pid, exit_price, close_qty, reason, fee=None, *, fee_rate=None):
        if not accounting.is_valid_number(close_qty):
            raise ValueError("Invalid partial close quantity")
        if fee_rate is not None:
            if fee is not None:
                raise ValueError("Provide partial close fee or fee_rate, not both")
            if isinstance(fee_rate, bool) or not accounting.is_valid_number(fee_rate) or fee_rate < 0:
                raise ValueError("Invalid partial close fee rate")
        elif isinstance(fee, bool) or not accounting.is_valid_number(fee) or fee < 0:
            raise ValueError("Invalid partial close fee")
        with self._tx() as c:
            row = c.execute("SELECT * FROM positions WHERE id=? AND status='OPEN'", (pid,)).fetchone()
            if not row or close_qty <= 0 or close_qty >= row["quantity"] or not accounting.is_valid_price(exit_price):
                return None
            if str(reason).startswith("SCALE_OUT") and row["scale_out_done"]:
                return None
            if fee_rate is not None:
                fee = float(exit_price) * float(close_qty) * float(fee_rate)
                if not accounting.is_valid_number(fee):
                    raise ValueError("Invalid computed partial close fee")
            sign = accounting.side_sign(row["side"])
            frac = close_qty / row["quantity"]
            gross = (exit_price - row["entry_price"]) * close_qty * sign
            open_fee_part = row["opening_fee"] * frac
            margin_part = row["margin_used"] * frac
            net = gross - fee - open_fee_part
            self._cash_move(c, margin_part + gross - fee, "PARTIAL_CLOSE", pid, reason)
            self._put_state(c, "realized_pnl", repr(float(self._state(c, "realized_pnl", 0)) + net))
            try:
                meta = json.loads(row["metadata"] or "{}")
            except (TypeError, ValueError):
                meta = {}
            meta["partial_close_reason"] = reason
            new_qty = row["quantity"] - close_qty
            new_risk = accounting.stop_risk(row["side"], row["entry_price"], row["stop_price"], new_qty, row["source"])
            c.execute("""UPDATE positions SET quantity=?, margin_used=?, risk_amount=?, opening_fee=?,
                         partial_pnl=COALESCE(partial_pnl,0)+?, partial_gross=COALESCE(partial_gross,0)+?,
                         partial_fees=COALESCE(partial_fees,0)+?, scale_out_done=1, metadata=? WHERE id=?""",
                      (new_qty, row["margin_used"] - margin_part, new_risk, row["opening_fee"] - open_fee_part,
                       net, gross, fee + open_fee_part, json.dumps(meta), pid))
        return self.get_position(pid)

    def close_position(self, pid, exit_price, reason, closing_fee=None, *, fee_rate=None):
        if fee_rate is not None:
            if closing_fee is not None:
                raise ValueError("Provide closing_fee or fee_rate, not both")
            if isinstance(fee_rate, bool) or not accounting.is_valid_number(fee_rate) or fee_rate < 0:
                raise ValueError("Invalid closing_fee_rate")
        elif isinstance(closing_fee, bool) or not accounting.is_valid_number(closing_fee) or closing_fee < 0:
            raise ValueError("Invalid closing_fee")
        if not accounting.is_valid_price(exit_price):
            raise ValueError("Invalid exit price")
        with self._tx() as c:
            row = c.execute("SELECT * FROM positions WHERE id=? AND status='OPEN'", (pid,)).fetchone()
            if not row:
                return None
            # When a rate is supplied, calculate the fee from the quantity read under
            # BEGIN IMMEDIATE. This avoids charging a stale pre-partial-close quantity
            # when another Database connection updates the same position concurrently.
            if fee_rate is not None:
                closing_fee = exit_price * float(row["quantity"]) * float(fee_rate)
                if not accounting.is_valid_number(closing_fee):
                    raise ValueError("Invalid computed closing_fee")
            sign = accounting.side_sign(row["side"])
            gross = (exit_price - row["entry_price"]) * row["quantity"] * sign
            rest_net = gross - row["opening_fee"] - closing_fee
            gross_total = gross + float(row["partial_gross"] or 0)
            fees_total = float(row["partial_fees"] or 0) + row["opening_fee"] + closing_fee
            funding = float(row["funding_paid"] or 0)
            net_total = gross_total - fees_total - funding
            self._cash_move(c, row["margin_used"] + gross - closing_fee, "CLOSE", pid, reason)
            self._put_state(c, "realized_pnl", repr(float(self._state(c, "realized_pnl", 0)) + rest_net))
            c.execute("""UPDATE positions SET status='CLOSED', closed_at=?, exit_price=?, gross_pnl=?, net_pnl=?,
                         closing_fee=?, fees_total=?, exit_reason=?, risk_amount=0 WHERE id=?""",
                      (utc_now(), exit_price, gross_total, net_total, closing_fee, fees_total, reason, pid))
        return self.get_position(pid)

    def apply_funding(self, pid, amount=None, note=None, event_time_ms=None, *, funding_rate=None, mark_price=None):
        """Settle funding atomically.

        Pass either a precomputed amount (legacy/internal callers) or funding_rate.
        With funding_rate, notional is derived from the position row read under
        BEGIN IMMEDIATE, preventing stale-quantity funding after a concurrent scale-out.
        Optional event_time_ms makes exchange events restart-safe and idempotent.

        The event key, cash ledger movement, position funding total, and last-settled cursor are committed
        in the same SQLite transaction. Replaying an event after a crash therefore cannot charge it twice.
        """
        if funding_rate is not None:
            if amount is not None or isinstance(funding_rate, bool) or not accounting.is_valid_number(funding_rate):
                raise ValueError("Invalid funding rate")
            if mark_price is not None and not accounting.is_valid_price(mark_price):
                raise ValueError("Invalid funding mark price")
            funding_rate = float(funding_rate)
            mark_price = float(mark_price) if mark_price is not None else None
        else:
            if amount is None or isinstance(amount, bool):
                raise ValueError("Invalid funding amount")
            amount = float(amount)
            if not math.isfinite(amount):
                raise ValueError("Invalid funding amount")
            if mark_price is not None:
                raise ValueError("Funding mark price requires funding_rate")
        if event_time_ms is not None:
            if isinstance(event_time_ms, bool):
                raise ValueError("Invalid funding event timestamp")
            try:
                numeric_time = float(event_time_ms)
                event_time_ms = int(numeric_time)
            except (TypeError, ValueError, OverflowError):
                raise ValueError("Invalid funding event timestamp")
            # Preserve the exact millisecond key: truncating a fractional timestamp
            # could collide with another event and suppress its settlement as a duplicate.
            if (not math.isfinite(numeric_time) or numeric_time != event_time_ms
                    or event_time_ms <= 0 or event_time_ms > 2**63 - 1):
                raise ValueError("Invalid funding event timestamp")
        applied = False
        with self._tx() as c:
            row = c.execute("SELECT * FROM positions WHERE id=? AND status='OPEN'", (pid,)).fetchone()
            # Funding is a futures-only cash flow. Enforce this at the persistence
            # boundary as well as in PaperTrader so direct callers cannot settle it
            # against a spot position.
            if not row or row["source"] != "futures":
                return None
            if funding_rate is not None:
                mark = mark_price if mark_price is not None else (row["mark_price"] or row["entry_price"])
                if not accounting.is_valid_price(mark):
                    raise ValueError("Invalid funding mark price")
                amount = accounting.funding_payment(
                    row["side"], row["quantity"] * float(mark), funding_rate)
            if event_time_ms is not None:
                key = f"funding_last:{pid}"
                try:
                    last = int(float(self._state(c, key, "0")))
                except (TypeError, ValueError, OverflowError):
                    last = 0
                if event_time_ms <= last:
                    return None
                inserted = c.execute(
                    "INSERT OR IGNORE INTO funding_events(position_id,funding_time_ms,amount,created_at) VALUES(?,?,?,?)",
                    (pid, event_time_ms, amount, utc_now()))
                if inserted.rowcount != 1:
                    return None
            # Funding debits free cash first, then at most 90% of this position's isolated margin.
            # Reject an uncovered debit before writing any accounting state. Because this is inside
            # BEGIN IMMEDIATE, the earlier idempotency-row insert is rolled back with the rejection.
            cash = float(self._state(c, "cash_balance", 0))
            margin = float(row["margin_used"])
            if not math.isfinite(cash) or cash < 0:
                raise ValueError("Invalid cash balance for funding settlement")
            if not math.isfinite(margin) or margin < 0:
                raise ValueError("Invalid isolated margin for funding settlement")
            from_margin = 0.0
            cash_debit = amount
            if amount > 0:
                cash_debit = min(amount, cash)
                from_margin = amount - cash_debit
                max_margin_debit = margin * 0.9
                if from_margin > max_margin_debit:
                    raise ValueError("Insufficient cash and isolated margin to settle funding")
            self._cash_move(c, -cash_debit, "FUNDING", pid, note)
            self._put_state(c, "realized_pnl", repr(float(self._state(c, "realized_pnl", 0)) - amount))
            if from_margin > 0:
                remaining_margin = margin - from_margin
                updated_liquidation = accounting.liquidation_price_from_margin(
                    row["side"], row["quantity"], row["entry_price"], remaining_margin)
                c.execute(
                    """UPDATE positions
                       SET funding_paid=COALESCE(funding_paid,0)+?, margin_used=?, liquidation_price=?
                       WHERE id=?""",
                    (amount, remaining_margin, updated_liquidation, pid))
            else:
                c.execute(
                    "UPDATE positions SET funding_paid=COALESCE(funding_paid,0)+? WHERE id=?",
                    (amount, pid))
            if event_time_ms is not None:
                self._put_state(c, f"funding_last:{pid}", event_time_ms)
            applied = True
        return self.get_position(pid) if applied else None

    # ------------------------------------------------------------------ misc
    def prune(self, decisions_keep=5000, snapshots_keep=20000):
        with self.lock:
            self.conn.execute("DELETE FROM decisions WHERE id NOT IN (SELECT id FROM decisions ORDER BY id DESC LIMIT ?)", (decisions_keep,))
            self.conn.execute("DELETE FROM equity_snapshots WHERE id NOT IN (SELECT id FROM equity_snapshots ORDER BY id DESC LIMIT ?)", (snapshots_keep,))

    def add_decision(self, symbol, source, action, score, reason):
        with self.lock:
            self.conn.execute("INSERT INTO decisions(symbol,source,action,score,reason,created_at) VALUES(?,?,?,?,?,?)",
                              (symbol, source, action, score, reason, utc_now()))

    INTEL_KEEP_ROWS = 50000

    def add_intel(self, symbol, source, interval, r):
        """Shadow-mode log of the advisory engines. One row per (symbol, source, interval, candle); bounded in size."""
        with self.lock:
            if self.conn.execute("SELECT 1 FROM intel_log WHERE symbol=? AND source=? AND interval=? AND candle_ts=?",
                                 (symbol, source, interval, r.get("candle_ts"))).fetchone():
                return False
            self.conn.execute(
                """INSERT INTO intel_log(created_at,symbol,source,interval,candle_ts,close,data_quality,regime,volatility_state,
                   regime_strength,vol_event,vol_direction,reversal_stage,reversal_direction,evidence)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (utc_now(), symbol, source, interval, r.get("candle_ts"), r.get("close"), r.get("data_quality"),
                 r.get("regime"), r.get("volatility_state"), r.get("regime_strength"), r.get("vol_event"),
                 r.get("vol_direction"), r.get("reversal_stage"), r.get("reversal_direction"), r.get("evidence")))
            self.conn.execute("DELETE FROM intel_log WHERE id <= (SELECT MAX(id) FROM intel_log) - ?", (self.INTEL_KEEP_ROWS,))
        return True

    def get_intel(self, limit=100, symbol=None):
        with self.lock:
            if symbol:
                rows = self.conn.execute("SELECT * FROM intel_log WHERE symbol=? ORDER BY id DESC LIMIT ?", (symbol, limit)).fetchall()
            else:
                rows = self.conn.execute("SELECT * FROM intel_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def get_performance(self):
        """Return exact all-time performance using one SQLite aggregate query.

        Avoid loading and sorting up to 100,000 complete position rows into Python
        on every dashboard refresh. The aggregate preserves the previous metric
        definitions while letting SQLite scan only the columns it needs.
        """
        with self.lock:
            row = self.conn.execute(
                """SELECT
                       COUNT(*) AS total_trades,
                       SUM(CASE WHEN COALESCE(net_pnl, 0) > 0 THEN 1 ELSE 0 END) AS wins,
                       SUM(CASE WHEN COALESCE(net_pnl, 0) < 0 THEN 1 ELSE 0 END) AS losses,
                       COALESCE(SUM(CASE WHEN COALESCE(net_pnl, 0) > 0 THEN net_pnl ELSE 0 END), 0) AS gross_profit,
                       COALESCE(SUM(CASE WHEN COALESCE(net_pnl, 0) < 0 THEN -net_pnl ELSE 0 END), 0) AS gross_loss,
                       COALESCE(SUM(net_pnl), 0) AS net_pnl,
                       COALESCE(AVG(CASE WHEN COALESCE(initial_risk, 0) != 0
                                         THEN COALESCE(net_pnl, 0) / initial_risk END), 0) AS avg_r,
                       COALESCE(SUM(fees_total), 0) AS total_fees,
                       COALESCE(SUM(funding_paid), 0) AS total_funding
                   FROM positions
                   WHERE status='CLOSED'"""
            ).fetchone()

        total = int(row["total_trades"] or 0)
        wins = int(row["wins"] or 0)
        losses = int(row["losses"] or 0)
        gross_profit = float(row["gross_profit"] or 0)
        gross_loss = float(row["gross_loss"] or 0)
        return {
            "total_trades": total, "wins": wins, "losses": losses,
            "win_rate": (wins / total * 100 if total else 0),
            "profit_factor": (gross_profit / gross_loss if gross_loss else (None if gross_profit else 0)),
            "net_pnl": float(row["net_pnl"] or 0),
            "gross_profit": gross_profit, "gross_loss": gross_loss,
            "avg_r": float(row["avg_r"] or 0),
            "total_fees": float(row["total_fees"] or 0),
            "total_funding": float(row["total_funding"] or 0),
        }

    def snapshot(self):
        # Calculate equity and persist its snapshot under the same write lock.
        # A read-then-insert sequence can record stale equity when another
        # Database connection commits between those two operations.
        with self._tx() as c:
            cash = float(self._state(c, "cash_balance", self._state(c, "initial_balance", config.INITIAL_BALANCE)))
            rows = c.execute("SELECT * FROM positions WHERE status='OPEN'").fetchall()
            equity = self._equity_of(cash, rows)[0]
            c.execute("INSERT INTO equity_snapshots(equity,created_at) VALUES(?,?)", (equity, utc_now()))
            return equity

    def integrity_report(self):
        """Reconcile cash with the ledger and realised P&L with trade records (used by tests and /api/pro/system).

        All three differences must be ~0.
        """
        with self._read_tx() as c:
            initial = float(self._state(c, "initial_balance", 0))
            cash = float(self._state(c, "cash_balance", 0))
            ledger_sum = c.execute("SELECT COALESCE(SUM(amount),0) s FROM ledger").fetchone()["s"]
            realized = float(self._state(c, "realized_pnl", 0))
            closed_net = c.execute("SELECT COALESCE(SUM(net_pnl),0) s FROM positions WHERE status='CLOSED'").fetchone()["s"]
            rows = c.execute("SELECT * FROM positions WHERE status='OPEN'").fetchall()
        margin = sum(float(r["margin_used"]) for r in rows)
        open_fees = sum(float(r["opening_fee"]) for r in rows)
        open_realized = sum(float(r["partial_pnl"] or 0) - float(r["funding_paid"] or 0) for r in rows)
        return {"cash_minus_ledger": cash - (initial + ledger_sum),
                "cash_margin_identity": (cash + margin) - (initial + realized - open_fees),
                "realized_minus_trades": realized - (closed_net + open_realized),
                "cash": cash, "ledger_sum": ledger_sum}

    def storage_info(self):
        on_mount = None
        try:
            on_mount = os.path.ismount(os.path.dirname(os.path.abspath(self.path)))
        except OSError:
            pass
        # A writable file is not necessarily durable across container replacement.
        # The Railway /data path is ephemeral unless a Volume is mounted.
        # Treat unknown mount status and in-memory databases as non-persistent.
        persistent = self.path != ":memory:" and not self.fallback_used and on_mount is True
        return {"path": self.path, "fallback_used": self.fallback_used,
                "persistent": persistent, "on_mount": on_mount}

    def close(self):
        """Close the SQLite handle once; repeated shutdown/cleanup calls are harmless."""
        with self.lock:
            if self._closed:
                return
            try:
                self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            self.conn.close()
            self._closed = True
