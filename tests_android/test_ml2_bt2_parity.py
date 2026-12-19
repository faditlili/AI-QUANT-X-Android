"""Cross-engine parity checks: ML2 labels must match BT2 trade accounting on identical bars."""
import unittest

import numpy as np
import pandas as pd

from bt2.engine import SimCfg, simulate
from bt2.execution import ExecCfg
from ml2.labeling import LabelCfg, label_events
from ml2.features import build_events


class TestML2BT2Parity(unittest.TestCase):
    def _frame(self, outcome):
        opens = np.array([100.0, 100.0, 100.0, 100.0])
        highs = np.array([101.0, 101.0, 101.0, 101.0])
        lows = np.array([99.0, 99.5, 99.5, 99.0])
        closes = np.array([100.0, 100.0, 100.0, 100.0])

        if outcome == "target":
            highs[2], closes[2] = 103.0, 102.0
        elif outcome == "stop":
            lows[2], closes[2] = 98.0, 99.0
        elif outcome == "timeout":
            closes[2] = 100.5
        else:
            raise AssertionError("unknown outcome")

        return pd.DataFrame({
            "timestamp": np.array([1000, 2000, 3000, 4000], dtype=np.int64),
            "open": opens, "high": highs, "low": lows, "close": closes,
            "volume": np.full(4, 1_000_000.0),
        })

    def test_bt2_rejects_off_grid_and_missing_candles(self):
        frame = self._frame("timeout")
        shifted = frame.copy()
        shifted["timestamp"] += 1
        event = [{"symbol": "TESTUSDT", "t0": 0, "side": "LONG", "sl_dist": 1.0, "tp_dist": 2.0}]
        with self.assertRaisesRegex(ValueError, "off timeframe grid"):
            simulate({"TESTUSDT": shifted}, event, cfg=SimCfg(bar_interval_ms=1000))
        gapped = frame.copy()
        gapped["timestamp"] = np.array([1000, 2000, 4000, 5000], dtype=np.int64)
        with self.assertRaisesRegex(ValueError, "missing candle"):
            simulate({"TESTUSDT": gapped}, event, cfg=SimCfg(bar_interval_ms=1000))

    def test_ml2_build_events_uses_shared_ohlcv_quality_gate(self):
        frame = self._frame("timeout")
        sides = np.array([1, 0, 0, 0])
        with self.assertRaisesRegex(ValueError, "off timeframe grid"):
            build_events(frame, sides, cfg=LabelCfg(horizon=1), interval_ms=1000,
                         timestamps=frame["timestamp"].to_numpy() + 1)
        gapped = frame.drop(index=2).reset_index(drop=True)
        with self.assertRaisesRegex(ValueError, "missing candle"):
            build_events(gapped, np.array([1, 0, 0]), cfg=LabelCfg(horizon=1),
                         timestamps=gapped["timestamp"].to_numpy())

    def test_ml2_requires_timestamps_and_uses_frame_timestamps(self):
        frame = self._frame("timeout")
        sides = np.array([1, 0, 0, 0])

        without_timestamps = frame.drop(columns=["timestamp"])
        with self.assertRaisesRegex(ValueError, "requires timestamps"):
            build_events(without_timestamps, sides, cfg=LabelCfg(horizon=1))

        gapped = frame.copy()
        gapped["timestamp"] = np.array([1000, 2000, 4000, 5000], dtype=np.int64)
        with self.assertRaisesRegex(ValueError, "missing candle"):
            build_events(gapped, sides, cfg=LabelCfg(horizon=1), interval_ms=1000)

        # The DataFrame timestamp column is the canonical fallback; callers
        # need not duplicate it through the optional timestamps argument.
        n = 100
        close = 100.0 + np.arange(n, dtype=float) * 0.1
        full_frame = pd.DataFrame({
            "timestamp": 1000 + np.arange(n, dtype=np.int64) * 1000,
            "open": close, "high": close + 1.0, "low": close - 1.0,
            "close": close, "volume": 1000.0 + np.arange(n, dtype=float),
        })
        full_sides = np.zeros(n, dtype=int)
        full_sides[75] = 1
        built = build_events(
            full_frame, full_sides, cfg=LabelCfg(horizon=1), interval_ms=1000
        )
        self.assertEqual(len(built), 1)

    def test_ml2_matches_bt2_fills_fees_funding_and_r(self):
        funding = [{"fundingTime": 2500, "fundingRate": 0.001}]
        label_cfg = LabelCfg(
            tp_atr=2.0, sl_atr=1.0, horizon=2, source="futures",
            fee=0.0004, slippage_bps=5.0,
        )
        sim_cfg = SimCfg(
            initial=1000.0, source="futures", leverage=1.0, risk_pct=2.0,
            max_hold=2,
            execution=ExecCfg(fee=0.0004, slippage_bps=5.0),
            funding={"TESTUSDT": funding},
        )

        for outcome in ("target", "stop", "timeout"):
            with self.subTest(outcome=outcome):
                frame = self._frame(outcome)
                bt = simulate(
                    {"TESTUSDT": frame},
                    [{"symbol": "TESTUSDT", "t0": 0, "side": "LONG",
                      "sl_dist": 1.0, "tp_dist": 2.0}],
                    cfg=sim_cfg,
                )
                self.assertEqual(len(bt["trades"]), 1)
                trade = bt["trades"][0]

                ml = label_events(
                    frame["open"].to_numpy(), frame["high"].to_numpy(),
                    frame["low"].to_numpy(), frame["close"].to_numpy(),
                    np.ones(4), np.array([1, 0, 0, 0]), cfg=label_cfg,
                    timestamps=frame["timestamp"].to_numpy(),
                    funding_events=funding,
                    order_qty=np.full(4, trade["quantity"]),
                )
                self.assertEqual(len(ml["R"]), 1)
                self.assertEqual(int(ml["exit_idx"][0]), trade["exit_bar"])
                self.assertAlmostEqual(ml["entry_fill"][0], trade["entry_fill"], places=10)
                self.assertAlmostEqual(ml["exit_fill"][0], trade["exit_fill"], places=10)
                self.assertAlmostEqual(ml["fees"][0], trade["fees"], places=10)
                self.assertAlmostEqual(ml["funding"][0], trade["funding"], places=10)
                self.assertAlmostEqual(
                    ml["R"][0], trade["R"], places=10,
                )
                self.assertAlmostEqual(
                    ml["R"][0] * trade["initial_risk"], trade["net_pnl"], places=10,
                )


if __name__ == "__main__":
    unittest.main()
