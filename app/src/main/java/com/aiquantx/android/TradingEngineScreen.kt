package com.aiquantx.android

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.Locale

@Composable
fun TradingEngineScreen() {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val databasePath = remember {
        File(context.filesDir, "aiquantx/ai_quant_x.db").apply {
            parentFile?.mkdirs()
        }.absolutePath
    }
    var snapshot by remember { mutableStateOf(JSONObject()) }
    var busy by remember { mutableStateOf(false) }
    var message by remember { mutableStateOf("المحرك متوقف. البيانات محلية ومحاكاة ورقية فقط.") }

    LaunchedEffect(Unit) {
        while (true) {
            try {
                val raw = PythonEngineController.snapshot()
                snapshot = JSONObject(raw)
                if (snapshot.optBoolean("running")) {
                    message = "محرك AI-QUANT-X يعمل داخل التطبيق."
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                message = "تعذر قراءة حالة المحرك: ${error.message ?: "خطأ غير معروف"}"
            }
            delay(4_000)
        }
    }

    val running = snapshot.optBoolean("running", false)
    val status = snapshot.optJSONObject("status") ?: JSONObject()
    val portfolio = snapshot.optJSONObject("portfolio") ?: JSONObject()
    val performance = snapshot.optJSONObject("performance") ?: JSONObject()
    val integrity = snapshot.optJSONObject("integrity") ?: JSONObject()
    val positions = snapshot.optJSONArray("positions") ?: JSONArray()
    val trades = snapshot.optJSONArray("recent_trades") ?: JSONArray()
    val paused = status.optBoolean("paused", false)

    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text("محرك التداول الأصلي", style = MaterialTheme.typography.headlineMedium)
        Text("AI-QUANT-X · PAPER SIMULATION", style = MaterialTheme.typography.labelLarge)
        Text(message, style = MaterialTheme.typography.bodyMedium)

        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(
                enabled = !busy && !running,
                onClick = {
                    scope.launch {
                        busy = true
                        try {
                            snapshot = JSONObject(PythonEngineController.start(databasePath))
                            message = "تم تشغيل محرك المحاكاة الورقية."
                        } catch (cancelled: CancellationException) {
                            throw cancelled
                        } catch (error: Exception) {
                            message = "فشل تشغيل المحرك: ${error.message ?: "خطأ غير معروف"}"
                        } finally {
                            busy = false
                        }
                    }
                }
            ) { Text(if (busy) "جارٍ..." else "تشغيل") }

            OutlinedButton(
                enabled = !busy && running,
                onClick = {
                    scope.launch {
                        busy = true
                        try {
                            snapshot = JSONObject(PythonEngineController.setPaused(!paused))
                            snapshot = JSONObject(PythonEngineController.snapshot())
                            message = if (paused) "تم استئناف المحرك." else "تم إيقاف التحليل مؤقتاً."
                        } catch (cancelled: CancellationException) {
                            throw cancelled
                        } catch (error: Exception) {
                            message = "تعذر تغيير حالة المحرك: ${error.message ?: "خطأ"}"
                        } finally {
                            busy = false
                        }
                    }
                }
            ) { Text(if (paused) "استئناف" else "إيقاف مؤقت") }

            OutlinedButton(
                enabled = !busy && running,
                onClick = {
                    scope.launch {
                        busy = true
                        try {
                            PythonEngineController.stop()
                            snapshot = JSONObject(PythonEngineController.snapshot())
                            message = "تم إيقاف المحرك وحفظ قاعدة البيانات."
                        } catch (cancelled: CancellationException) {
                            throw cancelled
                        } catch (error: Exception) {
                            message = "تعذر إيقاف المحرك: ${error.message ?: "خطأ"}"
                        } finally {
                            busy = false
                        }
                    }
                }
            ) { Text("إيقاف") }
        }

        EngineInfoCard("الحالة", when {
            !running -> "متوقف"
            paused -> "يعمل — التحليل متوقف مؤقتاً"
            else -> "يعمل — محاكاة ورقية"
        })
        EngineInfoCard("آخر مسح", status.opt("last_scan")?.toString() ?: "لم يبدأ بعد")
        EngineInfoCard("آخر خطأ", status.optString("last_error").ifBlank { "لا يوجد" })
        EngineInfoCard("حالة بيانات السوق", if (status.optBoolean("data_ok")) "صالحة وحديثة" else status.optString("data_reason", "بانتظار البيانات"))

        Text("المحفظة الافتراضية", style = MaterialTheme.typography.titleLarge)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            MetricCard("الرصيد", money(portfolio.optDouble("cash_balance", 0.0)), Modifier.weight(1f))
            MetricCard("حقوق الملكية", money(portfolio.optDouble("equity", 0.0)), Modifier.weight(1f))
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            MetricCard("الربح المحقق", money(portfolio.optDouble("realized_pnl", 0.0)), Modifier.weight(1f))
            MetricCard("الربح العائم", money(portfolio.optDouble("unrealized_pnl", 0.0)), Modifier.weight(1f))
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            MetricCard("الصفقات المفتوحة", portfolio.optInt("open_count", 0).toString(), Modifier.weight(1f))
            MetricCard("مخاطر المحفظة", money(portfolio.optDouble("open_risk", 0.0)), Modifier.weight(1f))
        }

        Text("الأداء", style = MaterialTheme.typography.titleLarge)
        EngineInfoCard(
            "نتائج الصفقات المغلقة",
            "${performance.optInt("total_trades", 0)} صفقة · نسبة الفوز ${String.format(Locale.US, "%.1f", performance.optDouble("win_rate", 0.0))}% · صافي الربح ${money(performance.optDouble("net_pnl", 0.0))}"
        )

        Text("المراكز المفتوحة (${positions.length()})", style = MaterialTheme.typography.titleLarge)
        if (positions.length() == 0) {
            EngineInfoCard("لا توجد مراكز مفتوحة", "سيظهر هنا أي مركز افتراضي يفتحه محرك المحاكاة.")
        } else {
            for (i in 0 until minOf(positions.length(), 12)) {
                val item = positions.optJSONObject(i) ?: continue
                EngineInfoCard(
                    "${item.optString("symbol")} · ${item.optString("side")} · ${item.optString("source")}",
                    "الدخول ${item.optDouble("entry_price")} · الوقف ${item.optDouble("stop_price")} · الهدف ${item.optDouble("target_price")} · الكمية ${item.optDouble("quantity")}"
                )
            }
        }

        Text("سلامة المحاسبة", style = MaterialTheme.typography.titleLarge)
        val cashDiff = integrity.optDouble("cash_minus_ledger", Double.NaN)
        val realizedDiff = integrity.optDouble("realized_minus_trades", Double.NaN)
        EngineInfoCard(
            "مطابقة السجل المالي",
            if (cashDiff.isFinite() && realizedDiff.isFinite()) {
                "فرق النقد/دفتر الأستاذ: ${String.format(Locale.US, "%.8f", cashDiff)} · فرق الربح المحقق: ${String.format(Locale.US, "%.8f", realizedDiff)}"
            } else "سيتم التحقق بعد تشغيل المحرك."
        )

        Text("آخر الصفقات (${trades.length()})", style = MaterialTheme.typography.titleLarge)
        for (i in 0 until minOf(trades.length(), 8)) {
            val item = trades.optJSONObject(i) ?: continue
            EngineInfoCard(
                "${item.optString("symbol")} · ${item.optString("side")} · ${item.optString("status")}",
                "صافي الربح: ${money(item.optDouble("net_pnl", 0.0))} · ${item.optString("closed_at", item.optString("opened_at"))}"
            )
        }
        Text(
            "المحرك الأصلي يعمل داخل عملية التطبيق دون FastAPI أو Uvicorn أو خادم استدلال. تشغيله في هذه الشاشة لا يضمن بقاءه نشطاً بعد إغلاق التطبيق أو إيقاف Android للعملية.",
            style = MaterialTheme.typography.bodySmall
        )
    }
}

@Composable
private fun MetricCard(label: String, value: String, modifier: Modifier = Modifier) {
    Card(modifier = modifier) {
        Column(modifier = Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(label, style = MaterialTheme.typography.labelMedium)
            Text(value, style = MaterialTheme.typography.titleMedium)
        }
    }
}

private fun money(value: Double): String = String.format(Locale.US, "%.2f USDT", value)


@Composable
private fun EngineInfoCard(title: String, body: String) {
    Card {
        Column(
            modifier = Modifier.fillMaxWidth().padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp)
        ) {
            Text(title, style = MaterialTheme.typography.titleSmall)
            Text(body, style = MaterialTheme.typography.bodyMedium)
        }
    }
}
