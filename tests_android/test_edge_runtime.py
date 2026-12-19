import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from edge.runtime import _positive_int_env, _storage_available, run_edge_collector


class EdgeRuntimeTests(unittest.TestCase):
    def test_integer_environment_limits_are_validated(self):
        with patch.dict(os.environ, {"EDGE_INTERVAL_SECONDS": "300"}):
            self.assertEqual(_positive_int_env("EDGE_INTERVAL_SECONDS", 60, 30, 3600), 300)
        for value in ("0", "-1", "nan", "1.5", "99999", "bad"):
            with self.subTest(value=value), patch.dict(os.environ, {"EDGE_INTERVAL_SECONDS": value}):
                with self.assertRaises(ValueError):
                    _positive_int_env("EDGE_INTERVAL_SECONDS", 60, 30, 3600)

    def test_storage_guard_counts_database_and_wal(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory, "edge.db")
            db.write_bytes(b"x" * 8)
            Path(str(db) + "-wal").write_bytes(b"y" * 8)
            with patch("edge.runtime.os.statvfs", side_effect=OSError("unavailable")):
                allowed, reason = _storage_available(db, 16, 1)
            self.assertFalse(allowed)
            self.assertIn("budget reached", reason)

    def test_storage_guard_fails_closed_when_free_space_is_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory, "edge.db")
            db.write_bytes(b"x" * 8)
            with patch("edge.runtime.os.statvfs", side_effect=OSError("unavailable")):
                allowed, reason = _storage_available(db, 1024, 1)
            self.assertFalse(allowed)
            self.assertIn("cannot verify", reason)

    def test_storage_guard_fails_closed_when_database_file_cannot_be_inspected(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory, "edge.db")
            db.write_bytes(b"x")
            with patch("edge.runtime.Path.stat", side_effect=PermissionError("denied")):
                allowed, reason = _storage_available(db, 1024, 1)
            self.assertFalse(allowed)
            self.assertIn("cannot inspect", reason)

    def test_storage_guard_allows_database_below_budget_with_free_space(self):
        class Stats:
            f_bavail = 10000
            f_frsize = 4096
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory, "edge.db")
            db.write_bytes(b"x" * 8)
            with patch("edge.runtime.os.statvfs", return_value=Stats()):
                allowed, reason = _storage_available(db, 1024, 1)
            self.assertTrue(allowed)
            self.assertEqual(reason, "")

    def test_liquidation_stream_obeys_storage_guard(self):
        class FakeStore:
            def __init__(self, path):
                self.rows = []
                self.closed = False
            def insert_rows(self, rows):
                self.rows.extend(rows)
            def close(self):
                self.closed = True

        async def scenario():
            stop = asyncio.Event()
            store = FakeStore("unused")
            async def fake_stream(callback, stop=None):
                callback({"symbol": "BTCUSDT", "side": "SELL", "qty": 1.0,
                          "price": 100.0, "ts": 1, "liquidated": "LONG",
                          "notional": 100.0})
                stop_event.set()
            async def collect(client, actual_store, symbols):
                return {"inserted": 0, "errors": [], "incomplete_cvd": []}
            stop_event = stop
            with patch.dict(os.environ, {
                "EDGE_DB_PATH": "unused", "EDGE_INTERVAL_SECONDS": "30",
                "EDGE_MAX_DB_BYTES": "1048576", "EDGE_MIN_FREE_BYTES": "1048576",
                "EDGE_SYMBOLS": "BTCUSDT", "EDGE_LIQUIDATIONS": "true",
            }), patch("edge.runtime.EdgeStore", return_value=store), \
                 patch("edge.runtime.EdgeDataClient.from_market_data", return_value=object()), \
                 patch("edge.runtime.collect_once", side_effect=collect), \
                 patch("edge.runtime._storage_available", return_value=(False, "budget reached")), \
                 patch("edge.runtime.liquidations.run_stream", side_effect=fake_stream):
                await run_edge_collector(object(), stop=stop)
            self.assertEqual(store.rows, [])
            self.assertTrue(store.closed)

        asyncio.run(scenario())

    def test_collector_uses_shared_market_and_closes_only_edge_store(self):
        class FakeStore:
            def __init__(self, path):
                self.path = path
                self.closed = False
            def close(self):
                self.closed = True

        async def scenario():
            stop = asyncio.Event()
            market = object()
            store = FakeStore("unused")
            async def collect(client, actual_store, symbols):
                self.assertIs(actual_store, store)
                stop.set()
                return {"inserted": 2, "errors": [], "incomplete_cvd": []}
            with patch.dict(os.environ, {
                "EDGE_DB_PATH": "unused", "EDGE_INTERVAL_SECONDS": "30",
                "EDGE_MAX_DB_BYTES": "1048576", "EDGE_MIN_FREE_BYTES": "1048576",
                "EDGE_SYMBOLS": "BTCUSDT", "EDGE_LIQUIDATIONS": "false",
            }), patch("edge.runtime.EdgeStore", return_value=store), \
                 patch("edge.runtime.EdgeDataClient.from_market_data", return_value=object()) as client_factory, \
                 patch("edge.runtime.collect_once", side_effect=collect), \
                 patch("edge.runtime._storage_available", return_value=(True, "")):
                await run_edge_collector(market, stop=stop)
            client_factory.assert_called_once_with(market)
            self.assertTrue(store.closed)
        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
