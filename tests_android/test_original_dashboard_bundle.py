import hashlib
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "app/src/main/assets/original-dashboard"
ACTIVITY = ROOT / "app/src/main/java/com/aiquantx/android/MainActivity.kt"
API = ROOT / "app/src/main/python/android_dashboard_api.py"

class OriginalDashboardBundleTests(unittest.TestCase):
    def test_original_dashboard_assets_match_recorded_hashes(self):
        manifest = ASSETS / "SOURCE-SHA256SUMS"
        self.assertTrue(manifest.is_file())
        for line in manifest.read_text().splitlines():
            expected, name = line.split(maxsplit=1)
            path = ASSETS / name.strip()
            self.assertTrue(path.is_file(), name)
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(actual, expected, name)

    def test_all_original_dashboard_modules_are_bundled(self):
        expected = [
            "pro.html", "pro.css", "pro_i18n.js", "pro_core.js",
            "pro_charts.js", "pro_overview.js", "pro_markets.js",
            "pro_trades.js", "pro_signals.js", "pro_tools.js", "pro_more.js",
        ]
        for name in expected:
            self.assertTrue((ASSETS / name).is_file(), name)

    def test_every_original_dashboard_api_route_has_an_android_handler(self):
        js = "\n".join(p.read_text() for p in ASSETS.glob("*.js"))
        api = API.read_text()
        routes = set(re.findall(r'["\'](/api/[^"\']+)', js))
        # Dynamic position-close paths are checked by their route prefix.
        for route in routes:
            if route.startswith("/api/close_position/"):
                self.assertIn('route.startswith("/api/close_position/")', api)
            elif route in ("/api/logout", "/api/logout_all"):
                activity = ACTIVITY.read_text()
                self.assertIn('path == "/api/logout"', activity)
                self.assertIn('path == "/api/logout_all"', activity)
            else:
                route = route.split("?", 1)[0]
                self.assertIn(route, api, route)

    def test_dashboard_has_no_localhost_server_dependency(self):
        source = ACTIVITY.read_text() + API.read_text()
        self.assertNotIn("127.0.0.1", source)
        self.assertNotIn("localhost:", source)
        self.assertIn("dashboardApiBlocking", ACTIVITY.read_text())

if __name__ == "__main__":
    unittest.main()
