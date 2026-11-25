package com.crisdevil.discordrpc

import android.content.Context
import android.content.SharedPreferences
import java.util.Locale

class AppPrefs(context: Context) {
    private val prefs: SharedPreferences =
        context.applicationContext.getSharedPreferences("discord_rpc_mobile_prefs", Context.MODE_PRIVATE)
    private val assetPrefs: SharedPreferences =
        context.applicationContext.getSharedPreferences("discord_external_assets", Context.MODE_PRIVATE)

    var language: String
        get() {
            val defaultLang = if (Locale.getDefault().language.lowercase().startsWith("vi")) "vi" else "en"
            return I18n.normalizeLang(prefs.getString("language", defaultLang) ?: defaultLang)
        }
        set(value) = prefs.edit().putString("language", I18n.normalizeLang(value)).apply()

    var discordToken: String
        get() = (prefs.getString("discord_token", "") ?: "").trim()
        set(value) = prefs.edit().putString("discord_token", value.trim().trim('"')).apply()

    var discordUsername: String
        get() = prefs.getString("discord_username", "") ?: ""
        set(value) = prefs.edit().putString("discord_username", value).apply()

    var clientId: String
        get() = (prefs.getString("client_id", DEFAULT_CLIENT_ID) ?: DEFAULT_CLIENT_ID).trim().ifEmpty { DEFAULT_CLIENT_ID }
        set(value) = prefs.edit().putString("client_id", value.trim().ifEmpty { DEFAULT_CLIENT_ID }).apply()

    var gracePeriodSec: Int
        get() = prefs.getInt("grace_period_sec", 45).coerceIn(5, 300)
        set(value) = prefs.edit().putInt("grace_period_sec", value.coerceIn(5, 300)).apply()

    var autoDetectGames: Boolean
        get() = prefs.getBoolean("auto_detect_games", true)
        set(value) = prefs.edit().putBoolean("auto_detect_games", value).apply()

    var pubgVisionEnabled: Boolean
        get() = prefs.getBoolean("pubg_vision_enabled", false)
        set(value) = prefs.edit().putBoolean("pubg_vision_enabled", value).apply()

    var resetTimerOnMatch: Boolean
        get() = prefs.getBoolean("reset_timer_on_match", false)
        set(value) = prefs.edit().putBoolean("reset_timer_on_match", value).apply()

    var showDeviceModel: Boolean
        get() = prefs.getBoolean("show_device_model", false)
        set(value) = prefs.edit().putBoolean("show_device_model", value).apply()

    var showBattery: Boolean
        get() = prefs.getBoolean("show_battery", false)
        set(value) = prefs.edit().putBoolean("show_battery", value).apply()

    var userStatus: String
        get() = prefs.getString("user_status", "online") ?: "online"
        set(value) = prefs.edit().putString("user_status", value).apply()

    fun getCachedExternalAsset(appId: String, imageUrl: String): String? {
        return assetPrefs.getString("$appId|$imageUrl", null)
    }

    fun putCachedExternalAsset(appId: String, imageUrl: String, mpPath: String) {
        assetPrefs.edit().putString("$appId|$imageUrl", mpPath).apply()
    }

    companion object {
        const val DEFAULT_CLIENT_ID = "1454094403076358187"
    }
}
