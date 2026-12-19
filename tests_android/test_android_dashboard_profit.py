import asyncio
import unittest

from android_dashboard_api import _dispatch


class FakeDatabase:
    def __init__(self):
        self.portfolio = {
            "cash_balance": 100.0,
            "open_margin": 40.0,
            "unrealized_pnl": 1.0,
            "realized_pnl": 0.0,
            "equity": 141.0,
            "open_count": 2,
            "open_risk": 15.0,
        }
        self.positions = [
            {
                "id": 1, "symbol": "BTCUSDT", "source": "futures", "side": "LONG",
                "entry_price": 100.0, "quantity": 0.5, "mark_price": 102.0,
                "initial_stop": 90.0, "stop_price": 90.0, "target_price": 120.0,
                "margin_used": 20.0, "risk_amount": 5.0, "initial_risk": 5.0,
                "partial_pnl": 0.0, "funding_paid": 0.1, "fees_total": 0.3,
                "leverage": 1.0, "liquidation_price": None, "scale_out_done": False,
                "opened_at": "2026-12-19T10:00:00+00:00", "metadata": {},
            },
            {
                "id": 2, "symbol": "ETHUSDT", "source": "futures", "side": "SHORT",
                "entry_price": 200.0, "quantity": 0.25, "mark_price": 199.0,
                "initial_stop": 210.0, "stop_price": 210.0, "target_price": 180.0,
                "margin_used": 20.0, "risk_amount": 2.5, "initial_risk": 2.5,
                "partial_pnl": 0.0, "funding_paid": 0.0, "fees_total": 0.2,
                "leverage": 1.0, "liquidation_price": None, "scale_out_done": False,
                "opened_at": "2026-12-19T10:00:00+00:00", "metadata": {},
            },
        ]

    def get_portfolio(self):
        return self.portfolio

    def get_open_positions(self):
        return [dict(item) for item in self.positions]

    def get_state(self, key, default=None):
        return 200.0 if key == "initial_balance" else default

    def get_performance(self):
        return {}


class FakeRisk:
    def get_risk_status(self):
        return {}


class FakeMarket:
    async def get_market_breadth(self, source):
        return None


class FakeEngine:
    running = True

    def __init__(self, prices):
        self.prices = prices
        self.risk = FakeRisk()
        self.market = FakeMarket()

    async def _live_price(self, symbol, source):
        return self.prices.get(symbol)

    def get_status(self):
        return {"running": True}


class FakeBridge:
    def __init__(self, prices):
        self._database = FakeDatabase()
        self._engine = FakeEngine(prices)


class DashboardProfitConsistencyTests(unittest.TestCase):
    def test_aggregate_and_position_pnl_use_the_same_live_prices(self):
        bridge = FakeBridge({"BTCUSDT": 110.0, "ETHUSDT": 190.0})
        response = asyncio.run(_dispatch("/api/pro/overview", "GET", bridge))
        body = response["body"]
        positions = body["positions"]

        self.assertEqual([5.0, 2.5], [item["pnl"] for item in positions])
        self.assertTrue(all(item["price_is_live"] for item in positions))
        self.assertEqual(7.5, body["portfolio"]["unrealized_pnl"])
        self.assertEqual(147.5, body["portfolio"]["equity"])
        self.assertEqual(0.3, positions[0]["fees"])
        self.assertEqual(1.0, bridge._database.portfolio["unrealized_pnl"])

    def test_missing_live_price_uses_persisted_mark_and_marks_it_as_stale(self):
        bridge = FakeBridge({"BTCUSDT": None, "ETHUSDT": None})
        response = asyncio.run(_dispatch("/api/pro/overview", "GET", bridge))
        body = response["body"]

        self.assertEqual([1.0, 0.25], [item["pnl"] for item in body["positions"]])
        self.assertTrue(all(not item["price_is_live"] for item in body["positions"]))
        self.assertEqual(1.25, body["portfolio"]["unrealized_pnl"])
        self.assertEqual(141.25, body["portfolio"]["equity"])


if __name__ == "__main__":
    unittest.main()
