package com.aiquantx.android

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

private val LockBackground = Color(0xFF000000)
private val LockPanel = Color(0xFF131313)
private val LockBlue = Color(0xFFD6FF1F)
private val LockMuted = Color(0xFF8E8E8E)

class AppLockActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setFinishOnTouchOutside(false)
        val configured = AppLockStore.isConfigured(this)
        setContent {
            var pin by remember { mutableStateOf("") }
            var confirmation by remember { mutableStateOf("") }
            var error by remember { mutableStateOf("") }
            var busy by remember { mutableStateOf(false) }
            var destination by remember { mutableStateOf("dashboard") }

            MaterialTheme {
                Surface(modifier = Modifier.fillMaxSize(), color = LockBackground) {
                    Box(
                        modifier = Modifier
                            .fillMaxSize()
                            .background(Brush.verticalGradient(listOf(Color(0xFF131313), LockBackground, Color(0xFF000000))))
                    ) {
                        Column(
                            modifier = Modifier
                                .fillMaxSize()
                                .verticalScroll(rememberScrollState())
                                .padding(horizontal = 24.dp, vertical = 28.dp),
                            horizontalAlignment = Alignment.CenterHorizontally,
                            verticalArrangement = Arrangement.Center
                        ) {
                            Box(
                                modifier = Modifier
                                    .size(112.dp)
                                    .clip(CircleShape)
                                    .background(Brush.linearGradient(listOf(Color(0xFF262626), Color(0xFF131313))))
                                    .border(1.dp, Color(0xFF3A3A3A), CircleShape),
                                contentAlignment = Alignment.Center
                            ) {
                                Image(
                                    painter = painterResource(id = R.drawable.aiquantx_android_mascot),
                                    contentDescription = "AI-QUANT-X",
                                    modifier = Modifier.size(94.dp),
                                    contentScale = ContentScale.Fit
                                )
                            }
                            Spacer(Modifier.height(18.dp))
                            Text(
                                "AI-QUANT-X",
                                color = Color.White,
                                fontSize = 25.sp,
                                fontWeight = FontWeight.Bold,
                                letterSpacing = 2.2.sp
                            )
                            Spacer(Modifier.height(8.dp))
                            Text(
                                "SECURE ACCESS  ·  ANDROID",
                                color = LockBlue,
                                fontSize = 10.sp,
                                fontWeight = FontWeight.SemiBold,
                                letterSpacing = 2.sp
                            )
                            Spacer(Modifier.height(26.dp))

                            Column(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .clip(RoundedCornerShape(26.dp))
                                    .background(LockPanel)
                                    .border(1.dp, Color(0xFF243B58), RoundedCornerShape(26.dp))
                                    .padding(22.dp),
                                verticalArrangement = Arrangement.spacedBy(14.dp)
                            ) {
                                Text(
                                    if (configured) "مرحباً بعودتك" else "تأمين مساحة العمل",
                                    color = Color.White,
                                    style = MaterialTheme.typography.headlineSmall,
                                    fontWeight = FontWeight.Bold,
                                    modifier = Modifier.fillMaxWidth(),
                                    textAlign = TextAlign.Start
                                )
                                Text(
                                    if (configured) "أدخل رمز PIN للمتابعة إلى لوحة AI-QUANT-X." else "أنشئ رمز PIN لحماية لوحة التداول والمساعد المحلي والبيانات المحفوظة على هذا الهاتف.",
                                    color = LockMuted,
                                    style = MaterialTheme.typography.bodyMedium,
                                    lineHeight = 22.sp
                                )
                                OutlinedTextField(
                                    value = pin,
                                    onValueChange = { if (it.length <= 12 && it.all(Char::isDigit)) { pin = it; error = "" } },
                                    modifier = Modifier.fillMaxWidth(),
                                    label = { Text("رمز PIN · من 6 إلى 12 رقماً") },
                                    visualTransformation = PasswordVisualTransformation(),
                                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword),
                                    singleLine = true,
                                    shape = RoundedCornerShape(14.dp),
                                    colors = OutlinedTextFieldDefaults.colors(
                                        focusedTextColor = Color.White,
                                        unfocusedTextColor = Color.White,
                                        focusedBorderColor = LockBlue,
                                        unfocusedBorderColor = Color(0xFF555555),
                                        focusedLabelColor = LockBlue,
                                        unfocusedLabelColor = LockMuted,
                                        cursorColor = LockBlue,
                                        focusedContainerColor = Color(0xFF1B1B1B),
                                        unfocusedContainerColor = Color(0xFF1B1B1B)
                                    )
                                )
                                if (!configured) {
                                    OutlinedTextField(
                                        value = confirmation,
                                        onValueChange = { if (it.length <= 12 && it.all(Char::isDigit)) { confirmation = it; error = "" } },
                                        modifier = Modifier.fillMaxWidth(),
                                        label = { Text("تأكيد رمز PIN") },
                                        visualTransformation = PasswordVisualTransformation(),
                                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword),
                                        singleLine = true,
                                        shape = RoundedCornerShape(14.dp),
                                        colors = OutlinedTextFieldDefaults.colors(
                                            focusedTextColor = Color.White,
                                            unfocusedTextColor = Color.White,
                                            focusedBorderColor = LockBlue,
                                            unfocusedBorderColor = Color(0xFF555555),
                                            focusedLabelColor = LockBlue,
                                            unfocusedLabelColor = LockMuted,
                                            cursorColor = LockBlue,
                                            focusedContainerColor = Color(0xFF1B1B1B),
                                            unfocusedContainerColor = Color(0xFF1B1B1B)
                                        )
                                    )
                                }
                                if (error.isNotBlank()) {
                                    Text(error, color = Color(0xFFFF8585), style = MaterialTheme.typography.bodySmall)
                                }
                                Button(
                                    modifier = Modifier.fillMaxWidth().height(54.dp),
                                    enabled = !busy && pin.length in 6..12 && (configured || confirmation.length in 6..12),
                                    shape = RoundedCornerShape(15.dp),
                                    colors = ButtonDefaults.buttonColors(
                                        containerColor = Color(0xFFD6FF1F),
                                        contentColor = Color.Black,
                                        disabledContainerColor = Color(0xFF26394D),
                                        disabledContentColor = Color(0xFF8192A6)
                                    ),
                                    onClick = {
                                        if (!configured && pin != confirmation) {
                                            error = "رمز PIN وتأكيده غير متطابقين."
                                        } else {
                                            busy = true
                                            val accepted = if (configured) AppLockStore.verify(this@AppLockActivity, pin)
                                                else runCatching { AppLockStore.setPin(this@AppLockActivity, pin); true }.getOrDefault(false)
                                            busy = false
                                            if (accepted) {
                                                AppLockSession.unlock(this@AppLockActivity)
                                                val target = when (destination) {
                                                    "settings" -> AppSettingsActivity::class.java
                                                    else -> MainActivity::class.java
                                                }
                                                startActivity(Intent(this@AppLockActivity, target).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP))
                                                finish()
                                            } else {
                                                error = if (configured) "الرمز غير صحيح أو تم إيقاف المحاولات مؤقتاً. حاول لاحقاً." else "تعذر إعداد الحماية. أعد المحاولة."
                                                pin = ""
                                                confirmation = ""
                                            }
                                        }
                                    }
                                ) {
                                    Text(
                                        if (busy) "جارٍ التحقق…" else when (destination) {
                                            "settings" -> "فتح الإعدادات بأمان"
                                            else -> if (configured) "فتح التطبيق بأمان" else "تفعيل الحماية"
                                        },
                                        fontWeight = FontWeight.Bold
                                    )
                                }
                                Button(
                                    modifier = Modifier.fillMaxWidth().height(50.dp),
                                    enabled = !busy,
                                    shape = RoundedCornerShape(14.dp),
                                    colors = ButtonDefaults.buttonColors(
                                        containerColor = Color(0xFF1B1B1B),
                                        contentColor = Color.White
                                    ),
                                    onClick = { destination = "settings" }
                                ) { Text("إعدادات Telegram", fontWeight = FontWeight.SemiBold) }
                            }
                            Spacer(Modifier.height(18.dp))
                            Text(
                                "محمي بواسطة Android Keystore  ·  لا يتم حفظ رمز PIN كنص صريح",
                                color = LockMuted,
                                fontSize = 11.sp,
                                textAlign = TextAlign.Center,
                                lineHeight = 17.sp
                            )
                        }
                    }
                }
            }
        }
    }

    @Deprecated("Deprecated in Android")
    override fun onBackPressed() {
        moveTaskToBack(true)
    }
}
