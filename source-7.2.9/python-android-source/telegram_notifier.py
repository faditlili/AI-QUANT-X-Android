"""Concurrent update handling on top of the original notifier."""
import asyncio
import _tg_base
from _tg_base import *  # noqa: F401,F403

# Commands that only read state may run side by side; everything else keeps arrival order.
_READ_ONLY = {"/balance", "/count", "/coverage", "/daily", "/help", "/history", "/intel", "/pairs",
              "/performance", "/positions", "/profit", "/risk", "/start", "/stats", "/status", "/tiers"}


class TelegramNotifier(_tg_base.TelegramNotifier):
    async def _handle_update(self, update):
        if not hasattr(self, "_jobs"):
            self._jobs, self._serial, self._limit = {}, asyncio.Lock(), asyncio.Semaphore(4)
        msg = update.get("message") or {}
        text = str(msg.get("text") or "").strip()
        cmd = text.split()[0].split("@")[0].lower() if text else ""
        read_only = cmd in _READ_ONLY
        # A repeated identical request that is still running is not started twice.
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
        jobs = list(getattr(self, "_jobs", {}).values())
        for task in jobs:
            task.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        await super().close()
