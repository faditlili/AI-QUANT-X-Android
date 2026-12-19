package com.aiquantx.android

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.KeyStore
import javax.crypto.KeyGenerator
import javax.crypto.Mac
import javax.crypto.SecretKey

/** PIN verifier backed by a non-exportable Android Keystore HMAC key. */
internal object AppLockStore {
    private const val PREFS = "aiqx_app_lock"
    private const val VERIFIER = "pin_hmac"
    private const val ALIAS = "aiquantx_app_lock_hmac_v1"

    fun isConfigured(context: android.content.Context): Boolean =
        context.getSharedPreferences(PREFS, 0).contains(VERIFIER)

    fun setPin(context: android.content.Context, pin: String) {
        require(pin.length in 6..12 && pin.all(Char::isDigit)) { "استخدم رقماً سرياً من 6 إلى 12 أرقام." }
        val value = mac(pin)
        check(context.getSharedPreferences(PREFS, 0).edit().putString(VERIFIER, value).commit()) {
            "تعذر حفظ قفل التطبيق."
        }
    }

    fun verify(context: android.content.Context, pin: String): Boolean {
        val prefs = context.getSharedPreferences(PREFS, 0)
        val expected = prefs.getString(VERIFIER, null) ?: return false
        val now = System.currentTimeMillis()
        if (prefs.getLong("lock_until", 0L) > now) return false
        val accepted = runCatching {
            java.security.MessageDigest.isEqual(
                expected.chunked(2).map { it.toInt(16).toByte() }.toByteArray(),
                mac(pin).chunked(2).map { it.toInt(16).toByte() }.toByteArray()
            )
        }.getOrDefault(false)
        if (accepted) {
            prefs.edit().remove("failed_attempts").remove("lock_until").apply()
            return true
        }
        val attempts = prefs.getInt("failed_attempts", 0) + 1
        val delay = when {
            attempts >= 15 -> 30 * 60_000L
            attempts >= 10 -> 5 * 60_000L
            attempts >= 5 -> 30_000L
            else -> 0L
        }
        prefs.edit().putInt("failed_attempts", attempts)
            .putLong("lock_until", if (delay > 0) now + delay else 0L).apply()
        return false
    }

    private fun mac(pin: String): String {
        val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val key = (keyStore.getKey(ALIAS, null) as? SecretKey) ?: run {
            val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_HMAC_SHA256, "AndroidKeyStore")
            generator.init(
                KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_SIGN or KeyProperties.PURPOSE_VERIFY)
                    .setDigests(KeyProperties.DIGEST_SHA256)
                    .setUserAuthenticationRequired(false)
                    .build()
            )
            generator.generateKey()
        }
        return Mac.getInstance("HmacSHA256").run {
            init(key)
            doFinal(pin.toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it) }
        }
    }
}
