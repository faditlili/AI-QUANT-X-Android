"""Causal price/volume features + event table builder. Row t uses ONLY bars <= t (tested by truncation)."""
import numpy as np
import pandas as pd

from data_quality import require_usable

from .labeling import LabelCfg, label_events

BASE_FEATURES = ["ret_1", "ret_5", "ret_20", "atr_pct", "vol_ratio", "rsi14", "ema_dist", "vol_z", "range_pos"]
EVENT_FEATURES = BASE_FEATURES + ["side", "side_x_ret_20", "side_x_ema_dist", "side_x_rsi"]


def price_features(df):
    c, h, l, v = (df[k].astype(float) for k in ("close", "high", "low", "volume"))
    pc = c.shift(1)
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    atr_pct = atr / c
    lc = np.log(c)
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    rsi = 100 - 100 / (1 + up / dn.replace(0, np.nan))
    rsi = rsi.where(dn != 0, 100.0).where(up.notna() & dn.notna())
    ema50 = c.ewm(span=50, adjust=False, min_periods=50).mean()
    lo20, hi20 = l.rolling(20).min(), h.rolling(20).max()
    f = pd.DataFrame({
        "ret_1": lc.diff(), "ret_5": lc.diff(5), "ret_20": lc.diff(20), "atr_pct": atr_pct,
        "vol_ratio": atr_pct / atr_pct.rolling(100, min_periods=50).mean(),
        "rsi14": rsi, "ema_dist": (c / ema50 - 1) / atr_pct,
        "vol_z": (v - v.rolling(20).mean()) / v.rolling(20).std().replace(0, np.nan),
        "range_pos": (c - lo20) / (hi20 - lo20).replace(0, np.nan)}, index=df.index)
    return f, atr


def build_events(df, sides, cfg=LabelCfg(), *, timestamps=None, funding_events=None,
                 order_qty=None, vol_pct=None, edge_features=None, interval_ms=None):
    """Build causal meta-label events.

    For cfg.source='spot'/'futures', labels use the shared BT2 fill, fee, slippage
    and funding arithmetic. When edge_features is supplied, it must be a numeric
    DataFrame aligned row-for-row and indexed like df; incomplete rows are excluded,
    never filled with guessed neutral values.
    """
    if timestamps is None:
        if "timestamp" not in df.columns:
            raise ValueError(
                "ML2 source requires timestamps: pass timestamps or include a timestamp column"
            )
        timestamps = df["timestamp"].to_numpy()
    elif len(timestamps) != len(df):
        raise ValueError("timestamps must align with the source OHLCV frame")

    # Always validate chronology before feature/label construction, including
    # non-financial label configurations. This prevents silently accepting
    # unordered, duplicated, or gapped bars when callers omit interval metadata.
    quality_frame = df.copy()
    quality_frame["timestamp"] = timestamps
    require_usable(quality_frame, interval_ms=interval_ms, min_rows=3, context="ML2 source")
    feats, atr = price_features(df)
    volume = df["volume"].to_numpy(dtype=float) if cfg.source is not None else None
    lab = label_events(
        df["open"], df["high"], df["low"], df["close"], atr.to_numpy(), sides, cfg,
        timestamps=timestamps, funding_events=funding_events, volume=volume,
        vol_pct=vol_pct, order_qty=order_qty,
    )

    feature_cols = list(EVENT_FEATURES)
    if edge_features is not None:
        if not isinstance(edge_features, pd.DataFrame):
            raise ValueError("edge_features must be a pandas DataFrame")
        if len(edge_features) != len(df) or not edge_features.index.equals(df.index):
            raise ValueError("edge_features must align exactly with the source DataFrame index")
        names = list(edge_features.columns)
        if len(names) != len(set(names)) or any(not isinstance(name, str) or not name.startswith("edge_") for name in names):
            raise ValueError("edge feature columns must be unique and use the edge_ prefix")
        if set(names) & set(feats.columns):
            raise ValueError("edge feature columns must not overwrite price features")
        try:
            edge = edge_features.astype(float)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("edge features must be numeric") from exc
        if np.isinf(edge.to_numpy(dtype=float)).any():
            raise ValueError("edge features must not contain infinite values")
        feats = pd.concat([feats, edge], axis=1)
        feature_cols.extend(names)

    ev = feats.iloc[lab["t0"]].reset_index(drop=True)
    ev["side"] = lab["side"].astype(float)
    ev["side_x_ret_20"] = ev["side"] * ev["ret_20"] / ev["atr_pct"]
    ev["side_x_ema_dist"] = ev["side"] * ev["ema_dist"]
    ev["side_x_rsi"] = ev["side"] * (ev["rsi14"] - 50) / 50
    ev["t0"], ev["exit_idx"], ev["R"], ev["reason"] = lab["t0"], lab["exit_idx"], lab["R"], lab["reason"]
    # Retain execution diagnostics so each ML label can be audited against BT2 fills and costs.
    for name in ("entry_fill", "exit_fill", "fees", "funding"):
        ev[name] = lab[name]
    for name in ("risk_unit", "raw_entry", "raw_exit", "gross_pnl_raw", "gross_pnl_filled", "slippage_cost", "gross_pnl_raw_R", "gross_pnl_filled_R", "slippage_R", "fees_R", "funding_R"):
        if name in lab:
            ev[name] = lab[name]
    ev["y"] = (ev["R"] > 0).astype(int)
    ev = ev.replace([np.inf, -np.inf], np.nan).dropna(subset=feature_cols).reset_index(drop=True)
    return ev
