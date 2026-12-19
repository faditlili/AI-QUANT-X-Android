"""In-process API adapter for the unmodified original AI-QUANT-X Pro dashboard.

The Android WebView serves the original HTML/CSS/JS assets and routes same-origin
/api requests here. No HTTP listener, FastAPI server, or localhost port is used.
"""
from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

import accounting


def _f(value, default=0.0):
    try:
        number = float(value)
        return number if number == number and abs(number) != float("inf") else default
    except (TypeError, ValueError):
        return default


def _epoch(value):
    try:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return int(moment.timestamp())
    except Exception:
        return 0


def _meta(row):
    raw = row.get("metadata")
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw or "{}")
    except Exception:
        return {}


def _response(status, body):
    return {"status": int(status), "body": body}



def _bt2_backtest_report(frame, symbol, strategies, funding):
    """Run a bounded BT2 candidate set on the same fixed historical window."""
    import hashlib
    import json
    import config
    from bt2.execution import ExecCfg
    from bt2.strategy_adapter import run_bt2_candidate_experiments

    warmup = 120
    start_index = warmup + 1
    if len(frame) <= start_index + 49:
        return "BT2 skipped: at least 171 aligned hourly candles are required."

    timestamps = frame["timestamp"].to_numpy(dtype="int64")
    deltas = timestamps[1:] - timestamps[:-1]
    if len(deltas) == 0 or (deltas != deltas[0]).any():
        return "BT2 skipped: source candles are not one complete regular interval."
    interval_ms = int(deltas[0])
    start_ms, end_ms = int(timestamps[start_index]), int(timestamps[-1])

    funding_events = [
        {"fundingTime": int(item["fundingTime"]), "fundingRate": float(item["fundingRate"])}
        for item in (funding or [])
    ]
    columns = ["timestamp", "open", "high", "low", "close", "volume"]
    candle_rows = [
        [int(row.timestamp), float(row.open), float(row.high), float(row.low),
         float(row.close), float(row.volume)]
        for row in frame[columns].itertuples(index=False)
    ]
    dataset_payload = json.dumps(
        {"candles": candle_rows, "funding": funding_events},
        sort_keys=True, separators=(",", ":"), allow_nan=False,
    )
    dataset_sha256 = hashlib.sha256(dataset_payload.encode("utf-8")).hexdigest()

    execution = ExecCfg()
    strategy_set = list(strategies or config.STRATEGIES)
    rsi_values = sorted({max(2, int(config.RSI_PERIOD)), max(2, int(config.RSI_PERIOD) + 4)})
    ema_values = sorted({max(2, int(config.EMA_FAST)), max(2, int(config.EMA_FAST) + 3)})
    param_grid = {
        "strategies": [strategy_set],
        "rsi_period": rsi_values,
        "ema_fast": ema_values,
    }
    cost_model = {
        "source": "futures",
        "fee_rate": accounting.fee_rate("futures", execution.fee),
        "slippage_bps": config.SLIPPAGE_BPS if execution.slippage_bps is None else execution.slippage_bps,
        "impact_coeff": execution.impact_coeff,
        "max_participation": execution.max_participation,
        "leverage": config.FUTURES_LEVERAGE,
        "risk_pct": config.RISK_PER_TRADE_PCT,
        "max_hold_bars": 24,
        "funding_event_count": len(funding_events),
    }
    metadata = {
        "dataset_sha256": dataset_sha256,
        "symbols": [symbol],
        "evaluation_start_ms": start_ms,
        "evaluation_end_ms": end_ms,
        "bar_interval_ms": interval_ms,
        "return_unit": "simple_net_return",
        "no_position_return": 0,
        "cost_model": cost_model,
    }
    result = run_bt2_candidate_experiments(
        {symbol: frame}, param_grid, start_ms, end_ms, metadata,
        source="futures",
        initial=config.INITIAL_BALANCE,
        leverage=config.FUTURES_LEVERAGE,
        funding={symbol: funding_events},
        execution=execution,
        bar_interval_ms=interval_ms,
        warmup=warmup,
    )
    validation = result["validation"]
    if not validation["complete"]:
        return "BT2 ledger rejected: " + "; ".join(validation["reasons"][:4])

    lines = [
        "BT2 event-driven simulation: %d candidates | %d aligned hourly observations"
        % (validation["candidate_count"], validation["n_observations"]),
    ]
    for candidate in result["ledger"]["candidates"]:
        params = candidate.get("params", {})
        if candidate.get("status") == "evaluated":
            lines.append(
                "%s: net %+.2f%% | trades %d | RSI %s | EMA %s"
                % (candidate["candidate_id"], candidate["score"] * 100.0,
                   candidate["n_trades"], params.get("rsi_period"), params.get("ema_fast"))
            )
        else:
            lines.append("%s: %s — %s" % (
                candidate.get("candidate_id", "candidate"),
                candidate.get("status", "failed"),
                candidate.get("failure_reason", "no detail"),
            ))
    lines.append("BT2 candidates share one fixed data window and cost model; no strategy is auto-selected or applied.")
    return "\n".join(lines)


async def _dispatch(path, method, bridge):
    engine, db = bridge._engine, bridge._database
    if engine is None or db is None or not engine.running:
        return _response(503, {"error": "Paper engine is not running"})

    parsed = urlsplit(path)
    route = parsed.path
    query = {key: values[-1] for key, values in parse_qs(parsed.query).items()}
    method = str(method or "GET").upper()

    if method == "GET" and route == "/api/pro/market-intelligence":
        # Read-only public ticker aggregation; this endpoint never feeds trading decisions.
        from market_intelligence import summarize_tickers
        async def source_snapshot(source):
            try:
                tickers = await asyncio.wait_for(engine.market.get_tickers_24h(source), timeout=5)
                return summarize_tickers(source, tickers)
            except Exception as exc:
                return {"source": source, "generated_at": int(datetime.now(timezone.utc).timestamp()),
                        "status": "UNAVAILABLE", "scope": "unknown", "sample_size": 0,
                        "invalid_records": None, "excluded_non_usdt": None,
                        "advances": None, "declines": None, "unchanged": None,
                        "breadth_pct": None, "breadth_state": "UNKNOWN",
                        "quote_volume_total": None, "heatmap": [], "gainers": [], "losers": [],
                        "error": type(exc).__name__}
        spot, futures = await asyncio.gather(source_snapshot("spot"), source_snapshot("futures"))
        try:
            integrity = engine.market.integrity_snapshot()
            if not isinstance(integrity, dict):
                integrity = {}
        except Exception:
            integrity = {}
        return _response(200, {
            "generated_at": int(datetime.now(timezone.utc).timestamp()),
            "mode": "READ_ONLY_MARKET_MONITORING",
            "sources": {"spot": spot, "futures": futures},
            "coverage": await asyncio.to_thread(engine.coverage_report) if hasattr(engine, "coverage_report") else {},
            "data_confidence": {
                "status": integrity.get("status", "UNKNOWN"),
                "observed_series": integrity.get("observed_series", 0),
                "counts": integrity.get("counts", {}),
                "scope": "observed_series_only",
            },
            "limitations": [
                "Breadth uses valid USDT tickers returned by the selected exchange endpoint.",
                "Ticker breadth is not a full market-regime classification.",
                "Sector rotation is unavailable without a trustworthy asset taxonomy.",
            ],
        })

    if method == "GET" and route == "/api/pro/overview":
        portfolio = await asyncio.to_thread(db.get_portfolio)
        risk = await asyncio.to_thread(engine.risk.get_risk_status)
        positions = await asyncio.to_thread(db.get_open_positions)
        mapped = []
        for pos in positions:
            live_price = await engine._live_price(pos["symbol"], pos["source"])
            price_is_live = _f(live_price, 0.0) > 0
            price = _f(live_price) if price_is_live else _f(pos.get("mark_price"), _f(pos.get("entry_price")))
            entry, qty = _f(pos["entry_price"]), _f(pos["quantity"])
            sign = 1 if pos["side"] == "LONG" else -1
            pnl = accounting.gross_pnl(pos["side"], entry, price, qty)
            first_stop = _f(pos.get("initial_stop")) or _f(pos.get("stop_price"))
            unit_risk = abs(entry - first_stop)
            margin = _f(pos.get("margin_used"))
            meta = _meta(pos)
            mapped.append({
                "id": pos["id"], "symbol": pos["symbol"], "source": pos["source"], "side": pos["side"],
                "entry": entry, "price": price, "price_is_live": price_is_live,
                "stop": _f(pos.get("stop_price")), "target": _f(pos.get("target_price")),
                "qty": qty, "margin": margin, "fees": _f(pos.get("fees_total")),
                "risk": _f(pos.get("risk_amount")), "risk_initial": _f(pos.get("initial_risk")),
                "initial_stop": first_stop, "pnl": pnl, "realized_partial": _f(pos.get("partial_pnl")),
                "funding": _f(pos.get("funding_paid")), "leverage": _f(pos.get("leverage"), 1.0),
                "liquidation": pos.get("liquidation_price"), "scaled_out": bool(pos.get("scale_out_done")),
                "pnl_pct": pnl / margin * 100 if margin else 0.0,
                "r": (price - entry) * sign / unit_risk if unit_risk else 0.0,
                "opened": _epoch(pos.get("opened_at")),
                "strategy": pos.get("strategy") or meta.get("strategy"),
                "score": meta.get("score"), "regime": meta.get("regime"),
            })
        # The database portfolio snapshot uses its last persisted marks. For this
        # dashboard response, recompute only the displayed gross floating PnL from
        # the exact prices above so the aggregate and position cards cannot disagree.
        # This is presentation-only: it does not write marks or alter risk/accounting.
        portfolio = dict(portfolio)
        live_unrealized = sum(_f(item.get("pnl")) for item in mapped)
        portfolio["unrealized_pnl"] = live_unrealized
        portfolio["equity"] = (
            _f(portfolio.get("cash_balance"))
            + _f(portfolio.get("open_margin"))
            + live_unrealized
        )
        breadth = None
        try:
            breadth = await asyncio.wait_for(engine.market.get_market_breadth("futures"), 4)
        except Exception:
            pass
        import config
        return _response(200, {
            "now": int(datetime.now(timezone.utc).timestamp()), "portfolio": portfolio,
            "initial": _f(await asyncio.to_thread(db.get_state, "initial_balance", config.INITIAL_BALANCE)),
            "risk": risk, "perf": await asyncio.to_thread(db.get_performance), "status": await asyncio.to_thread(engine.get_status),
            "breadth": breadth, "positions": mapped,
        })

    if method == "GET" and route == "/api/pro/equity":
        history = await asyncio.to_thread(db.equity_history, 2000)
        points = [{"t": _epoch(row["created_at"]), "v": _f(row["equity"])} for row in history]
        if len(points) > 400:
            step = len(points) / 400.0
            points = [points[int(i * step)] for i in range(400)] + [points[-1]]
        return _response(200, points)

    if method == "GET" and route == "/api/pro/history":
        out = []
        for trade in await asyncio.to_thread(db.get_recent_trades, 300):
            if trade["status"] != "CLOSED":
                continue
            meta = _meta(trade)
            risk = _f(trade.get("initial_risk")) or _f(trade.get("risk_amount"))
            net = _f(trade.get("net_pnl"))
            out.append({
                "id": trade["id"], "symbol": trade["symbol"], "source": trade["source"],
                "side": trade["side"], "entry": _f(trade.get("entry_price")),
                "exit": _f(trade.get("exit_price")), "pnl": net,
                "gross": _f(trade.get("gross_pnl")), "fees": _f(trade.get("fees_total")),
                "funding": _f(trade.get("funding_paid")), "r": net / risk if risk else 0.0,
                "reason": trade.get("exit_reason") or "", "opened": _epoch(trade.get("opened_at")),
                "closed": _epoch(trade.get("closed_at")),
                "strategy": trade.get("strategy") or meta.get("strategy") or "-",
            })
        return _response(200, out)

    if method == "GET" and route == "/api/pro/signals":
        rows = await asyncio.to_thread(db.get_recent_decisions, 500)
        return _response(200, [{
            "symbol": row["symbol"], "source": row["source"], "action": row["action"],
            "score": _f(row["score"]), "reason": row.get("reason") or "",
            "t": _epoch(row.get("created_at")),
        } for row in rows])

    if method == "GET" and route == "/api/pro/system":
        import config, brain
        blocked, why = False, ""
        try:
            blocked, why = await asyncio.to_thread(engine.risk.protection_status)
        except Exception:
            pass
        health = {}
        for name in config.STRATEGIES:
            try:
                health[name] = bool(engine.risk.brain.is_strategy_healthy(name))
            except Exception:
                health[name] = True
        engine_status = await asyncio.to_thread(engine.get_status)
        try:
            from ml_filter import model_summary
            ml = await asyncio.to_thread(model_summary)
        except Exception:
            ml = {"present": False, "valid": False, "accuracy": 0.0,
                  "baseline": 0.0, "age_hours": None, "rows": 0}
        ml_state = engine_status.get("ml", {}) if isinstance(engine_status, dict) else {}
        ml.update({
            "requested": bool(ml_state.get("requested", False)),
            "available": bool(ml_state.get("available", False)),
            "enabled": bool(ml_state.get("enabled", False)),
            "reason": ml_state.get("reason", "status unavailable"),
        })
        return _response(200, {
            "version": config.APP_VERSION, "status": engine_status,
            "ml": ml, "protection": {"blocked": bool(blocked), "reason": why},
            "strategies": health, "symbols": len(config.SYMBOLS),
            "scan_every": config.SCAN_INTERVAL_SECONDS, "storage": await asyncio.to_thread(db.storage_info),
            "integrity": await asyncio.to_thread(db.integrity_report),
            "telegram": bool(config.TELEGRAM_TOKEN and config.TELEGRAM_ADMIN_ID),
            "risk": {"per_trade": config.RISK_PER_TRADE_PCT,
                     "per_trade_cap": round(brain.max_risk_pct(), 2),
                     "portfolio": config.MAX_PORTFOLIO_RISK_PCT,
                     "daily_limit": config.DAILY_LOSS_LIMIT_PCT,
                     "max_drawdown": config.MAX_DRAWDOWN_PCT,
                     "max_positions": config.MAX_OPEN_POSITIONS},
            "auto": {"strategy": await asyncio.to_thread(db.get_state, "auto_strategy"),
                     "rsi": await asyncio.to_thread(db.get_state, "auto_rsi"),
                     "ema": await asyncio.to_thread(db.get_state, "auto_ema")},
        })

    if method == "GET" and route == "/api/live_tickers":
        import config
        tickers = await engine.market.get_tickers_24h("futures")
        out = []
        for symbol in list(config.SYMBOLS):
            if symbol in tickers:
                row = tickers[symbol]
                out.append({"symbol": symbol.replace("USDT", ""),
                            "price": row["last_price"],
                            "change": round(row["change_percent"], 2),
                            "volume": row.get("quote_volume")})
        return _response(200, out)

    if method == "GET" and route == "/api/market_klines":
        symbol = str(query.get("symbol", "BTCUSDT")).upper()
        interval = query.get("interval", "15m")
        source = query.get("source", "futures")
        if not re.fullmatch(r"[A-Z0-9]{3,20}", symbol) or interval not in {"1m", "5m", "15m", "30m", "1h", "4h", "1d"} or source not in {"spot", "futures"}:
            return _response(400, {"error": "invalid symbol, interval or source"})
        frame = await engine.market.get_klines(symbol, interval, 100, source)
        return _response(200, [{"time": int(row.timestamp) // 1000,
                                "open": float(row.open), "high": float(row.high),
                                "low": float(row.low), "close": float(row.close)}
                               for row in frame.itertuples()])

    if method == "POST" and route == "/api/toggle_pause":
        await asyncio.to_thread(engine.set_paused, not engine.paused)
        return _response(200, {"success": True, "paused": engine.paused})

    if method == "POST" and route.startswith("/api/close_position/"):
        try:
            pos_id = int(route.rsplit("/", 1)[1])
        except (TypeError, ValueError):
            return _response(400, {"success": False, "error": "Invalid position id"})
        pos = await asyncio.to_thread(db.get_position, pos_id)
        if not pos or pos["status"] != "OPEN":
            return _response(404, {"success": False, "error": "Not found"})
        price = await engine._live_price(pos["symbol"], pos["source"])
        if not price:
            return _response(503, {"success": False, "error": "No live price available"})
        row = await asyncio.to_thread(engine.trader.close_position, pos_id, price, "MANUAL_UI")
        if not row:
            return _response(409, {"success": False, "error": "Position already closed"})
        await engine._flush_events([row])
        return _response(200, {"success": True, "net_pnl": row["net_pnl"]})

    if method == "POST" and route == "/api/run_backtest":
        import config
        symbol = str(query.get("symbol", "BTCUSDT")).upper()
        strategy = str(query.get("strategy", "all"))
        if not re.fullmatch(r"[A-Z0-9]{3,20}", symbol):
            return _response(400, {"success": False, "error": "Invalid symbol"})
        if strategy != "all" and strategy not in config.STRATEGIES:
            return _response(400, {"success": False, "error": "Invalid strategy"})
        frame = await engine.market.fetch_history(symbol, "1h", "futures", min(config.BACKTEST_CANDLES, 1500))
        if frame.empty:
            return _response(502, {"success": False, "error": "Failed to fetch history"})
        funding = None
        try:
            funding = await engine.market.fetch_funding_range(symbol, int(frame["timestamp"].iloc[0]), int(frame["timestamp"].iloc[-1]))
        except Exception:
            pass
        from backtest import run_backtest, run_walk_forward, format_report
        strategies = None if strategy == "all" else [strategy]
        report = await asyncio.to_thread(run_backtest, frame, strategies, "futures", symbol=symbol, funding=funding)
        result_text = format_report(symbol, report, "1h")
        try:
            walk = await asyncio.to_thread(run_walk_forward, frame, strategies, "futures")
            result_text += "\nWalk-forward (out-of-sample, %d/%d folds profitable): " % (walk["profitable_folds"], len(walk["folds"])) + " | ".join("%+.1f%% (%d)" % (fold["return_pct"], fold["trades"]) for fold in walk["folds"])
        except ValueError as exc:
            result_text += "\nWalk-forward skipped: %s" % exc
        try:
            bt2_text = await asyncio.to_thread(_bt2_backtest_report, frame, symbol, strategies, funding)
            result_text += "\n\n" + bt2_text
        except Exception as exc:
            result_text += "\n\nBT2 skipped safely: %s" % (str(exc) or type(exc).__name__)
        return _response(200, {"success": True, "report": result_text})

    if method == "POST" and route == "/api/auto_tune":
        from optimizer import run_auto_tune
        symbol = str(query.get("symbol", "BTCUSDT")).upper()
        if not re.fullmatch(r"[A-Z0-9]{3,20}", symbol):
            return _response(400, {"success": False, "error": "Invalid symbol"})
        result = await run_auto_tune(db, engine.market, symbol)
        return _response(200, result)

    if method == "POST" and route == "/api/auto_tune/apply":
        from optimizer import apply_auto_tune
        result = apply_auto_tune(db, query.get("strategy", ""), query.get("rsi"), query.get("ema"))
        return _response(200, result)

    if method == "POST" and route == "/api/auto_tune/revert":
        from optimizer import revert_auto_tune
        return _response(200, revert_auto_tune(db))

    return _response(404, {"error": "Not found"})


def dispatch(path, method="GET"):
    import android_bridge
    try:
        response = android_bridge._submit(_dispatch(path, method, android_bridge), timeout=240)
    except TimeoutError as exc:
        response = _response(504, {"error": str(exc)})
    except Exception as exc:
        response = _response(500, {"error": "%s: %s" % (type(exc).__name__, exc)})
    return json.dumps(response, ensure_ascii=False, default=str, separators=(",", ":"))
