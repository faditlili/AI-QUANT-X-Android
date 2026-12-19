"""Regression tests for exact integer validation of edge history limits and time bounds."""
import asyncio
import unittest

from edge.client import EdgeDataClient


class RecordingFetch:
    def __init__(self):
        self.calls = []

    async def __call__(self, path, params=None):
        self.calls.append((path, dict(params or {})))
        return []


class ExactHistoryLimits(unittest.TestCase):
    def test_all_history_readers_reject_invalid_limits_before_fetch(self):
        invalid = (0, -1, 1.5, True, 2 ** 63, float("inf"))
        methods = (
            lambda client, value: client.open_interest_hist("BTCUSDT", limit=value),
            lambda client, value: client.long_short_ratio("BTCUSDT", limit=value),
            lambda client, value: client.taker_ratio("BTCUSDT", limit=value),
            lambda client, value: client.funding_history("BTCUSDT", limit=value),
        )
        for method in methods:
            for value in invalid:
                with self.subTest(method=method, value=value):
                    fetch = RecordingFetch()
                    with self.assertRaises(ValueError):
                        asyncio.run(method(EdgeDataClient(fetch), value))
                    self.assertEqual(fetch.calls, [])

    def test_historical_limits_keep_existing_api_caps(self):
        async def check():
            fetch = RecordingFetch()
            client = EdgeDataClient(fetch)
            await client.open_interest_hist("BTCUSDT", limit=501)
            await client.long_short_ratio("BTCUSDT", limit=501)
            await client.taker_ratio("BTCUSDT", limit=501)
            await client.funding_history("BTCUSDT", limit=1001)
            return [params["limit"] for _, params in fetch.calls]

        self.assertEqual(asyncio.run(check()), [500, 500, 500, 1000])

    def test_all_history_readers_reject_reversed_time_bounds_before_fetch(self):
        methods = (
            lambda client: client.open_interest_hist("BTCUSDT", start=2000, end=1000),
            lambda client: client.long_short_ratio("BTCUSDT", start=2000, end=1000),
            lambda client: client.taker_ratio("BTCUSDT", start=2000, end=1000),
            lambda client: client.funding_history("BTCUSDT", start=2000, end=1000),
        )
        for method in methods:
            with self.subTest(method=method):
                fetch = RecordingFetch()
                with self.assertRaises(ValueError):
                    asyncio.run(method(EdgeDataClient(fetch)))
                self.assertEqual(fetch.calls, [])

    def test_all_history_readers_reject_inexact_time_bounds_before_fetch(self):
        invalid = (-1, 1.5, True, 2 ** 63, float("inf"))
        methods = (
            lambda client, value: client.open_interest_hist("BTCUSDT", start=value, end=10),
            lambda client, value: client.long_short_ratio("BTCUSDT", start=value, end=10),
            lambda client, value: client.taker_ratio("BTCUSDT", start=value, end=10),
            lambda client, value: client.funding_history("BTCUSDT", start=value, end=10),
        )
        for method in methods:
            for value in invalid:
                with self.subTest(method=method, value=value):
                    fetch = RecordingFetch()
                    with self.assertRaises(ValueError):
                        asyncio.run(method(EdgeDataClient(fetch), value))
                    self.assertEqual(fetch.calls, [])

    def test_equal_time_bounds_are_allowed_and_forwarded(self):
        async def check():
            fetch = RecordingFetch()
            client = EdgeDataClient(fetch)
            await client.open_interest_hist("BTCUSDT", start=1000, end=1000)
            await client.funding_history("BTCUSDT", start=1000, end=1000)
            return [params for _, params in fetch.calls]

        params = asyncio.run(check())
        self.assertEqual((params[0]["startTime"], params[0]["endTime"]), (1000, 1000))
        self.assertEqual((params[1]["startTime"], params[1]["endTime"]), (1000, 1000))


if __name__ == "__main__":
    unittest.main()
