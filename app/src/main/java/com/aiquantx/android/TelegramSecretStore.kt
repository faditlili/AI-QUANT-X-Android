package com.aiquantx.android

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.nio.ByteBuffer
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Encrypts Telegram credentials with an AES-GCM key held by Android Keystore. */
internal object TelegramSecretStore {
    private const val PREFS = "aiqx_telegram_secure"
    private const val VALUE = "encrypted_credentials"
    private const val ALIAS = "aiquantx_telegram_aes_gcm_v1"

    fun save(context: Context, token: String, chatId: String) {
        require(token.matches(Regex("[0-9]{5,20}:[A-Za-z0-9_-]{20,}"))) { "صيغة Bot Token غير صحيحة." }
        require(chatId.matches(Regex("-?[0-9]{1,24}"))) { "Chat ID غير صحيح." }
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key())
        val encrypted = cipher.doFinal("$token\n$chatId".toByteArray(Charsets.UTF_8))
        val packed = ByteBuffer.allocate(4 + cipher.iv.size + encrypted.size)
            .putInt(cipher.iv.size).put(cipher.iv).put(encrypted).array()
        check(context.getSharedPreferences(PREFS, 0).edit()
            .putString(VALUE, Base64.encodeToString(packed, Base64.NO_WRAP)).commit()) {
            "تعذر حفظ إعدادات Telegram."
        }
    }

    fun load(context: Context): Pair<String, String>? = runCatching {
        val encoded = context.getSharedPreferences(PREFS, 0).getString(VALUE, null) ?: return null
        val packed = ByteBuffer.wrap(Base64.decode(encoded, Base64.NO_WRAP))
        val ivSize = packed.int
        require(ivSize in 12..16 && packed.remaining() > ivSize)
        val iv = ByteArray(ivSize).also(packed::get)
        val encrypted = ByteArray(packed.remaining()).also(packed::get)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, iv))
        val parts = cipher.doFinal(encrypted).toString(Charsets.UTF_8).split("\n", limit = 2)
        require(parts.size == 2)
        parts[0] to parts[1]
    }.getOrNull()

    fun clear(context: Context) {
        context.getSharedPreferences(PREFS, 0).edit().remove(VALUE).apply()
    }

    private fun key(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (store.getKey(ALIAS, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        generator.init(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256).setRandomizedEncryptionRequired(true).build())
        return generator.generateKey()
    }
}
