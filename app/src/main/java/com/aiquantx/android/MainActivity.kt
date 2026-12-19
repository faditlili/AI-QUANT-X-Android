package com.aiquantx.android

import android.annotation.SuppressLint
import android.os.Bundle
import android.content.Intent
import android.graphics.Color
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.view.View
import android.widget.FrameLayout
import androidx.compose.ui.platform.ComposeView
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.Surface
import com.aiquantx.ui.AppRoot
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.io.IOException

/** Original AI-QUANT-X Pro dashboard shell; all original frontend assets remain byte-identical. */
class MainActivity : ComponentActivity() {
    private lateinit var webView: WebView
    private lateinit var qwenView: ComposeView
    private val appHost = "appassets.androidplatform.net"
    private val pageUrl = "https://$appHost/pro.html"
    private val assetNames = mapOf(
        "/pro.html" to Pair("original-dashboard/pro.html", "text/html"),
        "/pro/pro.css" to Pair("original-dashboard/pro.css", "text/css"),
        "/pro/pro_i18n.js" to Pair("original-dashboard/pro_i18n.js", "application/javascript"),
        "/pro/pro_core.js" to Pair("original-dashboard/pro_core.js", "application/javascript"),
        "/pro/pro_charts.js" to Pair("original-dashboard/pro_charts.js", "application/javascript"),
        "/pro/pro_overview.js" to Pair("original-dashboard/pro_overview.js", "application/javascript"),
        "/pro/pro_markets.js" to Pair("original-dashboard/pro_markets.js", "application/javascript"),
        "/pro/pro_trades.js" to Pair("original-dashboard/pro_trades.js", "application/javascript"),
        "/pro/pro_signals.js" to Pair("original-dashboard/pro_signals.js", "application/javascript"),
        "/pro/pro_tools.js" to Pair("original-dashboard/pro_tools.js", "application/javascript"),
        "/pro/pro_more.js" to Pair("original-dashboard/pro_more.js", "application/javascript"),
        "/pro/pro_boot.js" to Pair("original-dashboard/pro_boot.js", "application/javascript")
    )

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!AppLockSession.unlocked) {
            startActivity(Intent(this, AppLockActivity::class.java))
            finish()
            return
        }
        window.statusBarColor = Color.BLACK
        window.navigationBarColor = Color.BLACK
        window.decorView.systemUiVisibility = 0
        webView = WebView(this).apply {
            setBackgroundColor(Color.BLACK)
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.databaseEnabled = false
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            settings.javaScriptCanOpenWindowsAutomatically = false
            settings.setSupportMultipleWindows(false)
            settings.mixedContentMode = android.webkit.WebSettings.MIXED_CONTENT_NEVER_ALLOW
            settings.safeBrowsingEnabled = true
            settings.setSupportZoom(false)
            isVerticalScrollBarEnabled = false
            isHorizontalScrollBarEnabled = false
            addJavascriptInterface(NativeActions(), "AIQXNative")
            webChromeClient = WebChromeClient()
            webViewClient = DashboardWebViewClient()
        }
        val root = FrameLayout(this)
        root.addView(webView, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT
        ))
        qwenView = ComposeView(this).apply {
            visibility = View.GONE
            setContent {
                MaterialTheme(
                    colorScheme = darkColorScheme(
                        primary = androidx.compose.ui.graphics.Color(0xFFD6FF1F),
                        secondary = androidx.compose.ui.graphics.Color(0xFFD6FF1F),
                        background = androidx.compose.ui.graphics.Color(0xFF000000),
                        surface = androidx.compose.ui.graphics.Color(0xFF131313),
                        onPrimary = androidx.compose.ui.graphics.Color(0xFF000000),
                        onBackground = androidx.compose.ui.graphics.Color(0xFFF6F6F6),
                        onSurface = androidx.compose.ui.graphics.Color(0xFFF6F6F6)
                    )
                ) {
                    Surface(color = androidx.compose.ui.graphics.Color(0xFF000000)) {
                        AppRoot(
                            engineScreen = { TradingEngineScreen() },
                            onBeforeRestore = { PythonEngineController.stop() },
                            onAfterRestore = { EngineForegroundService.requestRestart(this@MainActivity) },
                            qwenWorkspaceOnly = true,
                            onCloseQwen = { closeQwenWorkspace() }
                        )
                    }
                }
            }
        }
        root.addView(qwenView, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT
        ))
        setContentView(root)
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                when {
                    ::qwenView.isInitialized && qwenView.visibility == View.VISIBLE -> closeQwenWorkspace()
                    ::webView.isInitialized && webView.canGoBack() -> webView.goBack()
                    else -> moveTaskToBack(true)
                }
            }
        })
        // Render the original dashboard immediately. Engine initialization is independent
        // and must never gate the first frame of the primary UI.
        webView.loadUrl(pageUrl)
        val engineService = Intent(this, EngineForegroundService::class.java)
        if (android.os.Build.VERSION.SDK_INT >= 26) startForegroundService(engineService) else startService(engineService)
    }

    override fun onResume() {
        super.onResume()
        if (!AppLockSession.unlocked && !isFinishing) {
            startActivity(Intent(this, AppLockActivity::class.java))
        }
    }

    override fun onDestroy() {
        if (::webView.isInitialized) {
            webView.stopLoading()
            webView.loadUrl("about:blank")
            webView.removeJavascriptInterface("AIQXNative")
            webView.destroy()
        }
        super.onDestroy()
    }


    private fun closeQwenWorkspace() {
        if (::qwenView.isInitialized) qwenView.visibility = View.GONE
        if (::webView.isInitialized) webView.visibility = View.VISIBLE
    }

    private inner class NativeActions {
        @JavascriptInterface
        fun openQwenAssistant() {
            runOnUiThread {
                webView.visibility = View.GONE
                qwenView.visibility = View.VISIBLE
            }
        }

        @JavascriptInterface
        fun isQwenModelLoaded(): Boolean = QwenRuntimeBridge.isModelLoaded()

        @JavascriptInterface
        fun openSettings() {
            runOnUiThread { startActivity(Intent(this@MainActivity, AppSettingsActivity::class.java)) }
        }

        @JavascriptInterface
        fun exitApp() {
            runOnUiThread { moveTaskToBack(true) }
        }
    }

    private inner class DashboardWebViewClient : WebViewClient() {
        override fun onPageFinished(view: WebView?, url: String?) {
            super.onPageFinished(view, url)
        }

        override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
            val uri = request?.url ?: return true
            return uri.scheme != "https" || uri.host != appHost
        }

        override fun shouldInterceptRequest(view: WebView?, request: WebResourceRequest?): WebResourceResponse? {
            val uri = request?.url ?: return null
            if (uri.scheme != "https" || uri.host != appHost) return blockedResponse()
            val path = uri.encodedPath ?: "/"
            if (path == "/" || path == "/pro.html") return assetResponse("original-dashboard/pro.html", "text/html")
            val asset = assetNames[path]
            if (asset != null) return assetResponse(asset.first, asset.second)
            if (path == "/api/logout" || path == "/api/logout_all") return logoutResponse()
            if (path.startsWith("/api/")) return apiResponse(path + (uri.encodedQuery?.let { "?\$it" } ?: ""), request.method)
            return WebResourceResponse("text/plain", "UTF-8", 404, "Not Found", emptyMap(), ByteArrayInputStream(ByteArray(0)))
        }
    }

    private fun assetResponse(name: String, mime: String): WebResourceResponse = try {
        WebResourceResponse(mime, "UTF-8", 200, "OK", mapOf("Cache-Control" to "no-cache"), assets.open(name))
    } catch (_: IOException) {
        WebResourceResponse("text/plain", "UTF-8", 404, "Not Found", emptyMap(), ByteArrayInputStream(ByteArray(0)))
    }

    private fun apiResponse(path: String, method: String): WebResourceResponse = try {
        val envelope = JSONObject(PythonEngineController.dashboardApiBlocking(path, method))
        val status = envelope.optInt("status", 500)
        val body = envelope.opt("body")?.toString() ?: "null"
        WebResourceResponse(
            "application/json", "UTF-8", status,
            if (status in 200..299) "OK" else "API Error",
            mapOf("Cache-Control" to "no-store", "X-Content-Type-Options" to "nosniff"),
            ByteArrayInputStream(body.toByteArray(Charsets.UTF_8))
        )
    } catch (failure: Exception) {
        val body = JSONObject().put("error", failure.message ?: "Dashboard API failed").toString()
        WebResourceResponse("application/json", "UTF-8", 500, "Internal Error", emptyMap(), ByteArrayInputStream(body.toByteArray(Charsets.UTF_8)))
    }

    private fun logoutResponse() = WebResourceResponse(
        "text/html", "UTF-8", 200, "OK", emptyMap(),
        ByteArrayInputStream("<!doctype html><meta charset=utf-8><script>if(window.AIQXNative)window.AIQXNative.exitApp();</script>".toByteArray(Charsets.UTF_8))
    )

    private fun blockedResponse() = WebResourceResponse(
        "text/plain", "UTF-8", 403, "Blocked", emptyMap(), ByteArrayInputStream(ByteArray(0))
    )
}
