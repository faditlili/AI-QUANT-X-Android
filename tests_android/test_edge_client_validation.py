"""Regression tests for strict Binance aggregated-trade payload validation."""
import asyncio
import unittest

from edge.client import EdgeDataClient, EdgeDataError, check_period


class FakeFetch:
    def __init__(self, page):
        self.page = page

    async def __call__(self, path, params=None):
        if path != "/fapi/v1/aggTrades":
            raise AssertionError("unexpected endpoint: %s" % path)
        return self.page


def run(coro):
    return asyncio.run(coro)


class AggregatedTradeValidation(unittest.TestCase):
    def fetch(self, page):
        return EdgeDataClient(FakeFetch(page))

    def row(self, **overrides):
        row = {"a": 1, "p": "100", "q": "2", "T": 10_000, "m": False}
        row.update(overrides)
        return row

    def test_preserves_trade_ids_above_float_exactness_boundary(self):
        trade_id = 2 ** 53 + 1
        result = run(self.fetch([self.row(a=str(trade_id))]).agg_trades("BTCUSDT", 10_000, 20_000))
        self.assertEqual(result["trades"][0]["id"], trade_id)

    def test_rejects_fractional_and_overflow_trade_ids(self):
        for trade_id in ("1.5", str(2 ** 63), True):
            with self.subTest(trade_id=trade_id):
                with self.assertRaises(EdgeDataError):
                    run(self.fetch([self.row(a=trade_id)]).agg_trades("BTCUSDT", 10_000, 20_000))

    def test_rejects_non_boolean_taker_side_instead_of_coercing_truthiness(self):
        for value in ("false", "true", 0, 1, None):
            with self.subTest(value=value):
                with self.assertRaises(EdgeDataError):
                    run(self.fetch([self.row(m=value)]).agg_trades("BTCUSDT", 10_000, 20_000))

    def test_rejects_boolean_values_in_numeric_fields(self):
        with self.assertRaises(EdgeDataError):
            run(self.fetch([self.row(p=True)]).agg_trades("BTCUSDT", 10_000, 20_000))

    def test_requires_positive_exact_page_cap(self):
        for cap in (0, -1, 1.5, True):
            with self.subTest(cap=cap):
                with self.assertRaises(ValueError):
                    run(self.fetch([]).agg_trades("BTCUSDT", 10_000, 20_000, max_pages=cap))

    def test_empty_window_response_is_complete(self):
        result = run(self.fetch([]).agg_trades("BTCUSDT", 10_000, 20_000))
        self.assertEqual(result, {"trades": [], "complete": True})

    def test_period_validation_rejects_non_string_values(self):
        for value in ([], {}, None, 7, True):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    check_period(value)

    def test_symbol_validation_rejects_non_string_values(self):
        from edge.client import check_symbol

        for value in (None, 7, True, [], {}, b"BTCUSDT"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    check_symbol(value)

    def test_symbol_validation_normalizes_valid_strings(self):
        from edge.client import check_symbol

        self.assertEqual(check_symbol("btcusdt"), "BTCUSDT")
        for value in ("", "../BTC", "BTC-USDT", "BTC USDT"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    check_symbol(value)

    def test_period_validation_accepts_supported_string(self):
        self.assertEqual(check_period("5m"), "5m")


if __name__ == "__main__":
    unittest.main()
