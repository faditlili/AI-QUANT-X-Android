"""Bridge historical strategy signals into the event-driven BT2 simulator.

The adapter keeps indicator warm-up outside the scored window, generates signals
only from completed bars, and lets BT2 execute each signal at the following open.
It returns one portfolio-level net return for every bar in the inclusive window.
"""
import math
import numbers

import numpy as np

import config
import backtest as legacy_research
from bt2.engine import SimCfg, simulate
from bt2.execution import ExecCfg
from bt2.experiment_runner import run_candidate_experiments
from indicators import param_override, snapshot, direction
from strategies import select_signal
from timestamp_utils import integer_vector
from volume_anomaly import volume_anomaly_series


_ALLOWED_PARAMS = {"strategies", "rsi_period", "ema_fast", "risk_pct", "max_hold"}


def evaluate_bt2_candidate(
    frames,
    start,
    end,
    params,
    *,
    source="futures",
    initial=None,
    leverage=None,
    funding=None,
    execution=None,
    bar_interval_ms=None,
    warmup=120,
):
    """Generate historical signals and evaluate them with BT2 on [start, end].

    start and end are inclusive candle-open UTC milliseconds. At least one
    preceding signal bar plus warmup bars are required for causal indicators.
    """
    if not isinstance(frames, dict) or not frames:
        raise ValueError("frames must be a non-empty symbol-to-frame mapping")
    if not isinstance(params, dict):
        raise ValueError("params must be a mapping")
    unknown = set(params) - _ALLOWED_PARAMS
    if unknown:
        raise ValueError("unsupported candidate parameters: %s" % ", ".join(sorted(unknown)))
    for value, name in ((start, "start"), (end, "end"), (warmup, "warmup")):
        if isinstance(value, bool) or not isinstance(value, numbers.Integral):
            raise ValueError("%s must be an integer" % name)
    if end <= start or warmup < 1:
        raise ValueError("end must exceed start and warmup must be positive")

    enabled = params.get("strategies", config.STRATEGIES)
    if not isinstance(enabled, (list, tuple)) or not enabled or any(
        not isinstance(name, str) or name not in ("trend", "mean_reversion", "breakout", "dip_buyer")
        for name in enabled
    ):
        raise ValueError("strategies must be a non-empty list of supported strategy names")
    rsi_period = params.get("rsi_period")
    ema_fast = params.get("ema_fast")
    for value, name in ((rsi_period, "rsi_period"), (ema_fast, "ema_fast")):
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, numbers.Integral) or value < 2
        ):
            raise ValueError("%s must be an integer >= 2" % name)
    risk_pct = params.get("risk_pct")
    if risk_pct is not None and (
        isinstance(risk_pct, bool) or not isinstance(risk_pct, numbers.Real)
        or not math.isfinite(float(risk_pct)) or not 0 < float(risk_pct) <= 10
    ):
        raise ValueError("risk_pct must be finite and in (0, 10]")
    max_hold = params.get("max_hold", 24)
    if isinstance(max_hold, bool) or not isinstance(max_hold, numbers.Integral) or max_hold < 1:
        raise ValueError("max_hold must be a positive integer")

    # Reject misaligned source data before indicator preparation. Silent
    # timestamp intersection would hide missing symbol observations.
    symbols = list(frames)
    first = frames[symbols[0]]
    if "timestamp" not in getattr(first, "columns", ()):
        raise ValueError("every frame must include timestamp")
    raw_ts = integer_vector(first["timestamp"], "source timestamps")
    if len(raw_ts) < 3 or np.any(np.diff(raw_ts) <= 0):
        raise ValueError("timestamps must be strictly increasing")
    for symbol in symbols[1:]:
        frame = frames[symbol]
        if "timestamp" not in getattr(frame, "columns", ()):
            raise ValueError("every frame must include timestamp")
        if not np.array_equal(integer_vector(frame["timestamp"], symbol + " timestamps"), raw_ts):
            raise ValueError("all symbols must share identical timestamps")

    start_idx = int(np.searchsorted(raw_ts, int(start)))
    end_idx = int(np.searchsorted(raw_ts, int(end)))
    if (start_idx >= len(raw_ts) or end_idx >= len(raw_ts)
            or int(raw_ts[start_idx]) != int(start) or int(raw_ts[end_idx]) != int(end)):
        raise ValueError("evaluation start and end must exactly match candle timestamps")
    if start_idx < warmup + 1:
        raise ValueError("evaluation window needs warmup bars and one preceding signal bar")
    if end_idx <= start_idx:
        raise ValueError("evaluation window must contain at least two observations")

    with param_override(rsi=rsi_period, ema_fast=ema_fast):
        # Reuse audited indicator and higher-timeframe context construction,
        # but use BT2 rather than the legacy execution/accounting engine.
        inds = legacy_research._prepare(frames, int(warmup), interval_ms=bar_interval_ms)
        ts = inds[symbols[0]]["timestamp"].to_numpy(dtype=np.int64)
        if not np.array_equal(ts, raw_ts):
            raise ValueError("indicator preparation changed the source timestamp grid")
        base_ms = int(np.median(np.diff(ts)))
        arrays = {}
        for symbol, ind in inds.items():
            arrays[symbol] = {
                "ind": ind,
                "atr": ind["atr"].to_numpy(dtype=float),
                "htf": legacy_research._htf_directions(ind, ts, base_ms),
                "va": volume_anomaly_series(ind),
            }

        compass = None
        if config.USE_BTC_COMPASS and all(s in arrays for s in config.DIRECTION_SYMBOLS):
            directions = [
                np.asarray([direction(snapshot(arrays[s]["ind"], i)) for i in range(len(ts))])
                for s in config.DIRECTION_SYMBOLS
            ]
            compass = np.where(
                np.all([d == "BULLISH" for d in directions], axis=0), "BULLISH",
                np.where(np.all([d == "BEARISH" for d in directions], axis=0), "BEARISH", "NEUTRAL"),
            )

        events = []
        # A signal on the bar before start may enter at the first scored open.
        # No earlier event can create a position inside the evaluation window.
        for i in range(max(int(warmup), start_idx - 1), end_idx):
            for symbol in symbols:
                a = arrays[symbol]
                atr = a["atr"][i]
                if not np.isfinite(atr) or atr <= 0:
                    continue
                snap = snapshot(a["ind"], i)
                ctx = {
                    "source": source,
                    "symbol": symbol,
                    "primary": snap,
                    "dirs": [direction(snap), a["htf"][i]],
                    "news_risk": 0.0,
                    "hour_utc": int((ts[i] // 3600000) % 24),
                    "vol_anomaly": a["va"][i],
                    "compass": compass[i] if compass is not None else None,
                }
                signal = select_signal(ctx, enabled)
                if signal.get("action") == "HOLD":
                    continue
                side = signal.get("side")
                if side not in ("LONG", "SHORT"):
                    raise ValueError("actionable strategy signal must include LONG or SHORT side")
                stop_mult, rr = float(signal["stop_mult"]), float(signal["rr"])
                if not math.isfinite(stop_mult) or not math.isfinite(rr) or stop_mult <= 0 or rr <= 0:
                    raise ValueError("strategy stop_mult and rr must be finite and positive")
                stop_distance = float(atr) * stop_mult
                events.append({
                    "symbol": symbol,
                    "t0": i,
                    "side": side,
                    "sl_dist": stop_distance,
                    "tp_dist": stop_distance * rr,
                    "strategy": signal.get("strategy"),
                    "regime": signal.get("regime"),
                    "score": float(signal.get("score", 0.0)),
                })

    sim_cfg = SimCfg(
        initial=initial,
        source=source,
        leverage=leverage,
        risk_pct=risk_pct,
        max_hold=int(max_hold),
        execution=execution if execution is not None else ExecCfg(),
        funding=funding,
        bar_interval_ms=bar_interval_ms,
    )
    result = simulate(frames, events, cfg=sim_cfg)
    returns = result["net_returns"][start_idx:end_idx + 1]
    timestamps = result["bar_timestamps_ms"][start_idx:end_idx + 1]
    if len(returns) != end_idx - start_idx + 1 or len(timestamps) != len(returns):
        raise ValueError("BT2 did not return a complete evaluation-window stream")
    compounded = math.prod(1.0 + float(value) for value in returns) - 1.0
    trade_count = sum(
        1 for trade in result["trades"]
        if start_idx <= int(trade["entry_bar"]) <= end_idx
    )
    return {
        "score": float(compounded),
        "n_trades": int(trade_count),
        "timestamps_ms": timestamps,
        "net_returns": returns,
        "simulation": result,
    }


def run_bt2_candidate_experiments(
    frames, param_grid, start, end, metadata, **simulation_options
):
    """Run the fixed-window ledger runner directly against the BT2 adapter.

    The same frames, execution settings, and evaluation window are shared by
    every candidate. Dataset/configuration provenance remains caller-supplied
    in metadata and must describe the exact inputs used for this run.
    """
    if not isinstance(frames, dict) or not frames:
        raise ValueError("frames must be a non-empty symbol-to-frame mapping")
    if not isinstance(metadata, dict):
        raise ValueError("metadata must be a mapping")
    if metadata.get("symbols") != list(frames):
        raise ValueError("ledger metadata symbols must exactly match the frame universe and order")
    if metadata.get("evaluation_start_ms") != start or metadata.get("evaluation_end_ms") != end:
        raise ValueError("ledger metadata evaluation window must match the requested window")
    if not isinstance(metadata.get("cost_model"), dict) or not metadata["cost_model"]:
        raise ValueError("ledger metadata must describe the shared execution cost model")

    first = frames[next(iter(frames))]
    timestamps = integer_vector(first["timestamp"], "source timestamps")
    deltas = np.diff(timestamps)
    if len(deltas) == 0 or np.any(deltas != deltas[0]):
        raise ValueError("source timestamps must form one regular interval")
    actual_interval = int(deltas[0])
    declared_interval = simulation_options.get("bar_interval_ms")
    if declared_interval is None:
        declared_interval = actual_interval
    if metadata.get("bar_interval_ms") != declared_interval or declared_interval != actual_interval:
        raise ValueError("ledger metadata bar interval must match the source timeframe")

    def evaluate(window_start, window_end, params):
        return evaluate_bt2_candidate(
            frames, window_start, window_end, params, **simulation_options
        )

    return run_candidate_experiments(evaluate, param_grid, start, end, metadata)
