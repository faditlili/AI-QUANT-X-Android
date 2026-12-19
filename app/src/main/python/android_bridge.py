"""In-process bridge between the Android UI and the original AI-QUANT-X paper engine.

No HTTP server is started. The Python engine runs on a private asyncio event-loop
thread inside the Android app process and writes only to the app-private database.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
from concurrent.futures import TimeoutError as FutureTimeout

log = logging.getLogger("AI-QUANT-X.AndroidBridge")

_loop = None
_loop_thread = None
_loop_ready = threading.Event()
_engine = None
_database = None
_db_path = None
_guard = threading.RLock()


def _loop_main():
    global _loop
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    _loop = loop
    _loop_ready.set()
    try:
        loop.run_forever()
    finally:
        pending = asyncio.all_tasks(loop)
        for task in pending:
            task.cancel()
        if pending:
            loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.close()


def _ensure_loop():
    global _loop, _loop_thread
    with _guard:
        if _loop_thread is None or not _loop_thread.is_alive():
            _loop = None
            _loop_ready.clear()
            _loop_thread = threading.Thread(
                target=_loop_main,
                name="AIQUANTX-Python-Engine",
                daemon=True,
            )
            _loop_thread.start()
    if not _loop_ready.wait(15):
        raise RuntimeError("Python engine event loop did not start")
    if _loop is None or not _loop.is_running():
        raise RuntimeError("Python engine event loop is unavailable")


def _submit(coro, timeout=90):
    _ensure_loop()
    future = asyncio.run_coroutine_threadsafe(coro, _loop)
    try:
        return future.result(timeout=timeout)
    except FutureTimeout:
        future.cancel()
        raise TimeoutError("Python engine operation timed out after %ss" % timeout)


async def _start_engine(db_path):
    global _engine, _database, _db_path
    # Respect explicit opt-in; Engine checks runtime dependencies and model validity.
    import config
    # Enforce paper-only and risk configuration guards before engine startup.
    config.validate_config()
    from ml_filter import ML_AVAILABLE
    from database import Database
    from engine import Engine

    if _engine is not None and _engine.running:
        return _snapshot_dict()

    if _database is None or _db_path != db_path:
        if _database is not None:
            try:
                _database.close()
            except Exception:
                log.exception("Previous database close failed")
        _database = Database(db_path)
        _db_path = db_path

    if config.USE_ML_FILTER and not ML_AVAILABLE:
        log.warning("ML filter requested but scikit-learn/joblib are unavailable; predictions remain neutral")
    elif config.USE_ML_FILTER:
        log.info("ML filter requested; only a valid out-of-sample model can influence signals")
    else:
        log.info("ML filter is off by configuration; signals use the non-ML strategy path")

    candidate = Engine(_database)
    if config.TELEGRAM_TOKEN and config.TELEGRAM_CHAT_ID:
        from telegram_notifier import TelegramNotifier
        candidate.notifier = TelegramNotifier(config.TELEGRAM_TOKEN, config.TELEGRAM_CHAT_ID)
    _engine = candidate
    try:
        await candidate.start()
        if candidate.notifier is not None:
            await candidate.notifier.start_polling(candidate, _database)
    except BaseException:
        try:
            if candidate.notifier is not None:
                await candidate.notifier.close()
            await candidate.stop()
        except Exception:
            log.exception("Engine cleanup after startup failure failed")
        _engine = None
        raise
    log.info("AI-QUANT-X paper engine started using app-private DB: %s", db_path)
    return _snapshot_dict()


async def _stop_engine():
    global _engine, _database, _db_path
    if _engine is not None:
        try:
            if _engine.notifier is not None:
                await _engine.notifier.close()
            await _engine.stop()
        finally:
            _engine = None
    if _database is not None:
        try:
            _database.close()
        finally:
            _database = None
            _db_path = None
    log.info("AI-QUANT-X paper engine stopped")
    return {"running": False, "stopped": True}


def _snapshot_dict():
    if _engine is None or _database is None:
        return {"running": False, "mode": "PAPER SIMULATION"}
    try:
        status = _engine.get_status()
    except Exception as exc:
        log.exception("Engine status snapshot failed")
        status = {"running": bool(_engine.running), "status_error": str(exc)}
    try:
        portfolio = _database.get_portfolio()
        positions = _database.get_open_positions()
        trades = _database.get_recent_trades(25)
        decisions = _database.get_recent_decisions(50)
        performance = _database.get_performance()
        integrity = _database.integrity_report()
        storage = _database.storage_info()
    except Exception as exc:
        log.exception("Database snapshot failed")
        portfolio, positions, trades, decisions = {}, [], [], []
        performance, integrity, storage = {}, {}, {"error": str(exc)}
    return {
        "running": bool(_engine.running),
        "status": status,
        "portfolio": portfolio,
        "positions": positions,
        "recent_trades": trades,
        "recent_decisions": decisions,
        "performance": performance,
        "integrity": integrity,
        "storage": storage,
    }


def start_engine(db_path):
    """Start the original paper engine inside this app process (no local web server)."""
    if not isinstance(db_path, str) or not db_path.strip():
        raise ValueError("A private database path is required")
    db_path = os.path.abspath(db_path)
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    os.environ["DB_PATH"] = db_path
    os.environ["ML_MODEL_PATH"] = os.path.join(os.path.dirname(db_path), "model.pkl")
    return json.dumps(_submit(_start_engine(db_path)), ensure_ascii=False, default=str)


def stop_engine():
    return json.dumps(_submit(_stop_engine(), timeout=60), ensure_ascii=False, default=str)


async def _set_paused(value):
    if _engine is None:
        return {"running": False, "paused": False}
    _engine.set_paused(bool(value))
    return {"running": bool(_engine.running), "paused": bool(_engine.paused)}


def set_paused(paused):
    return json.dumps(_submit(_set_paused(bool(paused)), timeout=20), ensure_ascii=False)


async def _read_snapshot():
    return _snapshot_dict()


async def _read_engine_status():
    if _engine is None:
        return {"running": False, "mode": "PAPER SIMULATION"}
    return _engine.get_status()


def get_snapshot():
    if _engine is None:
        return json.dumps({"running": False, "mode": "PAPER SIMULATION"}, ensure_ascii=False)
    return json.dumps(_submit(_read_snapshot(), timeout=20), ensure_ascii=False, default=str)


def get_engine_status():
    return json.dumps(_submit(_read_engine_status(), timeout=20), ensure_ascii=False, default=str)


def get_database_path():
    return _db_path or ""


def dashboard_api(path, method="GET"):
    """Dispatch a same-origin request from the bundled original dashboard, without HTTP or localhost."""
    from android_dashboard_api import dispatch
    return dispatch(str(path), str(method or "GET"))


async def _replace_telegram_notifier(token, chat_id):
    if _engine is None:
        return
    previous = _engine.notifier
    if previous is not None:
        await previous.close()
    if token:
        from telegram_notifier import TelegramNotifier
        notifier = TelegramNotifier(token, chat_id)
        _engine.notifier = notifier
        await notifier.start_polling(_engine, _database)
    else:
        _engine.notifier = None


def configure_telegram(token, chat_id):
    """Apply Keystore-decrypted credentials and start private-chat command polling while engine is active."""
    import config
    token, chat_id = str(token or "").strip(), str(chat_id or "").strip()
    if bool(token) != bool(chat_id):
        raise ValueError("Both Telegram Bot Token and Chat ID are required")
    if token:
        import re
        if not re.fullmatch(r"[0-9]{5,20}:[A-Za-z0-9_-]{20,}", token):
            raise ValueError("Invalid Telegram Bot Token format")
        if not re.fullmatch(r"-?[0-9]{1,24}", chat_id):
            raise ValueError("Invalid Telegram Chat ID format")
    config.TELEGRAM_TOKEN = token
    config.TELEGRAM_CHAT_ID = chat_id
    config.TELEGRAM_ADMIN_ID = chat_id
    if _engine is not None:
        _submit(_replace_telegram_notifier(token, chat_id), timeout=20)
    return {"configured": bool(token and chat_id)}


async def _test_telegram():
    import config
    if not config.TELEGRAM_TOKEN or not config.TELEGRAM_CHAT_ID:
        raise RuntimeError("Telegram is not configured")
    from telegram_notifier import TelegramNotifier
    notifier = TelegramNotifier(config.TELEGRAM_TOKEN, config.TELEGRAM_CHAT_ID)
    try:
        await notifier.send("✅ AI-QUANT-X: Telegram connection test successful. Alerts and private-chat commands are configured; commands run while the app engine is active.")
    finally:
        await notifier.close()
    return {"ok": True}


def test_telegram():
    return _submit(_test_telegram(), timeout=20)
