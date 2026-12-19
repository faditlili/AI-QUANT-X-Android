"""Auditable, fail-closed contract for aligned BT2 experiment return streams.

Callers must supply one net portfolio return per UTC bar for every attempted
candidate, including zero returns when no position is held. Missing streams
are never imputed and incomplete ledgers cannot produce a matrix.
"""
import hashlib
import json
import math
import numbers
import re


_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_STATUSES = {"evaluated", "failed", "discarded", "aborted"}


def _is_sha256(value):
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def _timestamp(value, name):
    if isinstance(value, bool) or not isinstance(value, numbers.Integral):
        raise ValueError("%s must contain integer UTC milliseconds" % name)
    value = int(value)
    if value < 0 or value > 2**63 - 1:
        raise ValueError("%s must contain non-negative int64 milliseconds" % name)
    return value


def _return(value, name):
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise ValueError("%s must contain finite simple net returns" % name)
    value = float(value)
    if not math.isfinite(value) or value < -1.0:
        raise ValueError("%s must contain finite simple net returns >= -1" % name)
    return value


def _canonical_json(value, name):
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("%s must be finite JSON-compatible data" % name) from exc


def validate_experiment_ledger(ledger):
    """Return completeness diagnostics without manufacturing or imputing observations."""
    reasons = []
    if not isinstance(ledger, dict):
        return {"complete": False, "reasons": ["ledger must be a mapping"],
                "candidate_count": 0, "timestamps_ms": [], "candidate_ids": []}

    metadata = ledger.get("metadata")
    candidates = ledger.get("candidates")
    if not isinstance(metadata, dict):
        reasons.append("metadata must be a mapping")
        metadata = {}
    if not isinstance(candidates, list) or not candidates:
        reasons.append("candidates must be a non-empty list")
        candidates = []

    if not _is_sha256(metadata.get("dataset_sha256")):
        reasons.append("metadata dataset_sha256 must be a lowercase SHA-256")
    symbols = metadata.get("symbols")
    if (not isinstance(symbols, list) or not symbols
            or any(not isinstance(s, str) or not s.strip() for s in symbols)
            or len(set(symbols)) != len(symbols)):
        reasons.append("metadata symbols must be a non-empty unique string list")
    try:
        start = _timestamp(metadata.get("evaluation_start_ms"), "evaluation_start_ms")
        end = _timestamp(metadata.get("evaluation_end_ms"), "evaluation_end_ms")
        interval = _timestamp(metadata.get("bar_interval_ms"), "bar_interval_ms")
        if interval <= 0 or end <= start or (end - start) % interval:
            raise ValueError("metadata evaluation window must match a positive bar interval")
    except ValueError as exc:
        reasons.append(str(exc))
        start = end = interval = None

    if metadata.get("return_unit") != "simple_net_return":
        reasons.append("metadata return_unit must be simple_net_return")
    no_position = metadata.get("no_position_return")
    if (isinstance(no_position, bool) or not isinstance(no_position, numbers.Real)
            or no_position != 0):
        reasons.append("metadata no_position_return must be exactly zero")
    cost_model = metadata.get("cost_model")
    if not isinstance(cost_model, dict) or not cost_model:
        reasons.append("metadata cost_model must describe shared execution costs")
    else:
        try:
            _canonical_json(cost_model, "cost_model")
        except ValueError as exc:
            reasons.append(str(exc))

    candidate_ids, seen_ids, seen_configs = [], set(), set()
    common_timestamps, matrix_rows = None, []
    for index, candidate in enumerate(candidates):
        prefix = "candidate[%d]" % index
        if not isinstance(candidate, dict):
            reasons.append("%s must be a mapping" % prefix)
            continue
        candidate_id = candidate.get("candidate_id")
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            reasons.append("%s candidate_id must be a non-empty string" % prefix)
        elif candidate_id in seen_ids:
            reasons.append("%s candidate_id is duplicated" % prefix)
        else:
            seen_ids.add(candidate_id)
            candidate_ids.append(candidate_id)

        config_hash = candidate.get("config_sha256")
        if not _is_sha256(config_hash):
            reasons.append("%s config_sha256 must be a lowercase SHA-256" % prefix)
        elif config_hash in seen_configs:
            reasons.append("%s config_sha256 is duplicated; identical configurations are not independent trials" % prefix)
        else:
            seen_configs.add(config_hash)
        status = candidate.get("status")
        if not isinstance(status, str) or status not in _STATUSES:
            reasons.append("%s status must be evaluated, failed, or discarded" % prefix)
        if status in ("failed", "discarded", "aborted") and not (
                isinstance(candidate.get("failure_reason"), str)
                and candidate["failure_reason"].strip()):
            reasons.append("%s failed/discarded/aborted candidate needs failure_reason" % prefix)

        raw_ts, raw_returns = candidate.get("timestamps_ms"), candidate.get("net_returns")
        if not isinstance(raw_ts, list) or not isinstance(raw_returns, list):
            reasons.append("%s must include timestamps_ms and net_returns" % prefix)
            continue
        if len(raw_ts) != len(raw_returns) or len(raw_ts) < 2:
            reasons.append("%s return stream must have matching arrays with >= 2 observations" % prefix)
            continue
        try:
            timestamps = [_timestamp(v, prefix + " timestamps_ms") for v in raw_ts]
            returns = [_return(v, prefix + " net_returns") for v in raw_returns]
        except ValueError as exc:
            reasons.append(str(exc))
            continue
        if any(b <= a for a, b in zip(timestamps, timestamps[1:])):
            reasons.append("%s timestamps must be strictly increasing" % prefix)
            continue
        if interval and any(b - a != interval for a, b in zip(timestamps, timestamps[1:])):
            reasons.append("%s timestamps must form the complete declared bar grid" % prefix)
            continue
        if start is not None and (timestamps[0] != start or timestamps[-1] != end):
            reasons.append("%s stream does not cover the full declared evaluation window" % prefix)
            continue
        if common_timestamps is None:
            common_timestamps = timestamps
        elif timestamps != common_timestamps:
            reasons.append("%s timestamps do not exactly align with every candidate" % prefix)
            continue
        matrix_rows.append(returns)

    if len(matrix_rows) != len(candidates):
        reasons.append("every attempted candidate must have a complete aligned return stream")
    complete = not reasons and len(matrix_rows) == len(candidates)
    return {
        "complete": complete, "reasons": reasons,
        "candidate_count": len(candidates), "candidate_ids": candidate_ids,
        "timestamps_ms": common_timestamps or [],
        "n_observations": len(common_timestamps) if common_timestamps else 0,
        "returns": matrix_rows if complete else None,
    }


def aligned_return_matrix(ledger):
    """Return (timestamps_ms, candidate_ids, rows); reject any incomplete experiment set."""
    result = validate_experiment_ledger(ledger)
    if not result["complete"]:
        raise ValueError("incomplete experiment ledger: " + "; ".join(result["reasons"]))
    return result["timestamps_ms"], result["candidate_ids"], result["returns"]


def ledger_sha256(ledger):
    """Hash the exact canonical ledger; non-JSON or non-finite values are rejected."""
    return hashlib.sha256(_canonical_json(ledger, "ledger").encode("utf-8")).hexdigest()
