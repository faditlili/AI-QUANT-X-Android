package com.aiquantx.android

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.ui.graphics.Color
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch

class AppSettingsActivity : ComponentActivity() {
    override fun onResume() {
        super.onResume()
        if (!AppLockSession.unlocked && !isFinishing) {
            startActivity(android.content.Intent(this, AppLockActivity::class.java))
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val saved = TelegramSecretStore.load(this)
        setContent {
            MaterialTheme(colorScheme = darkColorScheme(
                primary = Color(0xFFD6FF1F), secondary = Color(0xFFD6FF1F),
                background = Color.Black, surface = Color(0xFF131313),
                onPrimary = Color.Black, onBackground = Color(0xFFF5F5F5),
                onSurface = Color(0xFFF5F5F5)
            )) {
                val scope = rememberCoroutineScope()
                var token by remember { mutableStateOf(saved?.first.orEmpty()) }
                var chatId by remember { mutableStateOf(saved?.second.orEmpty()) }
                var busy by remember { mutableStateOf(false) }
                var message by remember { mutableStateOf("") }
                var enabled by remember { mutableStateOf(saved != null) }
                Surface(Modifier.fillMaxSize(), color = Color.Black) {
                    Column(Modifier.fillMaxSize().padding(20.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        Text("إعدادات AI-QUANT-X", style = MaterialTheme.typography.headlineSmall)
                        Text("حماية التطبيق", style = MaterialTheme.typography.titleMedium)
                        Text("تم تأمين التطبيق برمز PIN عند الإعداد الأول. تبقى الجلسة مفتوحة أثناء التنقل والعودة من الخلفية على هذا الجهاز.")
                        HorizontalDivider(color = Color(0xFF292929))
                        Surface(color = Color(0xFF131313), shape = RoundedCornerShape(24.dp),
                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF292929))) {
                          Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        Text("إشعارات Telegram", style = MaterialTheme.typography.titleMedium, color = Color(0xFFD6FF1F))
                        Text("أنشئ Bot عبر BotFather واستخدم محادثة خاصة معه. أدخل Chat ID الشخصي (وليس معرّف مجموعة). تتوفر التنبيهات وأوامر الإدارة أثناء تشغيل محرك التطبيق فقط؛ جميع الأوامر تخص المحاكاة الورقية.")
                        OutlinedTextField(value = token, onValueChange = { token = it.trim() },
                            modifier = Modifier.fillMaxWidth(), label = { Text("Telegram Bot Token") },
                            visualTransformation = PasswordVisualTransformation(),
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password), singleLine = true)
                        OutlinedTextField(value = chatId, onValueChange = { chatId = it.trim() },
                            modifier = Modifier.fillMaxWidth(), label = { Text("Private Chat ID") },
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), singleLine = true)
                        Text(if (enabled) "الحالة: بيانات محفوظة ومشفّرة" else "الحالة: غير مهيأ")
                        if (message.isNotBlank()) Text(message, color = MaterialTheme.colorScheme.primary)
                        Button(modifier = Modifier.fillMaxWidth(), enabled = !busy && token.isNotBlank() && chatId.isNotBlank(),
                            onClick = {
                                scope.launch {
                                    busy = true; message = ""
                                    val result = runCatching {
                                        PythonEngineController.configureTelegram(token, chatId)
                                        PythonEngineController.testTelegram()
                                        TelegramSecretStore.save(this@AppSettingsActivity, token, chatId)
                                    }
                                    busy = false
                                    if (result.isSuccess) {
                                        enabled = true
                                        message = "تم التحقق من Telegram. التنبيهات وأوامر /status و/risk و/pause و/resume وغيرها تعمل أثناء تشغيل المحرك."
                                    } else {
                                        runCatching { PythonEngineController.configureTelegram("", "") }
                                        val reason = result.exceptionOrNull()?.message ?: "خطأ غير معروف"
                                        message = "فشل الاختبار: $reason"
                                    }
                                }
                            }) { Text(if (busy) "جارٍ الاختبار…" else "حفظ واختبار الاتصال") }
                        OutlinedButton(modifier = Modifier.fillMaxWidth(), enabled = !busy && enabled,
                            onClick = {
                                scope.launch {
                                    busy = true
                                    TelegramSecretStore.clear(this@AppSettingsActivity)
                                    runCatching { PythonEngineController.configureTelegram("", "") }
                                    enabled = false; token = ""; chatId = ""; busy = false
                                    message = "تم تعطيل إشعارات Telegram وحذف بياناتها المشفّرة."
                                }
                            }) { Text("تعطيل Telegram وحذف بياناته") }
                        Text("لا ترسل Bot Token لأي شخص. يُحفظ مشفّراً بمفتاح AES-GCM داخل Android Keystore.",
                            style = MaterialTheme.typography.bodySmall, color = Color(0xFF999999))
                          }
                        }
                        Spacer(Modifier.weight(1f))
                        TextButton(onClick = { finish() }) { Text("العودة") }
                    }
                }
            }
        }
    }
}
