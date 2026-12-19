"""Managed Edge collector runtime shared by Engine and the standalone entrypoint.

Uses the Engine's already-started MarketData client, so REST requests share its
connection pool, retry policy and API cooldown. Edge observations remain in a
separate SQLite database and never enter the paper-trading ledger.
"""
import asyncio
import logging
import os
import time
from pathlib import Path

from . import liquidations
from .client import EdgeDataClient
from .collector import collect_once
from .store import EdgeStore

log = logging.getLogger(__name__)


def _positive_int_env(name, default, minimum=1, maximum=None):
    raw = os.getenv(name, str(default))
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ValueError("%s must be an integer" % name) from None
    if value < minimum or (maximum is not None and value > maximum):
        raise ValueError("%s is outside the permitted range" % name)
    return value


def _storage_available(store_path, max_db_bytes, min_free_bytes):
    """Fail closed before a collection cycle if Edge storage is near its budget."""
    path = Path(store_path)
    used = 0
    for candidate in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm")):
        try:
            used += candidate.stat().st_size
        except FileNotFoundError:
            pass
        except OSError as exc:
            return False, "cannot inspect Edge database storage: %s" % exc
    if used >= max_db_bytes:
        return False, "Edge database budget reached (%d bytes)" % used
    try:
        stats = os.statvfs(str(path.parent if str(path.parent) else Path(".")))
        free = stats.f_bavail * stats.f_frsize
    except (AttributeError, OSError) as exc:
        return False, "cannot verify filesystem free space: %s" % exc
    if free < min_free_bytes:
        return False, "filesystem free space below safety reserve (%d bytes)" % free
    return True, ""


async def run_edge_collector(market_data, *, stop=None):
    """Run Edge polling and optional liquidation stream until cancelled/stopped.

    Defaults are conservative for a small persistent volume. The task owns only
    EdgeStore; it deliberately does not close the shared MarketData client.
    """
    stop = stop or asyncio.Event()
    interval = _positive_int_env("EDGE_INTERVAL_SECONDS", 300, 30, 3600)
    max_db_bytes = _positive_int_env("EDGE_MAX_DB_BYTES", 150 * 1024 * 1024, 1024 * 1024)
    min_free_bytes = _positive_int_env("EDGE_MIN_FREE_BYTES", 80 * 1024 * 1024, 1024 * 1024)
    symbols = [item.strip().upper() for item in
               os.getenv("EDGE_SYMBOLS", "BTCUSDT,ETHUSDT,SOLUSDT").split(",") if item.strip()]
    if not symbols or len(symbols) > 20:
        raise ValueError("EDGE_SYMBOLS must contain between 1 and 20 symbols")
    db_path = os.getenv("EDGE_DB_PATH") or os.path.join(
        os.path.dirname(__import__("config").DB_PATH) or ".", "edge_data.db"
    )

    # Build the lightweight adapter before opening SQLite, so adapter setup failure
    # cannot leave an opened Edge database behind.
    client = EdgeDataClient.from_market_data(market_data)
    store = EdgeStore(db_path)
    stream_task = None
    wanted = set(symbols)
    storage_state = {"checked_at": 0.0, "paused": False}

    def on_liquidation(event):
        # Liquidations can arrive continuously between polling cycles. Apply the same
        # storage budget to this stream, not just to the periodic REST collector.
        if event["symbol"] not in wanted:
            return
        now = time.monotonic()
        if now - storage_state["checked_at"] >= 5.0:
            allowed, reason = _storage_available(db_path, max_db_bytes, min_free_bytes)
            storage_state["checked_at"] = now
            storage_state["paused"] = not allowed
            if not allowed:
                log.error("Edge liquidation persistence paused by storage guard: %s", reason)
        if storage_state["paused"]:
            return
        try:
            store.insert_rows([liquidations.to_row(event, int(time.time() * 1000))])
        except Exception:
            # A persistence fault must not tear down the shared market service or
            # the websocket reader; report it and let the collector retry later.
            log.exception("Edge liquidation persistence failed")

    try:
        if os.getenv("EDGE_LIQUIDATIONS", "true").strip().lower() in ("1", "true", "yes", "on"):
            stream_task = asyncio.create_task(
                liquidations.run_stream(on_liquidation, stop=stop),
                name="edge-liquidations",
            )

        log.info("Managed Edge collector started: symbols=%s db=%s interval=%ss",
                 ",".join(symbols), db_path, interval)
        while not stop.is_set():
            allowed, reason = _storage_available(db_path, max_db_bytes, min_free_bytes)
            if not allowed:
                log.error("Edge collection paused by storage guard: %s", reason)
            else:
                try:
                    result = await collect_once(client, store, symbols)
                    log.info("Edge cycle: inserted=%d errors=%d incomplete_cvd=%d",
                             result["inserted"], len(result["errors"]), len(result["incomplete_cvd"]))
                    for error in result["errors"][:5]:
                        log.warning("Edge source error: %s", error)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception("Edge collection cycle failed; core market service continues")
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass
    finally:
        stop.set()
        if stream_task is not None:
            stream_task.cancel()
            await asyncio.gather(stream_task, return_exceptions=True)
        store.close()
        log.info("Managed Edge collector stopped; Edge database closed")
