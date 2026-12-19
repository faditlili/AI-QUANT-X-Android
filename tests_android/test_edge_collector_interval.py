"""Regression tests for EDGE_INTERVAL_SECONDS configuration validation."""
import unittest

from scripts.edge_collect import parse_interval_seconds


class CollectorIntervalValidation(unittest.TestCase):
    def test_accepts_finite_positive_intervals(self):
        for raw, expected in (("300", 300.0), ("0.25", 0.25), ("1e3", 1000.0)):
            with self.subTest(raw=raw):
                self.assertEqual(parse_interval_seconds(raw), expected)

    def test_rejects_non_finite_non_positive_and_invalid_values(self):
        invalid = ("nan", "NaN", "inf", "-inf", "Infinity", "0", "-0.1", "-5", "", "not-a-number")
        for raw in invalid:
            with self.subTest(raw=raw):
                with self.assertRaisesRegex(ValueError, "EDGE_INTERVAL_SECONDS"):
                    parse_interval_seconds(raw)

    def test_rejects_non_string_values_that_cannot_be_parsed(self):
        for raw in (None, object()):
            with self.subTest(raw=raw):
                with self.assertRaisesRegex(ValueError, "EDGE_INTERVAL_SECONDS"):
                    parse_interval_seconds(raw)


if __name__ == "__main__":
    unittest.main()
