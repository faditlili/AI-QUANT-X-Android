"""Fixed-window, all-candidate BT2 experiment collection.

Runs every supplied parameter configuration over the same interval.
This module does not select a winner or calculate DSR/PBO.
"""
import hashlib
import itertools
import json
import math
import numbers

from .experiment_ledger import validate_experiment_ledger


def _canonical_config(params):
    try:
        return json.dumps(params, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("candidate params must be finite JSON-compatible data") from exc


def _valid_stream(result):
    timestamps = result.get("timestamps_ms", result.get("bar_timestamps_ms"))
    returns = result.get("net_returns")
    if not isinstance(timestamps, list) or not isinstance(returns, list):
        raise ValueError("candidate must return timestamps_ms and net_returns lists")
    if len(timestamps) != len(returns) or len(timestamps) < 2:
        raise ValueError("candidate return stream must have matching arrays with >= 2 observations")
    return timestamps, returns


def run_candidate_experiments(evaluate, param_grid, start, end, metadata):
    """Evaluate every grid candidate on one fixed inclusive UTC-ms window.

    The callback must return score, n_trades, timestamps_ms (or
    bar_timestamps_ms), and net_returns. Failed attempts are retained.
    Missing streams are never imputed and keep the ledger incomplete.
    """
    if not callable(evaluate):
        raise ValueError("evaluate must be callable")
    if not isinstance(param_grid, dict) or not param_grid:
        raise ValueError("param_grid must be a non-empty mapping")
    names = list(param_grid)
    choices = []
    for name in names:
        values = param_grid[name]
        if not isinstance(values, (list, tuple)) or not values:
            raise ValueError("each parameter must have a non-empty list or tuple")
        choices.append(values)
    if isinstance(start, bool) or not isinstance(start, numbers.Integral):
        raise ValueError("start must be integer UTC milliseconds")
    if (isinstance(end, bool) or not isinstance(end, numbers.Integral)
            or end <= start):
        raise ValueError("end must be integer UTC milliseconds greater than start")
    if not isinstance(metadata, dict):
        raise ValueError("metadata must be a mapping")

    # Reject duplicate configurations before any expensive evaluation starts.
    seen_config_hashes = set()
    for combination in itertools.product(*choices):
        params = dict(zip(names, combination))
        config_hash = hashlib.sha256(_canonical_config(params).encode("utf-8")).hexdigest()
        if config_hash in seen_config_hashes:
            raise ValueError("parameter grid contains duplicate candidate configurations")
        seen_config_hashes.add(config_hash)

    candidates = []
    for index, combination in enumerate(itertools.product(*choices)):
        params = dict(zip(names, combination))
        config_hash = hashlib.sha256(_canonical_config(params).encode("utf-8")).hexdigest()
        candidate = {
            "candidate_id": "candidate-%04d-%s" % (index, config_hash[:12]),
            "config_sha256": config_hash,
            "params": params,
        }
        result = None
        try:
            result = evaluate(int(start), int(end), params)
            if not isinstance(result, dict):
                raise ValueError("evaluator must return a mapping")
            timestamps, returns = _valid_stream(result)
            score = result.get("score")
            trades = result.get("n_trades")
            if isinstance(score, bool):
                raise ValueError("score must be finite")
            try:
                score = float(score)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError("score must be finite") from exc
            if not math.isfinite(score):
                raise ValueError("score must be finite")
            if (isinstance(trades, bool) or not isinstance(trades, numbers.Integral)
                    or trades < 0):
                raise ValueError("n_trades must be a non-negative integer")
            candidate.update({
                "status": "evaluated", "score": score, "n_trades": int(trades),
                "timestamps_ms": timestamps, "net_returns": returns,
            })
        except KeyboardInterrupt:
            candidate.update({
                "status": "aborted",
                "failure_reason": "experiment interrupted by KeyboardInterrupt",
            })
        except Exception as exc:
            candidate.update({
                "status": "failed",
                "failure_reason": str(exc) or type(exc).__name__,
            })
            if isinstance(result, dict):
                try:
                    timestamps, returns = _valid_stream(result)
                except ValueError:
                    pass
                else:
                    candidate.update({"timestamps_ms": timestamps, "net_returns": returns})
        candidates.append(candidate)
        if candidate["status"] == "aborted":
            break

    ledger = {"metadata": dict(metadata), "candidates": candidates}
    return {"ledger": ledger, "validation": validate_experiment_ledger(ledger)}
