package com.crisdevil.discordrpc

import android.content.Context
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import android.os.Build
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.util.concurrent.TimeUnit

data class GameInfo(
    val packageName: String,
    val name: String,
    val isGame: Boolean,
    val detector: String = "generic",
    val iconUrl: String = "",
    val storeUrl: String = "",
    val customClientId: String = ""
)

class GameCatalog(
    private val context: Context,
    private val http: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(6, TimeUnit.SECONDS)
        .readTimeout(6, TimeUnit.SECONDS)
        .build()
) {
    private val bundled: MutableMap<String, GameInfo> = mutableMapOf()
    private val cacheFile = File(context.filesDir, "playstore_metadata_cache.json")
    private val storeCache: MutableMap<String, JSONObject> = mutableMapOf()

    private val ignoredPackages = setOf(
        context.packageName,
        "com.discord",
        "com.android.systemui",
        "com.android.settings",
        "com.android.permissioncontroller",
        "com.google.android.permissioncontroller",
        "com.vng.inputmethod.labankey",
        "com.google.android.inputmethod.latin",
        "com.vivo.gamewatch",
        "com.vivo.gamecube",
        "com.vivo.smartmultiwindow",
        "com.vivo.floatingball",
        "com.bbk.launcher2",
        "com.android.launcher",
        "com.android.launcher3",
        "com.google.android.apps.nexuslauncher",
        "com.miui.home",
        "com.sec.android.app.launcher",
        "com.facebook.orca",
        "com.zing.zalo"
    )

    init {
        loadBundledAssets()
        loadDiskCache()
    }

    private fun loadBundledAssets() {
        try {
            val raw = context.assets.open("games.json").bufferedReader().use { it.readText() }
            val obj = JSONObject(raw)
            val keys = obj.keys()
            while (keys.hasNext()) {
                val pkg = keys.next()
                val item = obj.optJSONObject(pkg) ?: continue
                bundled[pkg] = GameInfo(
                    packageName = pkg,
                    name = item.optString("name", pkg),
                    isGame = true,
                    detector = item.optString("detector", "generic"),
                    iconUrl = item.optString("icon", ""),
                    storeUrl = item.optString("url", ""),
                    customClientId = item.optString("client_id", "")
                )
            }
        } catch (_: Exception) {
        }
    }

    private fun loadDiskCache() {
        if (!cacheFile.exists()) return
        try {
            val obj = JSONObject(cacheFile.readText())
            val keys = obj.keys()
            while (keys.hasNext()) {
                val k = keys.next()
                obj.optJSONObject(k)?.let { storeCache[k] = it }
            }
        } catch (_: Exception) {
        }
    }

    @Synchronized
    private fun saveDiskCache() {
        try {
            val root = JSONObject()
            for ((k, v) in storeCache) {
                root.put(k, v)
            }
            cacheFile.writeText(root.toString(2))
        } catch (_: Exception) {
        }
    }

    fun isIgnoredPackage(pkg: String): Boolean {
        if (pkg.isBlank() || pkg in ignoredPackages) return true
        if (pkg.contains("inputmethod") || pkg.contains("launcher") || pkg.startsWith("com.android.providers")) {
            return true
        }
        return false
    }

    fun resolvePackage(pkg: String, autoDetect: Boolean): GameInfo {
        if (isIgnoredPackage(pkg)) {
            return GameInfo(pkg, pkg, isGame = false)
        }

        bundled[pkg]?.let { preset ->
            if (preset.iconUrl.isNotBlank()) return preset
            val store = getOrFetchPlayStore(pkg)
            val icon = store.optString("icon", "")
            val url = store.optString("url", preset.storeUrl)
            return preset.copy(iconUrl = icon, storeUrl = url)
        }

        if (!autoDetect) {
            return GameInfo(pkg, pkg, isGame = false)
        }

        val pm = context.packageManager
        val appInfo = try {
            pm.getApplicationInfo(pkg, 0)
        } catch (_: PackageManager.NameNotFoundException) {
            null
        }

        val isSystemClassifiedGame = appInfo != null && (
            (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && appInfo.category == ApplicationInfo.CATEGORY_GAME) ||
                ((appInfo.flags and ApplicationInfo.FLAG_IS_GAME) != 0)
            )

        val store = getOrFetchPlayStore(pkg)
        val isPlayGame = store.optBoolean("is_game", false)
        if (!isSystemClassifiedGame && !isPlayGame) {
            return GameInfo(pkg, pkg, isGame = false)
        }

        val localLabel = try {
            if (appInfo != null) pm.getApplicationLabel(appInfo).toString().trim() else ""
        } catch (_: Exception) {
            ""
        }
        val playTitle = store.optString("title", "").trim()
        val finalName = when {
            localLabel.isNotBlank() && localLabel != pkg -> localLabel
            playTitle.isNotBlank() -> playTitle
            else -> pkg.substringAfterLast('.').replace('_', ' ').replaceFirstChar { it.uppercase() }
        }

        return GameInfo(
            packageName = pkg,
            name = finalName,
            isGame = true,
            detector = if (pkg.contains("pubg") || pkg.startsWith("com.tencent.ig")) "pubg_mobile" else "generic",
            iconUrl = store.optString("icon", ""),
            storeUrl = store.optString("url", "")
        )
    }

    fun listInstalledGames(): List<GameInfo> {
        val pm = context.packageManager
        val installed = try {
            pm.getInstalledApplications(0)
        } catch (_: Exception) {
            emptyList()
        }
        val result = mutableListOf<GameInfo>()
        for (app in installed) {
            val pkg = app.packageName ?: continue
            if (isIgnoredPackage(pkg)) continue
            val preset = bundled[pkg]
            if (preset != null) {
                result.add(preset)
                continue
            }
            val isGame = (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && app.category == ApplicationInfo.CATEGORY_GAME) ||
                ((app.flags and ApplicationInfo.FLAG_IS_GAME) != 0)
            if (isGame) {
                val label = try {
                    pm.getApplicationLabel(app).toString().trim()
                } catch (_: Exception) {
                    pkg
                }
                val cachedIcon = storeCache[pkg]?.optString("icon", "") ?: ""
                result.add(
                    GameInfo(
                        packageName = pkg,
                        name = label.ifBlank { pkg },
                        isGame = true,
                        detector = "generic",
                        iconUrl = cachedIcon
                    )
                )
            }
        }
        return result.sortedBy { it.name.lowercase() }
    }

    private fun getOrFetchPlayStore(pkg: String): JSONObject {
        synchronized(this) {
            storeCache[pkg]?.let { return it }
        }
        val storeUrl = "https://play.google.com/store/apps/details?id=$pkg&hl=vi&gl=vn"
        val record = JSONObject().apply {
            put("title", "")
            put("icon", "")
            put("url", "")
            put("is_game", false)
        }
        try {
            val req = Request.Builder()
                .url(storeUrl)
                .header("User-Agent", "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/126.0.0.0 Mobile Safari/537.36")
                .build()
            http.newCall(req).execute().use { resp ->
                if (resp.isSuccessful) {
                    val html = resp.body?.string() ?: ""
                    val ogImage = Regex("""<meta\s+property="og:image"\s+content="([^"]+)"""")
                        .find(html)?.groupValues?.getOrNull(1) ?: ""
                    val ogTitleRaw = Regex("""<meta\s+property="og:title"\s+content="([^"]+)"""")
                        .find(html)?.groupValues?.getOrNull(1) ?: ""
                    val cleanTitle = ogTitleRaw
                        .substringBefore(" - Apps on Google Play")
                        .substringBefore(" - Ứng dụng trên Google Play")
                        .trim()
                    val isGame = html.contains("GAME_") || html.contains("\"applicationCategory\":\"GAME")
                    if (ogImage.isNotBlank()) {
                        record.put("icon", ogImage)
                        record.put("title", cleanTitle)
                        record.put("url", storeUrl)
                        record.put("is_game", isGame)
                    }
                }
            }
        } catch (_: Exception) {
        }
        synchronized(this) {
            storeCache[pkg] = record
            saveDiskCache()
        }
        return record
    }
}
