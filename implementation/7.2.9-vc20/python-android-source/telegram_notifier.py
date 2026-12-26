"""Concurrent update handling on top of the original notifier."""
import asyncio
import _tg_base
from _tg_base import *  # noqa: F401,F403

_READ_ONLY = {"/balance", "/count", "/coverage", "/daily", "/help", "/history", "/intel", "/pairs",
              "/performance", "/positions", "/profit", "/risk", "/start", "/stats", "/status", "/tiers"}


class TelegramNotifier(_tg_base.TelegramNotifier):
    async def _handle_update(self, update):
        if not hasattr(self, "_jobs"):
            self._jobs, self._serial, self._limit = {}, asyncio.Lock(), asyncio.Semaphore(4)
        if getattr(self, "_closing", False):
            return
        msg = update.get("message") or {}
        text = str(msg.get("text") or "").strip()
        cmd = text.split()[0].split("@")[0].lower() if text else ""
        read_only = cmd in _READ_ONLY
        key = ((msg.get("chat") or {}).get("id"), text) if read_only else ("u", update.get("update_id"))
        if key in self._jobs:
            return
        task = asyncio.create_task(self._run(update, read_only))
        self._jobs[key] = task
        task.add_done_callback(lambda _t: self._jobs.pop(key, None))

    async def _run(self, update, read_only):
        try:
            handler = super()._handle_update
            if read_only:
                async with self._limit:
                    await handler(update)
            else:
                async with self._serial:
                    await handler(update)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _tg_base._diag("ERROR", "update_handler_failed type=%s" % type(exc).__name__)

    async def close(self):
        self._closing = True
        current = asyncio.current_task()
        jobs = [t for t in getattr(self, "_jobs", {}).values() if t is not current]
        if jobs:
            _done, pending = await asyncio.wait(jobs, timeout=10)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        await super().close()
