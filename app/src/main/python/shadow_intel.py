"""Shadow mode: run the advisory engines next to every analysis and LOG their output, without influencing any decision.

The log (table `intel_log`) lets us measure, on real forward data, whether regime / volatility / reversal calls were
useful before anyone considers wiring them into the strategy. Any failure here is swallowed and logged at debug level;
it can never change a signal, a position or the accounting.
"""
import logging

import data_quality
import market_regime
import reversal_engine
import volatility_engine

log = logging.getLogger(__name__)

INTERVAL_MS = {"15m": 900000, "1h": 3600000, "4h": 14400000}


def evaluate(df, interval="1h"):
    """Pure: returns one flat dict describing what each engine says about the last CLOSED candle."""
    ms = INTERVAL_MS.get(interval)
    q = data_quality.assess(df, ms, None, min_rows=60)
    reg = market_regime.classify(df, ms)
    vol = volatility_engine.detect(df, ms)
    rev = reversal_engine.assess(df, ms)
    return {"data_quality": q["status"], "regime": reg["regime"], "volatility_state": reg["volatility_state"],
            "regime_strength": reg["strength"], "vol_event": vol["event"], "vol_direction": vol["direction"],
            "reversal_stage": rev["stage"], "reversal_direction": rev["direction"],
            "evidence": "; ".join((rev["evidence"] + vol["evidence"])[:6])[:400],
            "candle_ts": int(df["timestamp"].iloc[-1]) if df is not None and len(df) and "timestamp" in df.columns else None,
            "close": float(df["close"].iloc[-1]) if df is not None and len(df) and "close" in df.columns else None}


def record(db, symbol, source, interval, df):
    """Evaluate and store. Never raises."""
    try:
        row = evaluate(df, interval)
        if row["candle_ts"] is None:
            return row                     # no candle at all: nothing worth storing (and no key to de-duplicate on)
        db.add_intel(symbol, source, interval, row)
        return row
    except Exception as exc:               # noqa: BLE001 - shadow mode must never affect trading
        log.debug("Shadow intel skipped for %s/%s: %s", source, symbol, exc)
        return None
