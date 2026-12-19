"""Research-only bridge from point-in-time EdgeStore data into ML2/BT2 labels."""
import os
import tempfile
import unittest

import numpy as np
import pandas as pd

from edge.store import EdgeStore, make_row
from ml2.edge_features import EDGE_FEATURES, align_edge_features
from ml2.features import EVENT_FEATURES, build_events, price_features
from ml2.gate import evaluate_meta
from ml2.labeling import LabelCfg, label_events


class EdgeAlignment(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.unlink(self.path)
        self.store = EdgeStore(self.path)
        symbol = "BTCUSDT"
        rows = []
        for i, ts in enumerate((1_000_000, 1_300_000, 1_600_000)):
            oi = 100.0 * (1.1 ** i)
            rows.extend([
                make_row("oi_hist", symbol, ts, {"oi": oi, "oi_value": oi * 100}, "5m", 300_000),
                make_row("taker", symbol, ts, {"ratio": 1.5, "buy_vol": 60.0, "sell_vol": 40.0}, "5m", 300_000),
                make_row("ls_global_account", symbol, ts, {"ratio": 1.2, "long": 0.545, "short": 0.455}, "5m", 300_000),
                make_row("cvd", symbol, ts, {"buy": 55.0, "sell": 45.0, "delta": 10.0, "trades": 100}, "5m", 300_000),
                make_row("premium", symbol, ts, {
                    "mark": 101.0, "index": 100.0, "funding": 0.0001,
                    "premium_pct": 1.0, "next_funding_ts": ts + 10_000,
                }, fetched_at=ts),
            ])
        self.store.insert_rows(rows)

    def tearDown(self):
        self.store.close()
        if os.path.exists(self.path):
            os.unlink(self.path)

    def test_alignment_uses_only_data_available_at_bar_close(self):
        closes = np.array([100.0, 101.0, 102.0])
        idx = pd.Index([10, 11, 12])
        result = align_edge_features(
            self.store, "BTCUSDT", [1_300_000, 1_600_000, 1_900_000],
            closes, period="5m", oi_bars_back=1, cvd_bars_n=2, index=idx,
        )
        self.assertEqual(list(result.columns), EDGE_FEATURES)
        self.assertTrue(result.index.equals(idx))
        # At the first close only the first OI bucket is available; the next bucket is not visible early.
        self.assertTrue(np.isnan(result.iloc[0]["edge_oi_change_pct"]))
        self.assertAlmostEqual(result.iloc[1]["edge_oi_change_pct"], 10.0)
        self.assertAlmostEqual(result.iloc[1]["edge_taker_imbalance"], 0.2)
        self.assertAlmostEqual(result.iloc[1]["edge_cvd_imbalance"], 0.1)
        self.assertAlmostEqual(result.iloc[1]["edge_oi_quadrant"], 1.0)  # LONG_BUILDUP
        coverage = result.attrs["coverage"]
        self.assertTrue(coverage["point_in_time"])
        self.assertEqual(coverage["complete_rows"], 2)

    def test_stale_components_are_nan_not_neutral_defaults(self):
        result = align_edge_features(
            self.store, "BTCUSDT", [1_900_000], [102.0], period="5m",
            oi_bars_back=1, cvd_bars_n=2, max_age_ms=100,
        )
        self.assertTrue(np.isnan(result.iloc[0]["edge_funding_rate"]))
        self.assertTrue(np.isnan(result.iloc[0]["edge_premium_pct"]))
        self.assertIn("premium", result.attrs["coverage"]["stale_components"])

    def test_edge_alignment_preserves_adjacent_large_int64_timestamps(self):
        from ml2.edge_features import _integer_timestamps

        base = 2 ** 53
        parsed = _integer_timestamps([base + 1, base + 2, base + 3])
        self.assertEqual(parsed.tolist(), [base + 1, base + 2, base + 3])
        with self.assertRaises(ValueError):
            _integer_timestamps([base + 1, 2 ** 63])

    def test_invalid_timestamp_and_price_alignment_is_rejected(self):
        with self.assertRaises(ValueError):
            align_edge_features(self.store, "BTCUSDT", [1_000_000, 1_000_000], [100, 101])
        with self.assertRaises(ValueError):
            align_edge_features(self.store, "BTCUSDT", [1_000_000, 1_300_000], [100])
        with self.assertRaises(ValueError):
            align_edge_features(self.store, "BTCUSDT", [1_000_000.5], [100])


class ML2BuildEvents(unittest.TestCase):
    def make_frame(self):
        n = 80
        close = 100.0 + np.arange(n) * 0.02
        high, low = close + 1.0, close - 1.0
        high[67] = close[67] + 5.0
        return pd.DataFrame({
            "timestamp": (1_000_000 // 300_000) * 300_000 + np.arange(n, dtype=np.int64) * 300_000,
            "open": close.copy(), "high": high, "low": low, "close": close,
            "volume": 1_000.0 + np.arange(n) * 3.0,
        })

    def test_build_events_uses_bt2_execution_funding_and_keeps_cost_diagnostics(self):
        df = self.make_frame()
        sides = np.zeros(len(df), dtype=int)
        sides[65] = 1
        cfg = LabelCfg(tp_atr=2.0, sl_atr=1.0, horizon=2, source="futures", fee=0.0004, slippage_bps=5.0)
        funding = [{"fundingTime": int(df["timestamp"].iloc[66]) + 150_000, "fundingRate": 0.001}]
        qty = np.full(len(df), 0.1)
        built = build_events(df, sides, cfg, funding_events=funding, order_qty=qty)
        direct = label_events(
            df["open"], df["high"], df["low"], df["close"],
            price_features(df)[1].to_numpy(),
            sides, cfg, timestamps=df["timestamp"].to_numpy(), funding_events=funding,
            volume=df["volume"].to_numpy(), order_qty=qty,
        )
        self.assertEqual(len(built), 1)
        self.assertAlmostEqual(built.iloc[0]["R"], direct["R"][0])
        self.assertAlmostEqual(built.iloc[0]["entry_fill"], direct["entry_fill"][0])
        self.assertGreater(built.iloc[0]["fees"], 0.0)
        self.assertGreater(built.iloc[0]["funding"], 0.0)
        self.assertEqual(int(built.iloc[0]["y"]), int(built.iloc[0]["R"] > 0))

    def test_edge_features_are_aligned_and_incomplete_events_are_excluded(self):
        df = self.make_frame()
        sides = np.zeros(len(df), dtype=int)
        sides[65] = 1
        edge = pd.DataFrame({name: np.ones(len(df)) for name in EDGE_FEATURES}, index=df.index)
        built = build_events(df, sides, LabelCfg(horizon=2), edge_features=edge)
        self.assertEqual(len(built), 1)
        self.assertTrue(set(EDGE_FEATURES).issubset(built.columns))
        edge.loc[65, "edge_oi_change_pct"] = np.nan
        self.assertEqual(len(build_events(df, sides, LabelCfg(horizon=2), edge_features=edge)), 0)
        misaligned = edge.copy()
        misaligned.index = misaligned.index + 1
        with self.assertRaises(ValueError):
            build_events(df, sides, LabelCfg(horizon=2), edge_features=misaligned)

    def test_execution_timestamp_precision_and_int64_bounds(self):
        n = 4
        prices = np.full(n, 100.0)
        atr = np.ones(n)
        sides = np.zeros(n, dtype=int)
        base = 2 ** 53
        timestamps = [base + i for i in range(n)]
        out = label_events(
            prices, prices + 1, prices - 1, prices, atr, sides,
            cfg=LabelCfg(source="futures"), timestamps=timestamps,
        )
        self.assertEqual(len(out["R"]), 0)
        with self.assertRaises(ValueError):
            label_events(
                prices, prices + 1, prices - 1, prices, atr, sides,
                cfg=LabelCfg(source="futures"),
                timestamps=[base, base + 1, 2 ** 63, 2 ** 63 + 1],
            )

    def test_execution_timestamp_fraction_is_rejected(self):
        df = self.make_frame().iloc[:4]
        sides = np.array([1, 0, 0, 0])
        with self.assertRaises(ValueError):
            label_events(
                df["open"], df["high"], df["low"], df["close"], np.ones(4), sides,
                LabelCfg(horizon=2, source="futures"),
                timestamps=[1_000_000, 1_300_000.5, 1_600_000, 1_900_000],
            )


class GateEdgeFeatures(unittest.TestCase):
    def test_default_gate_automatically_includes_supplied_edge_columns(self):
        n = 2_000
        y = np.arange(n) % 2
        R = np.where(y == 1, 0.2, -0.1)
        data = {name: np.linspace(0.1, 1.0, n) for name in EVENT_FEATURES}
        data.update({
            "edge_oi_change_pct": np.linspace(-2.0, 2.0, n),
            "t0": np.arange(n) * 2,
            "exit_idx": np.arange(n) * 2 + 1,
            "R": R,
            "y": y,
        })
        events = pd.DataFrame(data)
        seen = []

        class FakeModel:
            def fit(self, X, labels):
                seen.append(X.shape[1])
                return self

            def predict_proba(self, X):
                p = np.full(len(X), 0.7)
                return np.column_stack([1.0 - p, p])

        evaluate_meta(
            events, n_splits=5, min_selected=1, min_fold_win=0.0,
            n_boot=20, engine_factory=FakeModel,
        )
        self.assertTrue(seen)
        self.assertTrue(all(width == len(EVENT_FEATURES) + 1 for width in seen))


if __name__ == "__main__":
    unittest.main()
