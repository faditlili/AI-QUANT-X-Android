import sys
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PYTHON_APP = ROOT / "app" / "src" / "main" / "python"
sys.path.insert(0, str(PYTHON_APP))

from bt2.engine import SimCfg, simulate
from android_dashboard_api import _bt2_backtest_report


class Bt2AndroidReturnStreamTests(unittest.TestCase):
    def test_simulator_emits_complete_timestamp_aligned_net_returns(self):
        timestamps = [1_800_000_000_000, 1_800_003_600_000, 1_800_007_200_000]
        frame = pd.DataFrame({
            "timestamp": timestamps,
            "open": [100.0, 101.0, 102.0],
            "high": [102.0, 103.0, 104.0],
            "low": [99.0, 100.0, 101.0],
            "close": [101.0, 102.0, 103.0],
            "volume": [1000.0, 1000.0, 1000.0],
        })
        result = simulate(
            {"BTCUSDT": frame},
            [],
            cfg=SimCfg(initial=1000.0, source="spot"),
        )
        self.assertEqual(result["bar_timestamps_ms"], timestamps)
        self.assertEqual(len(result["net_returns"]), len(timestamps))
        self.assertEqual(result["net_returns"], [0.0, 0.0, 0.0])

    def test_net_returns_reconcile_to_final_equity(self):
        timestamps = [1_800_000_000_000, 1_800_003_600_000, 1_800_007_200_000]
        frame = pd.DataFrame({
            "timestamp": timestamps,
            "open": [100.0, 101.0, 102.0],
            "high": [102.0, 103.0, 104.0],
            "low": [99.0, 100.0, 101.0],
            "close": [101.0, 102.0, 103.0],
            "volume": [1000.0, 1000.0, 1000.0],
        })
        result = simulate({"BTCUSDT": frame}, [], cfg=SimCfg(initial=2500.0, source="spot"))
        compounded = 1.0
        for value in result["net_returns"]:
            compounded *= 1.0 + value
        self.assertAlmostEqual(compounded * result["initial"], result["final_equity"], places=8)

    def test_dashboard_backtest_executes_the_bt2_candidate_pipeline(self):
        import numpy as np

        rng = np.random.default_rng(23)
        n = 260
        timestamps = 1_800_000_000_000 + np.arange(n, dtype=np.int64) * 3_600_000
        close = 100.0 * np.exp(np.cumsum(rng.normal(0.0002, 0.004, n)))
        open_ = np.r_[close[0], close[:-1]]
        high = np.maximum(open_, close) * (1.0 + rng.uniform(0.0005, 0.004, n))
        low = np.minimum(open_, close) * (1.0 - rng.uniform(0.0005, 0.004, n))
        volume = rng.lognormal(6.0, 0.35, n)
        frame = pd.DataFrame({
            "timestamp": timestamps, "open": open_, "high": high,
            "low": low, "close": close, "volume": volume,
        })
        report = _bt2_backtest_report(frame, "BTCUSDT", ["trend"], [])
        self.assertIn("BT2 event-driven simulation", report)
        self.assertIn("candidates", report)
        self.assertIn("no strategy is auto-selected", report)


if __name__ == "__main__":
    unittest.main()
