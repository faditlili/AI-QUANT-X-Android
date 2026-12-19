from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app/src/main"


class AndroidForegroundServiceTests(unittest.TestCase):
    def test_user_started_engine_has_declared_special_use_foreground_service(self):
        manifest = (APP / "AndroidManifest.xml").read_text(encoding="utf-8")
        self.assertIn("android.permission.FOREGROUND_SERVICE", manifest)
        self.assertIn("android.permission.FOREGROUND_SERVICE_SPECIAL_USE", manifest)
        self.assertIn("android.permission.WAKE_LOCK", manifest)
        self.assertIn('android:name=".EngineForegroundService"', manifest)
        self.assertIn('android:foregroundServiceType="specialUse"', manifest)
        self.assertIn("android.app.PROPERTY_SPECIAL_USE_FGS_SUBTYPE", manifest)

    def test_service_owns_engine_and_cpu_wake_lock_lifecycle(self):
        service = (APP / "java/com/aiquantx/android/EngineForegroundService.kt").read_text(encoding="utf-8")
        self.assertIn("startForegroundCompat()", service)
        self.assertIn("PythonEngineController.start(db.absolutePath)", service)
        self.assertIn("PythonEngineController.stop()", service)
        self.assertIn("PowerManager.PARTIAL_WAKE_LOCK", service)
        self.assertIn("acquireCpuWakeLock()", service)
        self.assertIn("releaseCpuWakeLock()", service)
        self.assertIn("ACTION_STOP", service)
        self.assertIn("START_STICKY", service)

    def test_dashboard_activity_does_not_stop_engine_when_ui_finishes(self):
        activity = (APP / "java/com/aiquantx/android/MainActivity.kt").read_text(encoding="utf-8")
        self.assertIn("EngineForegroundService::class.java", activity)
        self.assertNotIn("PythonEngineController.stopBlocking()", activity)

    def test_backup_restore_requests_engine_restart_after_restore(self):
        app_root = (ROOT / "ui/src/main/kotlin/com/aiquantx/ui/AppRoot.kt").read_text(encoding="utf-8")
        qwen_activity = (APP / "java/com/aiquantx/android/QwenAssistantActivity.kt").read_text(encoding="utf-8")
        self.assertIn("onAfterRestore", app_root)
        self.assertIn("EngineForegroundService.requestRestart", qwen_activity)


if __name__ == "__main__":
    unittest.main()
