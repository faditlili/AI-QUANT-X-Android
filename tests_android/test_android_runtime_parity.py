from pathlib import Path
import hashlib
import unittest

ROOT = Path(__file__).resolve().parents[1]
PY = ROOT / "app/src/main/python"
DASH = ROOT / "app/src/main/assets/original-dashboard"

class AndroidRuntimeParityTests(unittest.TestCase):
    def test_platform_neutral_data_lifecycle_and_training_modules_are_packaged(self):
        expected = [
            "data_lifecycle/__init__.py", "data_lifecycle/manager.py", "data_lifecycle/audit.py",
            "training_data/__init__.py", "training_data/store.py", "training_data/atomic_export.py",
            "training_data/edge_export.py", "training_data/export.py",
            "training_data/sqlite_snapshot.py", "training_data/github_sync.py",
        ]
        for relative in expected:
            with self.subTest(module=relative):
                self.assertTrue((PY / relative).is_file(), relative)

    def test_dashboard_assets_match_their_recorded_checksums(self):
        for line in (DASH / "SOURCE-SHA256SUMS").read_text(encoding="utf-8").splitlines():
            digest, name = line.split(maxsplit=1)
            name = name.lstrip("* ")
            actual = hashlib.sha256((DASH / name).read_bytes()).hexdigest()
            with self.subTest(asset=name):
                self.assertEqual(actual, digest)

    def test_resource_monitor_tolerates_malformed_android_proc_rss(self):
        import sys
        sys.path.insert(0, str(PY))
        import resource_monitor
        for sample in ("VmRSS:\\n", "VmRSS: invalid kB\\n", "VmRSS: -1 kB\\n"):
            with self.subTest(sample=sample):
                self.assertIsNone(resource_monitor.parse_rss_mb(sample))
