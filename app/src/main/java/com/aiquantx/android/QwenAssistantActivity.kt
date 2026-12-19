package com.aiquantx.android

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import com.aiquantx.ui.AppRoot

/** Native Qwen model/chat workspace kept as a secondary screen alongside the original dashboard. */
class QwenAssistantActivity : ComponentActivity() {
    override fun onResume() {
        super.onResume()
        if (!AppLockSession.unlocked && !isFinishing) {
            startActivity(android.content.Intent(this, AppLockActivity::class.java))
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            MaterialTheme {
                Surface {
                    AppRoot(
                        engineScreen = { TradingEngineScreen() },
                        onBeforeRestore = { PythonEngineController.stop() },
                        onAfterRestore = { EngineForegroundService.requestRestart(this@QwenAssistantActivity) },
                        qwenWorkspaceOnly = true
                    )
                }
            }
        }
    }
}
