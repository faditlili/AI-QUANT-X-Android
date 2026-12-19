import unittest
import numpy as np
from ml2.labeling import LabelCfg, label_events
from bt2.execution import bar_vol_pct

class TestML2ExecutionCosts(unittest.TestCase):
    def bars(self, side=1):
        return (np.array([100., 100., 100., 100.]),
                np.array([101., 101., 103., 101.]),
                np.array([99.5, 99.5, 99.5, 99.5]),
                np.array([100., 100., 102., 100.]),
                np.ones(4), np.array([side, 0, 0, 0]))

    def test_legacy_cost_path_remains_compatible(self):
        result = label_events(*self.bars(), cfg=LabelCfg(horizon=2, cost_pct=0.0012))
        self.assertAlmostEqual(result["R"][0], 2.0 - 0.12)

    def test_market_fee_schedule_changes_net_result(self):
        args = self.bars()
        spot = label_events(*args, cfg=LabelCfg(horizon=2, source="spot", slippage_bps=5))
        futures = label_events(*args, cfg=LabelCfg(horizon=2, source="futures", slippage_bps=5))
        self.assertGreater(spot["fees"][0], futures["fees"][0])
        self.assertLess(spot["R"][0], futures["R"][0])

    def test_adverse_fills_for_both_directions(self):
        long = label_events(*self.bars(1), cfg=LabelCfg(horizon=2, source="futures", fee=0, slippage_bps=10))
        short = label_events(*self.bars(-1), cfg=LabelCfg(horizon=2, source="futures", fee=0, slippage_bps=10))
        self.assertGreater(long["entry_fill"][0], 100.)
        self.assertLess(long["exit_fill"][0], 102.)
        self.assertLess(short["entry_fill"][0], 100.)
        self.assertGreater(short["exit_fill"][0], 98.)

    def test_execution_accounting_scales_with_order_quantity(self):
        args = self.bars()
        cfg = LabelCfg(horizon=2, source="futures", slippage_bps=5)
        one = label_events(*args, cfg=cfg, order_qty=[1, 1, 1, 1])
        three = label_events(*args, cfg=cfg, order_qty=[3, 3, 3, 3])
        self.assertAlmostEqual(three["fees"][0], 3 * one["fees"][0])
        self.assertAlmostEqual(three["R"][0], one["R"][0])


    def test_shared_volatility_proxy_is_causal(self):
        high = np.array([101., 102., 103., 104.])
        low = np.array([99., 100., 101., 102.])
        close = np.array([100., 101., 102., 103.])
        first = bar_vol_pct(high, low, close)
        changed = high.copy()
        changed[2] = 120.
        second = bar_vol_pct(changed, low, close)
        self.assertAlmostEqual(first[2], second[2])
        self.assertNotAlmostEqual(first[3], second[3])

    def test_impact_uses_shared_causal_volatility_by_default(self):
        args = self.bars()
        volume = np.full(4, 1000.)
        qty = np.full(4, 10.)
        cfg = LabelCfg(horizon=2, source="futures", fee=0, impact_coeff=0.5)
        automatic = label_events(*args, cfg=cfg, volume=volume, order_qty=qty)
        explicit = label_events(*args, cfg=cfg, volume=volume, order_qty=qty,
                                vol_pct=bar_vol_pct(args[1], args[2], args[3]))
        np.testing.assert_allclose(automatic["entry_fill"], explicit["entry_fill"])
        np.testing.assert_allclose(automatic["exit_fill"], explicit["exit_fill"])
        np.testing.assert_allclose(automatic["R"], explicit["R"])

    def test_impact_ignores_volume_not_yet_known_at_entry_and_exit(self):
        args = self.bars()
        cfg = LabelCfg(horizon=2, source="futures", fee=0, impact_coeff=0.5)
        volume = np.full(4, 1000.0)
        changed = volume.copy()
        changed[2] = 1_000_000_000.0  # final volume of the exit candle is not known intrabar
        qty = np.full(4, 10.0)
        first = label_events(*args, cfg=cfg, volume=volume, order_qty=qty)
        second = label_events(*args, cfg=cfg, volume=changed, order_qty=qty)
        np.testing.assert_allclose(second["entry_fill"], first["entry_fill"])
        np.testing.assert_allclose(second["exit_fill"], first["exit_fill"])
        np.testing.assert_allclose(second["R"], first["R"])


    def test_pnl_decomposition_is_exact_and_does_not_change_existing_labels(self):
        result = label_events(*self.bars(1), cfg=LabelCfg(horizon=2, source="futures", fee=0.0004, slippage_bps=10))
        self.assertEqual(len(result["R"]), 1)
        self.assertAlmostEqual(result["gross_pnl_raw"][0] - result["slippage_cost"][0], result["gross_pnl_filled"][0], places=12)
        self.assertAlmostEqual(result["gross_pnl_filled"][0] - result["fees"][0] - result["funding"][0], result["R"][0] * result["risk_unit"][0], places=12)
        self.assertAlmostEqual(result["gross_pnl_raw_R"][0] - result["slippage_R"][0] - result["fees_R"][0] - result["funding_R"][0], result["R"][0], places=12)
        self.assertGreater(result["slippage_cost"][0], 0.0)
        self.assertGreater(result["risk_unit"][0], 0.0)

    def test_spot_rejects_short_events(self):
        with self.assertRaises(ValueError):
            label_events(*self.bars(-1), cfg=LabelCfg(horizon=2, source="spot"))

    def test_funding_is_counted_only_inside_holding_window(self):
        ts = np.array([1000, 2000, 3000, 4000])
        events = [{"fundingTime": 2500, "fundingRate": 0.001},
                  {"fundingTime": 4500, "fundingRate": 0.001}]
        result = label_events(*self.bars(), cfg=LabelCfg(horizon=2, source="futures", fee=0, slippage_bps=0),
                              timestamps=ts, funding_events=events)
        self.assertGreater(result["funding"][0], 0.)
        self.assertAlmostEqual(result["funding"][0], 0.1)

    def test_funding_requires_futures_and_timestamps(self):
        event = [{"fundingTime": 2500, "fundingRate": 0.001}]
        with self.assertRaises(ValueError):
            label_events(*self.bars(), cfg=LabelCfg(horizon=2, source="futures"), funding_events=event)
        with self.assertRaises(ValueError):
            label_events(*self.bars(), cfg=LabelCfg(horizon=2, source="spot"),
                         timestamps=[1000, 2000, 3000, 4000], funding_events=event)

    def test_impact_requires_volume_volatility_and_order_size(self):
        with self.assertRaises(ValueError):
            label_events(*self.bars(), cfg=LabelCfg(horizon=2, source="futures", impact_coeff=0.5),
                         volume=[10, 10, 10, 10], vol_pct=[0.01] * 4)
        result = label_events(*self.bars(), cfg=LabelCfg(horizon=2, source="futures", fee=0, impact_coeff=0.5),
                              volume=[1000] * 4, vol_pct=[0.01] * 4, order_qty=[10] * 4)
        self.assertEqual(len(result["R"]), 1)

if __name__ == "__main__":
    unittest.main()
