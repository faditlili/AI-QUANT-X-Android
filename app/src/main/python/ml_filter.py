"""Machine-learning filter.

The model predicts whether price will be higher HORIZON candles from now, using only
scale-free features (ratios, oscillators), so one model can be applied to any symbol.
It is trained on several symbols and validated on a held-out, later time window.
If the held-out accuracy does not beat the naive baseline, the model is marked invalid
and get_ml_probability() returns None, which means "no opinion": the filter stays out
of the way instead of blocking trades with noise.
"""
import logging
import os
import tempfile
import time
import warnings

import config

log = logging.getLogger(__name__)

# Core feature engineering must remain available even when the optional ML
# training stack is absent (notably on Termux, where scikit-learn may not
# have a compatible wheel).
import numpy as np
import pandas as pd

try:
    import joblib
except ImportError:
    joblib = None

try:
    import sklearn
    from sklearn.ensemble import GradientBoostingClassifier
except ImportError:
    sklearn = None
    GradientBoostingClassifier = None

# Serialization remains available when joblib is installed even if the optional
# scikit-learn inference/training stack is unavailable on this platform.
ML_AVAILABLE = joblib is not None and GradientBoostingClassifier is not None

# The model is trained on candles of this timeframe (see Engine._train_ml). It must only be applied to features
# built from the same timeframe: indicator distributions and the label horizon are not comparable across them.
ML_TRAIN_TIMEFRAME = "1h"

FEATURES = (
    "rsi", "adx", "di_diff", "volume_ratio", "zscore", "bb_width", "bb_width_pctile",
    "atr_pctile", "taker_buy_ratio", "ema_fast_gap", "ema_slow_gap", "price_ema50_gap",
    "price_vwap_gap", "atr_pct", "channel_pos",
)
_REQUIRED = ("close", "rsi", "adx", "plus_di", "minus_di", "volume_ratio", "zscore", "bb_width",
             "bb_width_pctile", "atr_pctile", "taker_buy_ratio", "ema9", "ema21", "ema50",
             "vwap24", "atr", "swing_high", "swing_low")
MIN_TRAIN_ROWS = 300
TEST_FRACTION = 0.2
_cache = {"mtime": None, "bundle": None, "error_mtime": None}
_path_cache = {"path": None}


def _model_path():
    if _path_cache["path"]:
        return _path_cache["path"]
    path = config.ML_MODEL_PATH
    try:
        folder = os.path.dirname(path) or "."
        os.makedirs(folder, exist_ok=True)
        probe = os.path.join(folder, ".ml_write_test")
        with open(probe, "w") as handle:
            handle.write("ok")
        os.remove(probe)
    except OSError:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "model.pkl")
    _path_cache["path"] = path
    return path


def feature_frame(df):
    """Scale-free features from an indicator frame (output of indicators.compute_frame)."""
    close = df["close"]
    rng = (df["swing_high"] - df["swing_low"]).where(lambda s: s > 0)
    out = pd.DataFrame(index=df.index)
    out["rsi"] = df["rsi"]
    out["adx"] = df["adx"]
    out["di_diff"] = df["plus_di"] - df["minus_di"]
    out["volume_ratio"] = df["volume_ratio"].clip(0, 10)
    out["zscore"] = df["zscore"].clip(-5, 5)
    out["bb_width"] = df["bb_width"]
    out["bb_width_pctile"] = df["bb_width_pctile"]
    out["atr_pctile"] = df["atr_pctile"]
    out["taker_buy_ratio"] = df["taker_buy_ratio"]
    out["ema_fast_gap"] = df["ema9"] / df["ema21"] - 1.0
    out["ema_slow_gap"] = df["ema21"] / df["ema50"] - 1.0
    out["price_ema50_gap"] = close / df["ema50"] - 1.0
    out["price_vwap_gap"] = close / df["vwap24"] - 1.0
    out["atr_pct"] = df["atr"] / close
    out["channel_pos"] = ((close - df["swing_low"]) / rng).clip(-1, 2).fillna(0.5)
    return out.replace([np.inf, -np.inf], np.nan)


def _frame_from_snapshot(snap):
    row = {}
    for key in _REQUIRED:
        if key == "close":
            row[key] = snap.get("price", snap.get("close"))
        else:
            row[key] = snap.get(key)
    return pd.DataFrame([row]).astype(float)


def _build_model():
    return GradientBoostingClassifier(n_estimators=120, max_depth=3, learning_rate=0.05,
                                      subsample=0.8, random_state=42)


def _validate_training_timestamps(frame):
    """Require strictly increasing UTC-millisecond candle-open timestamps for ML training."""
    if "timestamp" not in frame.columns:
        raise ValueError("ML training requires timestamp column (UTC milliseconds)")
    raw = frame["timestamp"]
    if raw.isna().any():
        raise ValueError("ML training timestamps contain missing values")
    try:
        stamps = pd.to_numeric(raw, errors="raise").to_numpy(dtype="float64")
    except (TypeError, ValueError, OverflowError):
        raise ValueError("ML training timestamps must be numeric UTC milliseconds") from None
    if not np.isfinite(stamps).all() or not np.equal(stamps, np.floor(stamps)).all():
        raise ValueError("ML training timestamps must be finite integer UTC milliseconds")
    if len(stamps) > 1 and not np.all(np.diff(stamps) > 0):
        raise ValueError("ML training timestamps must be unique and strictly increasing")
    return stamps.astype("int64")


def _temporal_split(rows, test_fraction=TEST_FRACTION):
    """Global chronological holdout; purge training labels that reach the test boundary."""
    if not isinstance(rows, pd.DataFrame) or rows.empty:
        raise ValueError("ML temporal split requires non-empty rows")
    if not 0.0 < float(test_fraction) < 1.0:
        raise ValueError("test_fraction must be between zero and one")
    required = {"timestamp", "label_end_timestamp", "y"}
    if not required.issubset(rows.columns):
        raise ValueError("ML temporal split is missing timestamp or label-end metadata")
    unique_times = np.sort(rows["timestamp"].unique())
    cut = int(len(unique_times) * (1.0 - float(test_fraction)))
    if cut <= 0 or cut >= len(unique_times):
        raise ValueError("ML temporal split has insufficient distinct timestamps")
    boundary = int(unique_times[cut])
    train_mask = (rows["timestamp"] < boundary) & (rows["label_end_timestamp"] < boundary)
    test_mask = rows["timestamp"] >= boundary
    train, test = rows.loc[train_mask].copy(), rows.loc[test_mask].copy()
    purged = int(((rows["timestamp"] < boundary) & (rows["label_end_timestamp"] >= boundary)).sum())
    if train.empty or test.empty:
        raise ValueError("ML temporal split produced an empty train or test partition")
    if int(train["label_end_timestamp"].max()) >= int(test["timestamp"].min()):
        raise ValueError("ML temporal split contains overlapping train labels and test features")
    return train, test, {"test_start_timestamp": boundary, "purged_rows": purged}



def _effective_test_size(test, horizon):
    """Number of roughly independent holdout observations: distinct timestamps / label horizon (at least 1).

    Rows at the same timestamp (several symbols) and rows closer than `horizon` candles overlap, so counting
    them individually overstates the evidence for the accuracy-vs-baseline screen.
    """
    distinct_times = int(pd.Series(test["timestamp"]).nunique())
    return max(1.0, distinct_times / float(max(1, int(horizon))))


def _atomic_save_bundle(bundle, path):
    """Persist a model without exposing a partially-written replacement."""
    directory = os.path.dirname(os.path.abspath(path))
    fd, temporary_path = tempfile.mkstemp(
        prefix=".ml-model-", suffix=".tmp", dir=directory
    )
    os.close(fd)
    try:
        joblib.dump(bundle, temporary_path)
        # Flush the completed temporary file before the atomic replacement.
        with open(temporary_path, "rb") as handle:
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
        # Best-effort directory durability; replacement itself is already atomic.
        try:
            directory_fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            log.debug("[ML] directory fsync unavailable after model replacement", exc_info=True)
    finally:
        try:
            os.unlink(temporary_path)
        except FileNotFoundError:
            pass


def train_model(frames):
    """Train with one global chronological holdout across symbols and a label-overlap purge."""
    if not ML_AVAILABLE:
        log.warning("[ML] scikit-learn / joblib not installed")
        return None
    try:
        if isinstance(frames, pd.DataFrame):
            frames = [frames]
        horizon = max(1, int(config.ML_HORIZON_CANDLES))
        parts = []
        for frame in frames:
            if frame is None or any(col not in frame.columns for col in _REQUIRED):
                continue
            stamps = _validate_training_timestamps(frame)
            feats = feature_frame(frame)
            fwd = frame["close"].shift(-horizon) / frame["close"] - 1.0
            data = feats.copy()
            data["y"] = (fwd > 0).astype(int)
            data["timestamp"] = stamps
            data["label_end_timestamp"] = pd.Series(stamps, index=frame.index).shift(-horizon)
            data = data[fwd.notna()].dropna()
            if len(data) < MIN_TRAIN_ROWS:
                continue
            parts.append(data)
        if not parts:
            log.warning("[ML] not enough chronologically valid data to train")
            return None
        rows = pd.concat(parts, ignore_index=True)
        try:
            train, test, split_info = _temporal_split(rows)
        except ValueError as exc:
            log.warning("[ML] temporal validation rejected data: %s", exc)
            return None
        if train["y"].nunique() < 2 or test["y"].nunique() < 2:
            log.warning("[ML] train or holdout target has a single class")
            return None

        check = _build_model()
        check.fit(train[list(FEATURES)], train["y"])
        accuracy = float(check.score(test[list(FEATURES)], test["y"]))
        up_rate = float(test["y"].mean())
        baseline = max(up_rate, 1.0 - up_rate)
        n_test = int(len(test))
        n_effective = _effective_test_size(test, horizon)
        # A plain binomial test would treat every row as independent. They are not: labels look `horizon`
        # candles ahead so neighbouring rows share most of their outcome, and the symbols pooled into one
        # frame share the same timestamps (crypto majors move together). The standard error therefore uses
        # the number of non-overlapping time slots, which keeps the screen honest instead of over-confident.
        sigma = (baseline * (1.0 - baseline) / n_effective) ** 0.5 if n_effective else 1.0
        z = (accuracy - baseline) / sigma if sigma > 0 else 0.0
        valid = accuracy >= config.ML_MIN_ACCURACY and accuracy >= baseline + 0.01 and z >= 1.64

        full = pd.concat([train, test])
        model = _build_model()
        model.fit(full[list(FEATURES)], full["y"])
        bundle = {"model": model, "features": list(FEATURES), "valid": bool(valid),
                  "accuracy": accuracy, "baseline": baseline, "rows": int(len(full)),
                  "test_rows": n_test, "effective_test_rows": float(n_effective),
                  "z_score": float(z), "trained_at": time.time(),
                  "sklearn_version": sklearn.__version__,
                  "validation": {"method": "global chronological holdout",
                                 "test_start_timestamp": split_info["test_start_timestamp"],
                                 "purged_rows": split_info["purged_rows"],
                                 "label_horizon_candles": horizon}}
        _atomic_save_bundle(bundle, _model_path())
        _cache["mtime"] = None
        _cache["bundle"] = None
        _cache["error_mtime"] = None
        log.info("[ML] trained on %d rows | holdout accuracy %.3f | baseline %.3f | z %.2f | %s",
                 len(full), accuracy, baseline, z, "ACTIVE" if valid else "INACTIVE (no proven edge)")
        return {"valid": bool(valid), "accuracy": accuracy, "baseline": baseline, "rows": int(len(full)),
                "test_rows": n_test, "effective_test_rows": float(n_effective),
                "z_score": float(z), **split_info}
    except Exception as error:
        log.exception("[ML] training failed: %s", error)
        return None



def _validate_bundle(bundle):
    """Reject persisted artifacts that do not match this filter's model contract."""
    if not isinstance(bundle, dict):
        raise ValueError("ML artifact must be a model bundle")
    model = bundle.get("model")
    if not isinstance(model, GradientBoostingClassifier):
        actual = type(model).__name__ if model is not None else "missing"
        raise ValueError(
            f"ML artifact estimator mismatch: expected GradientBoostingClassifier, got {actual}"
        )
    if tuple(bundle.get("features", ())) != FEATURES:
        raise ValueError("ML artifact feature schema does not match this application")
    if getattr(model, "n_features_in_", None) != len(FEATURES):
        raise ValueError("ML artifact estimator feature count does not match the feature schema")
    feature_names = getattr(model, "feature_names_in_", None)
    if feature_names is not None and tuple(feature_names) != FEATURES:
        raise ValueError("ML artifact estimator feature names do not match the feature schema")
    if not isinstance(bundle.get("valid"), bool):
        raise ValueError("ML artifact is missing a valid boolean status")
    classes = getattr(model, "classes_", ())
    if set(np.asarray(classes).tolist()) != {0, 1}:
        raise ValueError("ML artifact must be a fitted binary classifier")
    if not callable(getattr(model, "predict_proba", None)):
        raise ValueError("ML artifact does not provide probability predictions")
    return bundle


def _load_bundle():
    path = _model_path()
    if not ML_AVAILABLE or not os.path.exists(path):
        return None
    try:
        mtime = os.path.getmtime(path)
        if _cache["bundle"] is not None and _cache["mtime"] == mtime:
            return _cache["bundle"]
        if _cache["error_mtime"] == mtime:
            return None
        # Treat sklearn version warnings as an incompatible serialized artifact.
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            bundle = joblib.load(path)
        incompatible = next(
            (w for w in caught if w.category.__name__ == "InconsistentVersionWarning"),
            None,
        )
        if incompatible is not None:
            raise ValueError("model was serialized with a different scikit-learn version")
        for item in caught:
            warnings.warn(item.message, item.category, stacklevel=2)
        bundle = _validate_bundle(bundle)
        if bundle.get("sklearn_version") not in (None, sklearn.__version__):
            raise ValueError("model scikit-learn version does not match this runtime")
        _cache["mtime"] = mtime
        _cache["bundle"] = bundle
        _cache["error_mtime"] = None
        return bundle
    except Exception as exc:
        try:
            _cache["error_mtime"] = os.path.getmtime(path)
        except OSError:
            _cache["error_mtime"] = None
        log.warning("[ML] saved model is incompatible or unreadable; retraining required: %s", exc)
        log.debug("[ML] model artifact load traceback", exc_info=True)
        return None

def model_is_loadable():
    """Return whether the persisted model is compatible with the current ML runtime."""
    return _load_bundle() is not None


def model_is_valid():
    bundle = _load_bundle()
    return bool(bundle is not None and bundle.get("valid"))


def model_age_seconds():
    """Age of the saved model in seconds, or None if there is no model file."""
    path = _model_path()
    try:
        return max(0.0, time.time() - os.path.getmtime(path))
    except OSError:
        return None



def model_summary():
    bundle = _load_bundle()
    if bundle is None:
        return {"present": False, "valid": False, "accuracy": 0.0,
                "baseline": 0.0, "age_hours": None, "rows": 0}

    def metric(value):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return 0.0
        return number if np.isfinite(number) else 0.0

    age = model_age_seconds()
    try:
        rows = max(0, int(bundle.get("rows", 0)))
    except (TypeError, ValueError, OverflowError):
        rows = 0
    return {
        "present": True,
        "valid": bool(bundle.get("valid")),
        "accuracy": metric(bundle.get("accuracy")),
        "baseline": metric(bundle.get("baseline")),
        "age_hours": None if age is None else max(0.0, float(age)) / 3600.0,
        "rows": rows,
    }


def get_ml_probability(current_indicators):
    """Probability (0..1) that price is higher in HORIZON candles.

    Returns None (no opinion) when there is no model, the model has no proven edge,
    or anything goes wrong. Callers must treat None as "do not filter".
    """
    try:
        bundle = _load_bundle()
        if bundle is None or not bundle.get("valid") or not isinstance(current_indicators, dict):
            return None
        frame = _frame_from_snapshot(current_indicators)
        feats = feature_frame(frame)[bundle["features"]]
        if feats.isna().any(axis=None):
            return None
        model = bundle["model"]
        classes = list(model.classes_)
        if 1 not in classes:
            return None
        probability = float(model.predict_proba(feats)[0][classes.index(1)])
        return min(1.0, max(0.0, probability))
    except Exception as exc:
        log.debug("[ML] prediction unavailable: %s", exc)
        return None
