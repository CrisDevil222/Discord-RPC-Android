package com.crisdevil.discordrpc

import android.os.Build
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit

data class RpcActivityPayload(
    val appId: String,
    val gameName: String,
    val stateText: String,
    val iconUrl: String = "",
    val largeText: String = "",
    val startEpochMs: Long,
    val partyId: String = "",
    val partySize: Pair<Int, Int>? = null
)

class DiscordGatewayClient(
    private val prefs: AppPrefs,
    private val onConnectionChanged: (Boolean, String) -> Unit,
    private val onLog: (String) -> Unit
) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val http = OkHttpClient.Builder()
        .connectTimeout(12, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .pingInterval(25, TimeUnit.SECONDS)
        .build()

    @Volatile
    private var ws: WebSocket? = null

    @Volatile
    private var heartbeatJob: Job? = null

    @Volatile
    private var reconnectJob: Job? = null

    @Volatile
    private var shouldRun: Boolean = false

    @Volatile
    var isConnectedReady: Boolean = false
        private set

    @Volatile
    private var lastSeq: Int? = null

    @Volatile
    private var pendingActivity: RpcActivityPayload? = null

    @Volatile
    private var lastSentFingerprint: String = ""

    fun start() {
        val auth = prefs.discordToken
        if (auth.isBlank()) {
            onLog("[!] Discord auth key is empty.")
            return
        }
        shouldRun = true
        connectSocket(auth)
    }

    fun stop() {
        shouldRun = false
        reconnectJob?.cancel()
        heartbeatJob?.cancel()
        try {
            clearPresenceNow()
        } catch (_: Exception) {
        }
        try {
            ws?.close(1000, "Stopped by user")
        } catch (_: Exception) {
        }
        ws = null
        isConnectedReady = false
        lastSentFingerprint = ""
        onConnectionChanged(false, "")
    }

    private fun connectSocket(auth: String) {
        heartbeatJob?.cancel()
        try {
            ws?.cancel()
        } catch (_: Exception) {
        }

        val req = Request.Builder()
            .url("wss://gateway.discord.gg/?v=10&encoding=json")
            .build()

        ws = http.newWebSocket(req, object : WebSocketListener() {
            override fun onMessage(webSocket: WebSocket, text: String) {
                handleGatewayMessage(webSocket, text, auth)
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(code, reason)
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                isConnectedReady = false
                onConnectionChanged(false, prefs.discordUsername)
                if (code == 4004) {
                    onLog("[!] Discord rejected credentials (4004). Please check your auth key.")
                    shouldRun = false
                    return
                }
                scheduleReconnect(auth)
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                isConnectedReady = false
                onConnectionChanged(false, prefs.discordUsername)
                onLog("[!] Gateway disconnected: ${t.message ?: "network change"}")
                scheduleReconnect(auth)
            }
        })
    }

    private fun scheduleReconnect(auth: String) {
        if (!shouldRun) return
        reconnectJob?.cancel()
        reconnectJob = scope.launch {
            delay(5_000L)
            if (shouldRun) {
                onLog("[*] Reconnecting to Discord Gateway...")
                connectSocket(auth)
            }
        }
    }

    private fun handleGatewayMessage(webSocket: WebSocket, raw: String, auth: String) {
        try {
            val msg = JSONObject(raw)
            if (!msg.isNull("s")) {
                lastSeq = msg.optInt("s")
            }
            val op = msg.optInt("op", -1)
            val eventType = msg.optString("t", "")
            val data = msg.optJSONObject("d")

            when (op) {
                10 -> {
                    val intervalMs = data?.optLong("heartbeat_interval", 41_250L) ?: 41_250L
                    startHeartbeat(webSocket, intervalMs)
                    sendIdentify(webSocket, auth)
                }
                1 -> sendSingleHeartbeat(webSocket)
                7, 9 -> {
                    isConnectedReady = false
                    scheduleReconnect(auth)
                }
                0 -> {
                    if (eventType == "READY") {
                        val userObj = data?.optJSONObject("user")
                        val uname = userObj?.optString("username", "") ?: ""
                        if (uname.isNotBlank()) {
                            prefs.discordUsername = uname
                        }
                        isConnectedReady = true
                        lastSentFingerprint = ""
                        onConnectionChanged(true, uname)
                        onLog("[+] Connected to Discord Gateway${if (uname.isNotBlank()) " as $uname" else ""}!")
                        pendingActivity?.let { active ->
                            scope.launch { updatePresence(active) }
                        }
                    }
                }
            }
        } catch (_: Exception) {
        }
    }

    private fun startHeartbeat(webSocket: WebSocket, intervalMs: Long) {
        heartbeatJob?.cancel()
        heartbeatJob = scope.launch {
            delay(1_500L)
            while (isActive && shouldRun) {
                sendSingleHeartbeat(webSocket)
                delay(intervalMs.coerceAtLeast(15_000L))
            }
        }
    }

    private fun sendSingleHeartbeat(webSocket: WebSocket) {
        val hb = JSONObject().apply {
            put("op", 1)
            val seq = lastSeq
            if (seq != null) put("d", seq) else put("d", JSONObject.NULL)
        }
        webSocket.send(hb.toString())
    }

    private fun sendIdentify(webSocket: WebSocket, auth: String) {
        val props = JSONObject().apply {
            put("os", "Android")
            put("browser", "Discord Android")
            put("device", Build.MODEL ?: "Android")
        }
        val d = JSONObject().apply {
            put("token", auth)
            put("capabilities", 65)
            put("properties", props)
            put("compress", false)
        }
        val pkt = JSONObject().apply {
            put("op", 2)
            put("d", d)
        }
        webSocket.send(pkt.toString())
    }

    suspend fun updatePresence(activity: RpcActivityPayload) {
        pendingActivity = activity
        val socket = ws ?: return
        if (!isConnectedReady) return

        val mpImage = if (activity.iconUrl.isNotBlank()) {
            resolveExternalAsset(activity.appId, activity.iconUrl)
        } else {
            ""
        }

        val (detailsLine, stateLine) = splitCleanLines(
            stateText = activity.stateText,
            hasParty = activity.partySize != null
        )

        val fingerprint = listOf(
            activity.appId,
            activity.gameName,
            detailsLine ?: "",
            stateLine ?: "",
            mpImage,
            activity.startEpochMs.toString(),
            activity.partySize?.toString() ?: ""
        ).joinToString("|")

        if (fingerprint == lastSentFingerprint) return

        val actObj = JSONObject().apply {
            put("application_id", activity.appId)
            put("name", activity.gameName.take(128))
            put("type", 0) // Playing
            put("status_display_type", 0) // Name -> "Playing <gameName>"
            if (!detailsLine.isNullOrBlank()) {
                put("details", detailsLine.take(128))
            }
            if (!stateLine.isNullOrBlank()) {
                put("state", stateLine.take(128))
            }
            put("timestamps", JSONObject().apply {
                put("start", activity.startEpochMs)
            })
            if (mpImage.isNotBlank()) {
                put("assets", JSONObject().apply {
                    put("large_image", mpImage)
                    put("large_text", activity.largeText.ifBlank { activity.gameName }.take(128))
                })
            }
            if (activity.partyId.isNotBlank() && activity.partySize != null) {
                put("party", JSONObject().apply {
                    put("id", activity.partyId)
                    put("size", JSONArray().put(activity.partySize.first).put(activity.partySize.second))
                })
            }
        }

        val payload = JSONObject().apply {
            put("op", 3)
            put("d", JSONObject().apply {
                put("since", 0)
                put("activities", JSONArray().put(actObj))
                put("status", prefs.userStatus)
                put("afk", false)
            })
        }

        if (socket.send(payload.toString())) {
            lastSentFingerprint = fingerprint
        }
    }

    fun clearPresenceNow() {
        pendingActivity = null
        lastSentFingerprint = ""
        val socket = ws ?: return
        if (!isConnectedReady) return

        val payload = JSONObject().apply {
            put("op", 3)
            put("d", JSONObject().apply {
                put("since", 0)
                put("activities", JSONArray())
                put("status", prefs.userStatus)
                put("afk", true)
            })
        }
        socket.send(payload.toString())
    }

    private fun splitCleanLines(stateText: String, hasParty: Boolean): Pair<String?, String?> {
        val clean = stateText.trim()
        if (clean.isBlank()) return Pair(null, null)
        if (clean.contains(" • ")) {
            val head = clean.substringBefore(" • ").trim()
            val tail = clean.substringAfter(" • ").trim()
            if (head.length >= 2 && tail.length >= 2) {
                return Pair(head, tail)
            }
        }
        return if (hasParty) Pair(null, clean) else Pair(clean, null)
    }

    private fun resolveExternalAsset(appId: String, imageUrl: String): String {
        if (imageUrl.startsWith("mp:")) return imageUrl
        prefs.getCachedExternalAsset(appId, imageUrl)?.let { return it }

        val auth = prefs.discordToken
        if (auth.isBlank()) return ""

        return try {
            val bodyJson = JSONObject().apply {
                put("urls", JSONArray().put(imageUrl))
            }
            val req = Request.Builder()
                .url("https://discord.com/api/v9/applications/$appId/external-assets")
                .header("Authorization", auth)
                .header("Content-Type", "application/json")
                .post(bodyJson.toString().toRequestBody("application/json".toMediaType()))
                .build()

            http.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) return ""
                val arr = JSONArray(resp.body?.string() ?: "[]")
                if (arr.length() == 0) return ""
                val rawPath = arr.optJSONObject(0)?.optString("external_asset_path", "") ?: ""
                if (rawPath.isBlank()) return ""
                val mp = if (rawPath.startsWith("mp:")) rawPath else "mp:$rawPath"
                prefs.putCachedExternalAsset(appId, imageUrl, mp)
                mp
            }
        } catch (_: Exception) {
            ""
        }
    }
}
