"""Telegram Bot API notifications and admin commands for Android paper trading.

Commands are polled only while the in-app engine is running. Authorization is
restricted to the configured private chat/user ID; no webhook is changed.
"""
from __future__ import annotations

import asyncio
import logging
import json
import aiohttp
import config

log = logging.getLogger(__name__)


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str):
        self._token = str(token).strip()
        self._chat_id = str(chat_id).strip()
        if not self._token or not self._chat_id:
            raise ValueError("Telegram bot token and chat ID are required")
        self._session = None
        self._poll_task = None
        self._poll_closed = True
        self._offset = None
        self._engine = None
        self._database = None

    async def _get_session(self):
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=35, connect=8)
            )
        return self._session

    async def _api(self, method: str, payload: dict, total_timeout=12):
        session = await self._get_session()
        url = "https://api.telegram.org/bot%s/%s" % (self._token, method)
        timeout = aiohttp.ClientTimeout(total=total_timeout, connect=8)
        async with session.post(url, json=payload, timeout=timeout) as response:
            try:
                body = await response.json(content_type=None)
            except Exception:
                body = {}
            if response.status != 200 or not body.get("ok"):
                description = str(body.get("description") or "Telegram API request failed")
                raise RuntimeError("Telegram %s failed: %s" % (method, description[:180]))
            return body.get("result")

    async def send(self, text: str, reply_markup=None):
        payload = {"chat_id": self._chat_id, "text": str(text)[:3900], "disable_web_page_preview": True}
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        await self._api("sendMessage", payload, total_timeout=12)
        return {"ok": True}

    async def start_polling(self, engine, database):
        self._engine, self._database = engine, database
        if self._poll_task is not None and not self._poll_task.done():
            return {"running": True}
        self._poll_closed = False
        self._offset = None
        self._poll_task = asyncio.create_task(self._poll_loop(), name="aiqx-telegram-admin-poll")
        return {"running": True}

    async def close(self):
        self._poll_closed = True
        task, self._poll_task = self._poll_task, None
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None
        self._engine = self._database = None

    async def _poll_loop(self):
        # Discard commands sent while the app was stopped. An old /forceexit must
        # never execute unexpectedly after a phone restart or long suspension.
        try:
            initial = await self._api("getUpdates", {
                "offset": -1, "timeout": 0, "allowed_updates": ["message", "callback_query"]
            }, total_timeout=6)
            if initial:
                self._offset = max(int(item.get("update_id", 0)) for item in initial) + 1
            else:
                self._offset = 0
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("Telegram command polling bootstrap unavailable: %s", exc)
            self._offset = 0

        while not self._poll_closed:
            try:
                updates = await self._api("getUpdates", {
                    "offset": self._offset,
                    "timeout": 25,
                    "allowed_updates": ["message", "callback_query"],
                }, total_timeout=32) or []
                for update in updates:
                    self._offset = max(self._offset or 0, int(update.get("update_id", 0)) + 1)
                    await self._handle_update(update)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("Telegram command polling paused after API error: %s", exc)
                await asyncio.sleep(8)

    async def _handle_update(self, update):
        update = update or {}
        callback = update.get("callback_query")
        if callback:
            message = callback.get("message") or {}
            chat = message.get("chat") or {}
            sender = callback.get("from") or {}
            if str(chat.get("id", "")) != self._chat_id or str(sender.get("id", "")) != self._chat_id:
                await self._api("answerCallbackQuery", {"callback_query_id": callback.get("id"), "text": "غير مصرح"}, total_timeout=6)
                return
            await self._handle_callback(callback)
            return
        message = update.get("message") or {}
        chat = message.get("chat") or {}
        sender = message.get("from") or {}
        # Require both private chat and sender to match the configured owner.
        if str(chat.get("id", "")) != self._chat_id or str(sender.get("id", "")) != self._chat_id:
            return
        raw = str(message.get("text") or "").strip()
        if not raw.startswith("/"):
            return
        parts = raw.split()
        command = parts[0].split("@", 1)[0].lower()
        args = parts[1:]
        engine, db = self._engine, self._database
        if engine is None or db is None:
            await self.send("محرك AI-QUANT-X غير متاح حالياً.")
            return

        if command in ("/start", "/help"):
            await self.send(
                "AI-QUANT-X · PAPER SIMULATION\n"
                "الأوامر المتاحة:\n"
                "/status — حالة المحرك\n/balance — الرصيد والمحفظة\n"
                "/performance — أداء المحاكاة\n/risk — تقرير المخاطر\n"
                "/positions — المراكز المفتوحة\n/history — آخر الصفقات المغلقة\n"
                "/coverage — تغطية فحص الأسواق\n/intel — تقارير وضع الظل\n"
                "/profit — الربح الكلي والتراجع\n/daily [أيام] — الأداء اليومي\n"
                "/stats — الإحصاءات حسب السبب والاستراتيجية\n/pairs — الأداء حسب العملة\n/tiers — الأداء حسب سعر الدخول\n"
                "/count — عدد المراكز\n/pause — إيقاف فتح صفقات جديدة\n"
                "/resume — استئناف فتح صفقات المحاكاة\n"
                "/forceexit ID|all — إغلاق مركز محاكاة بسعر سوق حديث\n\n"
                "هذه الأوامر تعمل فقط أثناء تشغيل التطبيق، ولا ترسل أوامر تداول حقيقية."
            )
            return

        if command == "/status":
            status = engine.get_status()
            portfolio = db.get_portfolio()
            await self.send(
                "الحالة: %s\nالوضع: PAPER SIMULATION\nالرصيد: %.2f USDT\n"
                "المراكز المفتوحة: %s\nالربح المحقق: %.2f USDT\nآخر خطأ: %s" % (
                    "متوقف مؤقتاً" if engine.paused else "يعمل",
                    float(portfolio.get("equity", 0)), portfolio.get("open_count", 0),
                    float(portfolio.get("realized_pnl", 0)), status.get("last_error") or "لا يوجد",
                ), reply_markup=self._toggle_keyboard()
            )
            return

        if command == "/balance":
            p = db.get_portfolio()
            await self.send(
                "المحفظة الورقية\nالنقد: %.2f USDT\nالقيمة: %.2f USDT\n"
                "الربح العائم: %+.2f USDT\nالربح المحقق: %+.2f USDT" % (
                    float(p.get("cash_balance", 0)), float(p.get("equity", 0)),
                    float(p.get("unrealized_pnl", 0)), float(p.get("realized_pnl", 0)),
                )
            )
            return

        if command == "/performance":
            p = db.get_performance()
            pf = p.get("profit_factor")
            await self.send(
                "أداء المحاكاة\nالصفقات: %s\nنسبة النجاح: %.1f%%\nمعامل الربح: %s\nصافي الربح: %+.2f USDT" % (
                    p.get("total_trades", 0), float(p.get("win_rate", 0)),
                    "غير متاح" if pf is None else "%.2f" % float(pf), float(p.get("net_pnl", 0)),
                )
            )
            return

        if command == "/risk":
            r = engine.risk.get_risk_status()
            await self.send(
                "حالة المخاطر\nالقيمة: %.2f\nالمخاطرة المفتوحة: %.2f / %.2f\n"
                "المتبقي: %.2f\nتغير اليوم: %+.2f\nحد الخسارة اليومي: %.2f" % (
                    float(r.get("equity", 0)), float(r.get("open_risk", 0)),
                    float(r.get("risk_cap", 0)), float(r.get("risk_remaining", 0)),
                    float(r.get("daily_change", 0)), float(r.get("daily_loss_limit", 0)),
                )
            )
            return

        if command == "/positions":
            rows = db.get_open_positions()
            if not rows:
                await self.send("لا توجد مراكز مفتوحة حالياً.")
                return
            lines = ["المراكز المفتوحة · محاكاة ورقية"]
            for p in rows[:20]:
                lines.append(
                    "#%s %s %s %s\nالدخول: %s | الوقف: %s | الهدف: %s" % (
                        p.get("id"), p.get("symbol"), p.get("source"), p.get("side"),
                        p.get("entry_price"), p.get("stop_price"), p.get("target_price"),
                    )
                )
            await self.send("\n\n".join(lines))
            for position in rows[:20]:
                await self.send("إدارة المركز #%s · %s" % (position.get("id"), position.get("symbol")),
                    reply_markup={"inline_keyboard": [[{"text": "❌ إغلاق هذا المركز", "callback_data": "close_%s" % position.get("id")}]]})
            return

        if command == "/history":
            rows = db.get_closed_trades(10)
            if not rows:
                await self.send("لا توجد صفقات مغلقة بعد.")
                return
            lines = ["آخر الصفقات المغلقة"]
            for p in rows:
                lines.append("#%s %s %s %s | PnL %+.2f USDT | %s" % (
                    p.get("id"), p.get("symbol"), p.get("side"), p.get("exit_reason") or "-",
                    float(p.get("net_pnl") or 0), p.get("closed_at") or "",
                ))
            await self.send("\n".join(lines))
            return

        if command == "/coverage":
            report = engine.coverage_report() or {}
            if not report:
                await self.send("لم تكتمل دورة مسح للأسواق بعد.")
                return
            lines = ["تغطية فحص الأسواق"]
            for source, item in report.items():
                lines.append("%s: %.1f%% | محلل %s/%s | فشل %s | قديم %s" % (
                    source, float(item.get("coverage_pct", 0)), item.get("analyzed_this_cycle", 0),
                    item.get("universe_size", 0), item.get("failed", 0), item.get("stale", 0),
                ))
            await self.send("\n".join(lines))
            return

        if command == "/intel":
            report = engine.shadow_summary() or {}
            groups = report.get("groups") or {}
            if not groups:
                await self.send("لا توجد نتائج وضع الظل كافية بعد.")
                return
            lines = ["نتائج محركات التحليل · وضع الظل"]
            for name, item in list(groups.items())[:12]:
                hit = item.get("hit_rate")
                lines.append("%s: %s | %s" % (
                    name, "-" if hit is None else "%.1f%%" % (100 * float(hit)), item.get("verdict", ""),
                ))
            await self.send("\n".join(lines))
            return

        if command == "/profit":
            rows = self._closed_trades()
            if not rows:
                await self.send("لا توجد صفقات مغلقة بعد.")
                return
            pnls = [float(t.get("net_pnl") or 0) for t in rows]
            summary = self._summary(pnls)
            initial = float(db.get_state("initial_balance", config.INITIAL_BALANCE) or config.INITIAL_BALANCE)
            portfolio = db.get_portfolio()
            by_pair = {}
            for trade in rows:
                by_pair[trade.get("symbol", "?")] = by_pair.get(trade.get("symbol", "?"), 0.0) + float(trade.get("net_pnl") or 0)
            best = max(by_pair.items(), key=lambda item: item[1])
            worst = min(by_pair.items(), key=lambda item: item[1])
            equity = peak = initial
            drawdown = 0.0
            for pnl in pnls:
                equity += pnl
                peak = max(peak, equity)
                if peak > 0: drawdown = max(drawdown, (peak - equity) / peak * 100)
            pf = "∞" if summary["pf"] is None else "%.2f" % summary["pf"]
            await self.send("💰 الربح الكلي\nالصفقات المغلقة: %d (رابحة %d / خاسرة %d)\nنسبة النجاح: %.1f%%\nصافي الربح: %+.2f USDT (%+.2f%%)\nالربح العائم: %+.2f USDT\nمتوسط الربح: %+.2f | متوسط الخسارة: %+.2f\nالتوقع لكل صفقة: %+.2f USDT\nمعامل الربح: %s\nأقصى تراجع محقق: %.1f%%\nأفضل عملة: %s (%+.2f)\nأسوأ عملة: %s (%+.2f)" % (
                summary["n"], summary["wins"], summary["losses"], summary["wr"], summary["net"],
                summary["net"] / initial * 100 if initial else 0, float(portfolio.get("unrealized_pnl", 0)),
                summary["avg_win"], summary["avg_loss"], summary["exp"], pf, drawdown,
                best[0], best[1], worst[0], worst[1]))
            return

        if command == "/daily":
            try: days = int(args[0]) if args else 7
            except (ValueError, TypeError): days = 7
            days = max(1, min(days, 30))
            daily = {}
            for trade in self._closed_trades():
                day = str(trade.get("closed_at") or "")[:10]
                if day:
                    item = daily.setdefault(day, [0.0, 0])
                    item[0] += float(trade.get("net_pnl") or 0); item[1] += 1
            latest = sorted(daily.items(), reverse=True)[:days]
            if not latest:
                await self.send("لا توجد صفقات مغلقة بعد.")
                return
            lines = ["📅 الأداء اليومي (UTC)"]
            for day, (pnl, count) in latest:
                lines.append("%s %s: %+.2f USDT (%d صفقات)" % ("🟢" if pnl > 0 else "🔴" if pnl < 0 else "⚪", day, pnl, count))
            await self.send("\n".join(lines) + "\nالمجموع: %+.2f USDT" % sum(item[0] for _, item in latest))
            return

        if command in ("/stats", "/pairs", "/tiers"):
            closed = self._closed_trades()
            if not closed:
                await self.send("لا توجد صفقات مغلقة بعد.")
                return
            if command == "/stats":
                def block(title, key_fn):
                    groups = {}
                    for trade in closed: groups.setdefault(key_fn(trade), []).append(float(trade.get("net_pnl") or 0))
                    out = [title]
                    for key, values in sorted(groups.items(), key=lambda item: -sum(item[1])):
                        item = self._summary(values)
                        out.append("• %s: %d صفقة | نجاح %.0f%% | %+.2f USDT" % (key, item["n"], item["wr"], item["net"]))
                    return "\n".join(out)
                await self.send("📊 إحصاءات\n\n" + block("حسب سبب الخروج:", lambda t: t.get("exit_reason") or "?") + "\n\n" +
                    block("حسب الاستراتيجية:", self._strategy_of) + "\n\n" + block("حسب الاتجاه:", lambda t: t.get("side", "?")) +
                    "\n\n" + block("حسب السوق:", lambda t: t.get("source", "?")))
                return
            if command == "/pairs":
                groups = {}
                for trade in closed: groups.setdefault(trade.get("symbol", "?"), []).append(float(trade.get("net_pnl") or 0))
                ranked = sorted(groups.items(), key=lambda item: -sum(item[1]))
                def pair_row(symbol, values):
                    item = self._summary(values)
                    return "%s %s: %+.2f USDT (%d صفقة، نجاح %.0f%%)" % ("🟢" if item["net"] > 0 else "🔴" if item["net"] < 0 else "⚪", symbol, item["net"], item["n"], item["wr"])
                best, worst = ranked[:10], [row for row in ranked[-5:] if row not in ranked[:10]]
                message = "🪙 الأداء حسب العملة\n\n" + "\n".join(pair_row(*row) for row in best)
                if worst: message += "\n\n⬇️ الأضعف:\n" + "\n".join(pair_row(*row) for row in worst)
                await self.send(message)
                return
            tiers = (("< 0.01$", 0, 0.01), ("0.01$ - 1$", 0.01, 1), ("1$ - 100$", 1, 100), ("> 100$", 100, float("inf")))
            groups = {label: [] for label, _, _ in tiers}
            for trade in closed:
                try: price = float(trade.get("entry_price") or 0)
                except (ValueError, TypeError): continue
                for label, low, high in tiers:
                    if low <= price < high:
                        groups[label].append(float(trade.get("net_pnl") or 0)); break
            lines = ["💲 الأداء حسب فئة سعر العملة (عند الدخول)"]
            for label, _, _ in tiers:
                values = groups[label]
                if not values: lines.append("⚪ %s: لا صفقات" % label); continue
                item = self._summary(values)
                lines.append("%s %s: %+.2f USDT (%d صفقة، نجاح %.0f%%، متوسط %+.2f)" % ("🟢" if item["net"] > 0 else "🔴" if item["net"] < 0 else "⚪", label, item["net"], item["n"], item["wr"], item["exp"]))
            lines.append("⚠️ الانزلاق المحاكى قد يكون أقل من الواقع في العملات ضعيفة السيولة.")
            await self.send("\n".join(lines))
            return

        if command == "/count":
            await self.send("عدد المراكز المفتوحة: %s" % len(db.get_open_positions()))
            return

        if command == "/pause":
            engine.set_paused(True)
            await self.send("تم إيقاف فتح مراكز جديدة. متابعة الوقف وإدارة المراكز المفتوحة مستمرة.")
            return

        if command == "/resume":
            engine.set_paused(False)
            await self.send("تم استئناف فتح مراكز المحاكاة وفق شروط الاستراتيجية والمخاطر.")
            return

        if command == "/forceexit":
            if len(args) != 1 or (args[0].lower() != "all" and not args[0].isdigit()):
                await self.send("الاستخدام: /forceexit ID أو /forceexit all")
                return
            positions = db.get_open_positions()
            if args[0].lower() != "all":
                target_id = int(args[0])
                positions = [p for p in positions if int(p.get("id", -1)) == target_id]
            if not positions:
                await self.send("لم أجد مركزاً مفتوحاً مطابقاً.")
                return
            closed = []
            cache = {}
            for p in positions:
                price = await engine._live_price(p["symbol"], p["source"], cache)
                if price is None:
                    continue
                row = engine.trader.close_position(p["id"], price, "TELEGRAM_FORCE_EXIT")
                if row:
                    closed.append(row)
            if closed:
                await engine._flush_events(closed)
            await self.send("تم إغلاق %s مركز محاكاة. تعذر إغلاق %s لعدم توفر سعر حديث." % (
                len(closed), len(positions) - len(closed),
            ))
            return

        await self.send("أمر غير معروف. أرسل /help لعرض الأوامر.")

    @staticmethod
    def _summary(pnls):
        wins = [value for value in pnls if value > 0]
        losses = [value for value in pnls if value < 0]
        gross_loss = abs(sum(losses))
        return {"n": len(pnls), "wins": len(wins), "losses": len(losses), "net": sum(pnls),
                "wr": len(wins) / len(pnls) * 100 if pnls else 0.0,
                "pf": sum(wins) / gross_loss if gross_loss else None,
                "avg_win": sum(wins) / len(wins) if wins else 0.0,
                "avg_loss": sum(losses) / len(losses) if losses else 0.0,
                "exp": sum(pnls) / len(pnls) if pnls else 0.0}

    def _closed_trades(self, limit=5000):
        return sorted(self._database.get_closed_trades(limit), key=lambda trade: trade.get("closed_at") or "")

    @staticmethod
    def _strategy_of(trade):
        try:
            metadata = trade.get("metadata") or {}
            if isinstance(metadata, str): metadata = json.loads(metadata)
            return (metadata or {}).get("strategy") or "unknown"
        except Exception:
            return "unknown"

    @staticmethod
    def _toggle_keyboard():
        return {"inline_keyboard": [[{"text": "إيقاف / استئناف المحرك", "callback_data": "toggle_pause"}]]}

    async def _handle_callback(self, callback):
        callback_id = callback.get("id")
        message = callback.get("message") or {}
        chat_id = (message.get("chat") or {}).get("id")
        message_id = message.get("message_id")
        data = str(callback.get("data") or "")
        try:
            await self._api("answerCallbackQuery", {"callback_query_id": callback_id}, total_timeout=6)
            if data == "toggle_pause":
                self._engine.set_paused(not self._engine.paused)
                label = "متوقف مؤقتاً" if self._engine.paused else "يعمل"
                await self._api("editMessageText", {"chat_id": chat_id, "message_id": message_id,
                    "text": "تم تغيير حالة المحرك إلى: %s" % label, "reply_markup": self._toggle_keyboard()}, total_timeout=8)
                return
            if data.startswith("close_"):
                try: position_id = int(data.split("_", 1)[1])
                except (ValueError, IndexError):
                    raise ValueError("طلب إغلاق غير صالح")
                position = next((item for item in self._database.get_open_positions() if int(item.get("id", -1)) == position_id), None)
                if not position:
                    result = "الصفقة مغلقة بالفعل أو غير موجودة."
                else:
                    price = await self._engine._live_price(position["symbol"], position["source"])
                    if price is None:
                        result = "لا يتوفر سعر حي الآن؛ لم يتم الإغلاق. حاول لاحقاً."
                    else:
                        closed = self._engine.trader.close_position(position_id, price, "MANUAL_TELEGRAM")
                        result = "تم إغلاق %s يدوياً. صافي الربح: %+.2f USDT" % (closed.get("symbol", ""), float(closed.get("net_pnl") or 0)) if closed else "تعذر إغلاق الصفقة."
                await self._api("editMessageText", {"chat_id": chat_id, "message_id": message_id, "text": result}, total_timeout=8)
        except Exception as exc:
            log.warning("Telegram callback failed: %s", exc)
            if chat_id and message_id:
                await self._api("editMessageText", {"chat_id": chat_id, "message_id": message_id,
                    "text": "تعذر تنفيذ الطلب؛ راجع حالة المحرك وحاول مجدداً."}, total_timeout=8)

    async def notify_trade_opened(self, position):
        p = position or {}
        await self.send("🟢 AI-QUANT-X | PAPER TRADE OPENED\nSymbol: %s\nSide: %s\nEntry: %s\nQuantity: %s\nStop: %s\nTarget: %s" %
            (p.get("symbol", "-"), p.get("side", "-"), p.get("entry_price", "-"), p.get("quantity", "-"), p.get("stop_price", "-"), p.get("target_price", "-")),
            reply_markup={"inline_keyboard": [[{"text": "❌ إغلاق الصفقة", "callback_data": "close_%s" % p.get("id")}]]})

    async def notify_trade_closed(self, trade):
        p = trade or {}
        await self.send("🔴 AI-QUANT-X | PAPER TRADE CLOSED\nSymbol: %s\nSide: %s\nExit: %s\nPnL: %s\nReason: %s" %
            (p.get("symbol", "-"), p.get("side", "-"), p.get("exit_price", "-"), p.get("pnl", p.get("net_pnl", "-")), p.get("exit_reason", "-")))

    async def notify_event(self, event):
        await self.send("⚠️ AI-QUANT-X | PAPER EVENT\n%s" % str(event)[:3500])
