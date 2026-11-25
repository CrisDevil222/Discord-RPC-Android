package com.crisdevil.discordrpc

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

data class RpcUiState(
    val running: Boolean = false,
    val discordConnected: Boolean = false,
    val discordUsername: String = "",
    val activeGameName: String = "",
    val activePackage: String = "",
    val activeStateLine: String = "",
    val sessionStartMs: Long? = null,
    val pubgOcrActive: Boolean = false,
    val logs: List<String> = emptyList()
)

class RpcForegroundService : Service() {
    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private lateinit var prefs: AppPrefs
    private lateinit var appDetector: ForegroundAppDetector
    private lateinit var catalog: GameCatalog
    private lateinit var pubgDetector: PubgMobileOcrDetector
    private lateinit var gateway: DiscordGatewayClient

    private var loopJob: Job? = null
    private var activePackage: String? = null
    private var activeGame: GameInfo? = null
    private var sessionStartMs: Long? = null
    private var awaySinceMs: Long? = null
    private var lastPubgOcrMs: Long = 0L
    private var lastLoggedPkg: String = ""
    private var lastLoggedState: String = ""

    override fun onCreate() {
        super.onCreate()
        prefs = AppPrefs(this)
        appDetector = ForegroundAppDetector(this)
        catalog = GameCatalog(this)
        pubgDetector = PubgMobileOcrDetector(this)
        gateway = DiscordGatewayClient(
            prefs = prefs,
            onConnectionChanged = { connected, username ->
                _state.value = _state.value.copy(
                    discordConnected = connected,
                    discordUsername = username
                )
            },
            onLog = ::appendLog
        )
        ensureChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopEverything()
            return START_NOT_STICKY
        }

        val projCode = intent?.getIntExtra(EXTRA_PROJ_CODE, 0) ?: 0
        val projData: Intent? = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            intent?.getParcelableExtra(EXTRA_PROJ_DATA, Intent::class.java)
        } else {
            @Suppress("DEPRECATION")
            intent?.getParcelableExtra(EXTRA_PROJ_DATA)
        }
        val hasNewProjection = projCode != 0 && projData != null

        promoteForeground(withMediaProjection = hasNewProjection || pubgDetector.hasActiveProjection)

        if (hasNewProjection && projData != null) {
            val ok = pubgDetector.attachProjection(projCode, projData)
            appendLog(if (ok) "[Vision] PUBG Mobile 8-stage Screen OCR enabled." else "[!] Screen capture authorization failed.")
            _state.value = _state.value.copy(pubgOcrActive = ok)
        } else if (!prefs.pubgVisionEnabled && pubgDetector.hasActiveProjection) {
            pubgDetector.stopProjection()
            _state.value = _state.value.copy(pubgOcrActive = false)
        }

        if (loopJob?.isActive != true) {
            _state.value = _state.value.copy(
                running = true,
                discordUsername = prefs.discordUsername,
                pubgOcrActive = pubgDetector.hasActiveProjection
            )
            appendLog("[*] Started Discord RPC Mobile service.")
            gateway.start()
            loopJob = serviceScope.launch {
                runPollingLoop()
            }
        }
        return START_STICKY
    }

    private fun promoteForeground(withMediaProjection: Boolean) {
        val lang = prefs.language
        val notif = buildNotification(
            title = activeGame?.name ?: "Discord RPC",
            text = _state.value.activeStateLine.ifBlank { I18n.tr(lang, "notif_waiting") }
        )
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            var fgType = ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
            if (withMediaProjection) {
                fgType = fgType or ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION
            }
            startForeground(NOTIF_ID, notif, fgType)
        } else {
            startForeground(NOTIF_ID, notif)
        }
    }

    private suspend fun runPollingLoop() {
        while (serviceScope.isActive) {
            try {
                tickOnce()
            } catch (e: Exception) {
                appendLog("[!] Poll error: ${e.message}")
            }
            val sleepMs = if (activePackage != null) 2_500L else 3_500L
            delay(sleepMs)
        }
    }

    private suspend fun tickOnce() {
        val now = System.currentTimeMillis()
        val snapshot = appDetector.pollSnapshot()

        if (!snapshot.isScreenOn || snapshot.foregroundPackage.isNullOrBlank()) {
            handleAway(now, "screen off")
            return
        }

        val pkg = snapshot.foregroundPackage
        if (pkg != lastLoggedPkg && pkg != packageName) {
            appendLog("[System] Foreground: $pkg")
            lastLoggedPkg = pkg
        }

        if (catalog.isIgnoredPackage(pkg)) {
            if (pkg != packageName) {
                handleAway(now, "switched to $pkg")
            }
            return
        }

        val info = catalog.resolvePackage(pkg, prefs.autoDetectGames)
        if (!info.isGame) {
            handleAway(now, "switched to $pkg")
            return
        }

        awaySinceMs = null
        if (pkg != activePackage) {
            pubgDetector.resetSession()
            activePackage = pkg
            activeGame = info
            sessionStartMs = now
            lastLoggedState = ""
            appendLog("[+] Game detected: ${info.name}")
        }

        val game = activeGame ?: return
        val lang = prefs.language
        val devTag = formatDeviceTag(snapshot)

        val stateLine: String
        val largeText: String
        var partyId = ""
        var partySize: Pair<Int, Int>? = null

        if (game.detector == "pubg_mobile" && prefs.pubgVisionEnabled && pubgDetector.hasActiveProjection) {
            val shouldRunOcr = (now - lastPubgOcrMs) >= 4_500L
            if (shouldRunOcr) {
                lastPubgOcrMs = now
            }
            val res = pubgDetector.analyze(
                gameName = game.name,
                lang = lang,
                deviceTag = devTag,
                ocrEnabled = shouldRunOcr
            )
            if (res.resetTimer && prefs.resetTimerOnMatch) {
                sessionStartMs = now
            }
            stateLine = res.stateLine
            largeText = res.largeText
            partyId = res.partyId
            partySize = res.partySize
        } else {
            pubgDetector.pauseCapture()
            stateLine = I18n.playingState(lang, devTag)
            largeText = game.name
        }

        if (stateLine != lastLoggedState) {
            appendLog("[RPC] ${game.name} | $stateLine")
            lastLoggedState = stateLine
            updateNotification(game.name, stateLine)
        }

        val startMs = sessionStartMs ?: now
        val targetAppId = game.customClientId.ifBlank { prefs.clientId }
        gateway.updatePresence(
            RpcActivityPayload(
                appId = targetAppId,
                gameName = game.name,
                stateText = stateLine,
                iconUrl = game.iconUrl,
                largeText = largeText,
                startEpochMs = startMs,
                partyId = partyId,
                partySize = partySize
            )
        )

        _state.value = _state.value.copy(
            activeGameName = game.name,
            activePackage = game.packageName,
            activeStateLine = stateLine,
            sessionStartMs = startMs,
            pubgOcrActive = pubgDetector.hasActiveProjection
        )
    }

    private fun handleAway(nowMs: Long, reason: String) {
        if (activePackage == null) return
        val awayStart = awaySinceMs
        if (awayStart == null) {
            awaySinceMs = nowMs
            pubgDetector.pauseCapture()
            return
        }
        val graceMs = prefs.gracePeriodSec * 1_000L
        if (nowMs - awayStart >= graceMs) {
            appendLog("[RPC] Cleared presence ($reason).")
            gateway.clearPresenceNow()
            pubgDetector.resetSession()
            activePackage = null
            activeGame = null
            sessionStartMs = null
            awaySinceMs = null
            lastLoggedState = ""
            _state.value = _state.value.copy(
                activeGameName = "",
                activePackage = "",
                activeStateLine = "",
                sessionStartMs = null
            )
            updateNotification("Discord RPC", I18n.tr(prefs.language, "notif_waiting"))
        }
    }

    private fun formatDeviceTag(snapshot: PhoneSnapshot): String {
        val parts = mutableListOf<String>()
        if (prefs.showDeviceModel && snapshot.deviceModel.isNotBlank()) {
            parts.add(snapshot.deviceModel)
        }
        if (prefs.showBattery && snapshot.batteryPercent != null) {
            parts.add("${snapshot.batteryPercent}%")
        }
        return parts.joinToString(" • ")
    }

    private fun stopEverything() {
        loopJob?.cancel()
        loopJob = null
        pubgDetector.stopProjection()
        gateway.stop()
        activePackage = null
        activeGame = null
        sessionStartMs = null
        awaySinceMs = null
        appendLog("[*] Stopped Discord RPC service.")
        _state.value = _state.value.copy(
            running = false,
            discordConnected = false,
            activeGameName = "",
            activePackage = "",
            activeStateLine = "",
            sessionStartMs = null,
            pubgOcrActive = false
        )
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        loopJob?.cancel()
        pubgDetector.stopProjection()
        gateway.stop()
        serviceScope.cancel()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun ensureChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            val ch = NotificationChannel(
                CHANNEL_ID,
                "Discord RPC Background Monitor",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "Keeps Discord Rich Presence active while gaming"
                setShowBadge(false)
            }
            nm.createNotificationChannel(ch)
        }
    }

    private fun updateNotification(title: String, text: String) {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.notify(NOTIF_ID, buildNotification(title, text))
    }

    private fun buildNotification(title: String, text: String): Notification {
        val openIntent = Intent(this, MainActivity::class.java)
        val openPi = PendingIntent.getActivity(
            this,
            1,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val stopIntent = Intent(this, RpcForegroundService::class.java).apply {
            action = ACTION_STOP
        }
        val stopPi = PendingIntent.getService(
            this,
            2,
            stopIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_app_logo)
            .setContentTitle(title)
            .setContentText(text)
            .setContentIntent(openPi)
            .setOngoing(true)
            .setSilent(true)
            .addAction(0, I18n.tr(prefs.language, "notif_stop"), stopPi)
            .build()
    }

    private fun appendLog(msg: String) {
        val ts = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date())
        val updated = (_state.value.logs + "[$ts] $msg").takeLast(60)
        _state.value = _state.value.copy(logs = updated)
    }

    companion object {
        private const val CHANNEL_ID = "discord_rpc_mobile_channel"
        private const val NOTIF_ID = 2330
        const val ACTION_STOP = "com.crisdevil.discordrpc.ACTION_STOP"
        const val EXTRA_PROJ_CODE = "extra_proj_code"
        const val EXTRA_PROJ_DATA = "extra_proj_data"

        private val _state = MutableStateFlow(RpcUiState())
        val state: StateFlow<RpcUiState> = _state
    }
}
