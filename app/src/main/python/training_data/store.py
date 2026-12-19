"""A separate, append-only SQLite archive for closed market candles.

This database is deliberately independent of the paper-simulation ledger. It stores
only public market observations needed for offline research; never account balances,
positions, decisions, credentials, or user identifiers.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import math
import os
import re
import sqlite3
import tempfile
import threading
import time
from pathlib import Path
from typing import Iterable, Mapping

SCHEMA_VERSION = 1
INTERVAL_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000,
    "30m": 1_800_000, "1h": 3_600_000, "2h": 7_200_000,
    "4h": 14_400_000, "6h": 21_600_000, "8h": 28_800_000,
    "12h": 43_200_000, "1d": 86_400_000,
}
_SYMBOL_RE = re.compile(r"^[A-Z0-9_-]{2,32}$")
_COLUMNS = (
    "symbol", "source", "interval", "open_time_ms", "close_time_ms",
    "open", "high", "low", "close", "volume", "quote_volume",
    "taker_buy_volume", "captured_at_ms",
)
_FLOAT_COLUMNS = ("open", "high", "low", "close", "volume")
_OPTIONAL_FLOAT_COLUMNS = ("quote_volume", "taker_buy_volume")


def _finite(value, name: str, *, positive: bool = False, nonnegative: bool = False) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be numeric") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite")
    if positive and number <= 0:
        raise ValueError(f"{name} must be positive")
    if nonnegative and number < 0:
        raise ValueError(f"{name} must be non-negative")
    return number


def _integer(value, name: str, *, positive: bool = False) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an integer")
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if str(value).strip() not in (str(number), f"{number}.0"):
        raise ValueError(f"{name} must be an exact integer")
    if positive and number <= 0:
        raise ValueError(f"{name} must be positive")
    return number


class TrainingDataStore:
    """Append-only closed-candle store with deterministic, atomic CSV.GZ exports."""

    def __init__(self, path: str | os.PathLike[str] | None = None):
        self.path = str(path or os.getenv("TRAINING_DB_PATH", "/data/training_data.db"))
        simulation_path = os.getenv("DB_PATH", "/data/ai_quant_x.db")
        training_resolved = Path(self.path).expanduser().resolve()
        simulation_resolved = Path(simulation_path).expanduser().resolve()
        same_database = training_resolved == simulation_resolved
        if not same_database:
            try:
                same_database = os.path.samefile(training_resolved, simulation_resolved)
            except OSError:
                pass
        if same_database:
            raise ValueError("training archive must not share the paper-simulation database path")
        self._lock = threading.RLock()
        parent = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(parent, exist_ok=True)
        self._db = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
        self._db.execute("PRAGMA busy_timeout=30000")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute("""CREATE TABLE IF NOT EXISTS archive_meta (
            key TEXT PRIMARY KEY, value TEXT NOT NULL
        )""")
        self._db.execute("""CREATE TABLE IF NOT EXISTS market_candles (
            symbol TEXT NOT NULL,
            source TEXT NOT NULL CHECK(source IN ('spot','futures')),
            interval TEXT NOT NULL,
            open_time_ms INTEGER NOT NULL,
            close_time_ms INTEGER NOT NULL,
            open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
            volume REAL NOT NULL,
            quote_volume REAL,
            taker_buy_volume REAL,
            captured_at_ms INTEGER NOT NULL,
            PRIMARY KEY(symbol, source, interval, open_time_ms)
        ) WITHOUT ROWID""")
        self._db.execute("CREATE INDEX IF NOT EXISTS idx_market_candles_range "
                         "ON market_candles(source, interval, open_time_ms)")
        # Conflicting provider revisions are quarantined as evidence, never allowed
        # to roll back unrelated valid candles in the same capture batch.
        self._db.execute("""CREATE TABLE IF NOT EXISTS candle_conflicts (
            symbol TEXT NOT NULL,
            source TEXT NOT NULL,
            interval TEXT NOT NULL,
            open_time_ms INTEGER NOT NULL,
            incoming_sha256 TEXT NOT NULL,
            existing_json TEXT NOT NULL,
            incoming_json TEXT NOT NULL,
            detected_at_ms INTEGER NOT NULL,
            PRIMARY KEY(symbol, source, interval, open_time_ms, incoming_sha256)
        ) WITHOUT ROWID""")
        self._db.execute("CREATE INDEX IF NOT EXISTS idx_candle_conflicts_detected "
                         "ON candle_conflicts(detected_at_ms)")
        self._db.execute("INSERT OR IGNORE INTO archive_meta(key,value) VALUES('schema_version',?)",
                         (str(SCHEMA_VERSION),))
        row = self._db.execute("SELECT value FROM archive_meta WHERE key='schema_version'").fetchone()
        if row is None or row[0] != str(SCHEMA_VERSION):
            self._db.close()
            raise RuntimeError("unsupported training archive schema version")

    @property
    def closed(self) -> bool:
        """Whether the archive connection has been closed."""
        with self._lock:
            return self._db is None

    @staticmethod
    def _normalize_row(row: Mapping, *, now_ms: int) -> tuple:
        if not isinstance(row, Mapping):
            raise ValueError("each candle must be a mapping")
        symbol = str(row.get("symbol", "")).strip().upper()
        source = str(row.get("source", "")).strip().lower()
        interval = str(row.get("interval", "")).strip()
        if not _SYMBOL_RE.fullmatch(symbol):
            raise ValueError("symbol must contain 2-32 uppercase ASCII letters, digits, '_' or '-'")
        if source not in ("spot", "futures"):
            raise ValueError("source must be spot or futures")
        if interval not in INTERVAL_MS:
            raise ValueError(f"unsupported interval: {interval}")
        open_ms = _integer(row.get("open_time_ms", row.get("timestamp")), "open_time_ms", positive=True)
        interval_ms = INTERVAL_MS[interval]
        if open_ms % interval_ms:
            raise ValueError("open_time_ms is not aligned to the UTC interval grid")
        expected_close = open_ms + interval_ms - 1
        close_raw = row.get("close_time_ms", row.get("close_time"))
        close_ms = expected_close if close_raw is None else _integer(close_raw, "close_time_ms", positive=True)
        if close_ms != expected_close:
            raise ValueError("close_time_ms does not match interval boundary")
        if close_ms >= now_ms:
            raise ValueError("forming or not-yet-closed candles cannot be archived")
        values = {name: _finite(row.get(name), name, positive=True) for name in _FLOAT_COLUMNS[:4]}
        values["volume"] = _finite(row.get("volume"), "volume", nonnegative=True)
        if values["high"] < max(values["open"], values["close"]):
            raise ValueError("high is below open or close")
        if values["low"] > min(values["open"], values["close"]):
            raise ValueError("low is above open or close")
        if values["high"] < values["low"]:
            raise ValueError("high is below low")
        optional = []
        for name in _OPTIONAL_FLOAT_COLUMNS:
            raw = row.get(name)
            optional.append(None if raw is None else _finite(raw, name, nonnegative=True))
        if optional[1] is not None and optional[1] > values["volume"]:
            raise ValueError("taker_buy_volume cannot exceed total volume")
        captured = _integer(row.get("captured_at_ms", now_ms), "captured_at_ms", positive=True)
        if captured < close_ms:
            raise ValueError("captured_at_ms cannot precede candle close")
        return (symbol, source, interval, open_ms, close_ms, values["open"], values["high"],
                values["low"], values["close"], values["volume"], optional[0], optional[1], captured)

    def insert_closed_candles(self, rows: Iterable[Mapping], *, now_ms: int | None = None) -> int:
        """Insert valid closed candles; quarantine conflicting revisions per key.

        Existing closed candles remain immutable. A provider revision is recorded in
        candle_conflicts and skipped, while unrelated valid rows in the same batch
        are still committed. Invalid input and database failures still fail the batch.
        """
        now = int(time.time() * 1000) if now_ms is None else _integer(now_ms, "now_ms", positive=True)
        normalized = [self._normalize_row(row, now_ms=now) for row in rows]
        if not normalized:
            return 0
        keys = set()
        for row in normalized:
            key = row[:4]
            if key in keys:
                raise ValueError("input contains duplicate candle keys")
            keys.add(key)
        groups = {}
        for row in normalized:
            groups.setdefault(row[:3], []).append(row)
        inserted = 0
        quarantined = 0
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                for (symbol, source, interval), group in groups.items():
                    first_open = min(row[3] for row in group)
                    last_open = max(row[3] for row in group)
                    existing_rows = self._db.execute(
                        "SELECT open_time_ms,close_time_ms,open,high,low,close,volume,quote_volume,taker_buy_volume,captured_at_ms "
                        "FROM market_candles WHERE symbol=? AND source=? AND interval=? "
                        "AND open_time_ms BETWEEN ? AND ?",
                        (symbol, source, interval, first_open, last_open),
                    ).fetchall()
                    existing = {int(item[0]): tuple(item[1:]) for item in existing_rows}
                    insertable = []
                    for row in group:
                        old = existing.get(row[3])
                        if old is not None and old[:8] != row[4:12]:
                            incoming_payload = json.dumps(
                                dict(zip(_COLUMNS, row)), sort_keys=True, separators=(",", ":")
                            )
                            existing_payload = json.dumps(
                                dict(zip(_COLUMNS[4:], old)), sort_keys=True, separators=(",", ":")
                            )
                            digest_payload = json.dumps(dict(zip(_COLUMNS[:12], row[:12])), sort_keys=True, separators=(",", ":"))
                            digest = hashlib.sha256(digest_payload.encode("utf-8")).hexdigest()
                            before_conflict = self._db.total_changes
                            self._db.execute(
                                "INSERT OR IGNORE INTO candle_conflicts("
                                "symbol,source,interval,open_time_ms,incoming_sha256,"
                                "existing_json,incoming_json,detected_at_ms) VALUES(?,?,?,?,?,?,?,?)",
                                (symbol, source, interval, row[3], digest,
                                 existing_payload, incoming_payload, now),
                            )
                            quarantined += self._db.total_changes - before_conflict
                            continue
                        insertable.append(row)
                    if insertable:
                        before = self._db.total_changes
                        self._db.executemany(
                            "INSERT OR IGNORE INTO market_candles(" + ",".join(_COLUMNS) + ") VALUES(" +
                            ",".join("?" for _ in _COLUMNS) + ")",
                            insertable,
                        )
                        inserted += self._db.total_changes - before
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise
        if quarantined:
            import logging
            logging.getLogger(__name__).warning(
                "Quarantined %d conflicting closed candle revision(s); original archive rows preserved",
                quarantined,
            )
        return inserted

    def conflict_count(self) -> int:
        """Return the number of distinct incoming candle revisions quarantined."""
        with self._lock:
            return int(self._db.execute("SELECT COUNT(*) FROM candle_conflicts").fetchone()[0])

    def count(self, *, symbol: str | None = None, source: str | None = None,
              interval: str | None = None) -> int:
        clauses, args = [], []
        for column, value in (("symbol", symbol), ("source", source), ("interval", interval)):
            if value is not None:
                clauses.append(column + "=?")
                args.append(value.upper() if column == "symbol" else value)
        sql = "SELECT COUNT(*) FROM market_candles" + (" WHERE " + " AND ".join(clauses) if clauses else "")
        with self._lock:
            return int(self._db.execute(sql, args).fetchone()[0])

    def export_csv_gz(self, output_dir: str | os.PathLike[str]) -> dict:
        """Publish a complete, verified export generation without exposing partial files."""
        from .atomic_export import publish_export_directory
        return publish_export_directory(output_dir, self._export_csv_gz_generation)

    def _export_csv_gz_generation(self, output_dir: str | os.PathLike[str]) -> dict:
        """Export deterministic UTC-month partitions and a SHA-256 manifest; never export DB/WAL files."""
        from datetime import datetime, timezone
        import io

        root = Path(output_dir)
        root.mkdir(parents=True, exist_ok=True)
        reader_uri = Path(self.path).resolve().as_uri() + "?mode=ro"
        reader = sqlite3.connect(reader_uri, uri=True, timeout=30)
        reader.execute("PRAGMA query_only=ON")
        reader.execute("BEGIN")
        files = []
        try:
            groups = reader.execute(
                "SELECT DISTINCT source,symbol,interval FROM market_candles ORDER BY source,symbol,interval"
            ).fetchall()
            for source, symbol, interval in groups:
                cursor = reader.execute(
                    "SELECT " + ",".join(_COLUMNS) + " FROM market_candles "
                    "WHERE source=? AND symbol=? AND interval=? ORDER BY open_time_ms",
                    (source, symbol, interval),
                )
                active = None

                def finish_partition(state):
                    if state is None:
                        return
                    state["text"].flush()
                    state["text"].detach()
                    state["compressed"].close()
                    state["raw"].close()
                    os.replace(state["temp_name"], state["target"])
                    digest = hashlib.sha256()
                    with state["target"].open("rb") as handle:
                        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                            digest.update(chunk)
                    files.append({
                        "path": state["relative"].as_posix(),
                        "sha256": digest.hexdigest(),
                        "bytes": state["target"].stat().st_size,
                        "rows": state["row_count"],
                        "source": source,
                        "symbol": symbol,
                        "interval": interval,
                        "month_utc": state["month"],
                        "first_open_time_ms": state["first_open"],
                        "last_open_time_ms": state["last_open"],
                    })

                def start_partition(month):
                    relative = Path("market_data") / source / symbol / interval / (month + ".csv.gz")
                    target = root / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    fd, temp_name = tempfile.mkstemp(
                        prefix=target.name + ".", suffix=".tmp", dir=str(target.parent)
                    )
                    os.close(fd)
                    raw = open(temp_name, "wb")
                    compressed = gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0)
                    text = io.TextIOWrapper(compressed, encoding="utf-8", newline="", write_through=True)
                    writer = csv.writer(text, lineterminator="\n")
                    writer.writerow(_COLUMNS)
                    return {
                        "month": month, "relative": relative, "target": target,
                        "temp_name": temp_name, "raw": raw, "compressed": compressed,
                        "text": text, "writer": writer, "row_count": 0,
                        "first_open": None, "last_open": None,
                    }

                try:
                    while True:
                        batch = cursor.fetchmany(5000)
                        if not batch:
                            break
                        for row in batch:
                            month = datetime.fromtimestamp(
                                int(row[3]) / 1000, tz=timezone.utc
                            ).strftime("%Y-%m")
                            if active is None or active["month"] != month:
                                finish_partition(active)
                                active = start_partition(month)
                            active["writer"].writerow(row)
                            if active["first_open"] is None:
                                active["first_open"] = int(row[3])
                            active["last_open"] = int(row[3])
                            active["row_count"] += 1
                    finish_partition(active)
                    active = None
                except Exception:
                    if active is not None:
                        try:
                            active["text"].close()
                        except Exception:
                            pass
                        try:
                            active["raw"].close()
                        except Exception:
                            pass
                        try:
                            os.unlink(active["temp_name"])
                        except FileNotFoundError:
                            pass
                    raise
        finally:
            reader.close()
        files.sort(key=lambda item: item["path"])
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "dataset_type": "closed_market_candles",
            "research_only": True,
            "contains_account_or_position_data": False,
            "timestamp_unit": "unix_milliseconds_utc",
            "timestamp_semantics": "candle_open_time_ms; close_time_ms is inclusive",
            "partitioning": "source/symbol/interval/UTC-month",
            "files": files,
            "total_rows": sum(item["rows"] for item in files),
        }
        manifest_path = root / "manifests" / "market_data_manifest.json"
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        temp = manifest_path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temp, manifest_path)
        return manifest

    def close(self) -> None:
        with self._lock:
            if getattr(self, "_db", None) is not None:
                self._db.close()
                self._db = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
