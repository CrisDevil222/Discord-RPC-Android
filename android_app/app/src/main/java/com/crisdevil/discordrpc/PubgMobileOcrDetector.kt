package com.crisdevil.discordrpc

import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Handler
import android.os.Looper
import android.util.DisplayMetrics
import android.view.WindowManager
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.text.TextRecognition
import com.google.mlkit.vision.text.latin.TextRecognizerOptions
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

data class PubgDetectionResult(
    val stateLine: String,
    val largeText: String,
    val partyId: String = "",
    val partySize: Pair<Int, Int>? = null,
    val resetTimer: Boolean = false
)

class PubgMobileOcrDetector(private val context: Context) {
    private val recognizer = TextRecognition.getClient(TextRecognizerOptions.DEFAULT_OPTIONS)
    private var mediaProjection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var imageReader: ImageReader? = null
    private var currentWidth = 0
    private var currentHeight = 0

    var scene: String = "UNKNOWN"
        private set
    private var playMode: String = ""
    private var mapName: String = ""
    private var rankedLabel: String = ""
    private var isThemedEvent: Boolean = false
    private var teamMode: String = ""
    private var maxTeamSize: Int = 4
    private var teamCount: Int? = null
    private var perspective: String = ""
    private var resultPlacement: String = ""

    val hasActiveProjection: Boolean
        get() = mediaProjection != null

    fun attachProjection(resultCode: Int, data: Intent): Boolean {
        stopProjection()
        return try {
            val mgr = context.getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
            val mp = mgr.getMediaProjection(resultCode, data) ?: return false
            mp.registerCallback(object : MediaProjection.Callback() {
                override fun onStop() {
                    releaseDisplay()
                    mediaProjection = null
                }
            }, Handler(Looper.getMainLooper()))
            mediaProjection = mp
            true
        } catch (_: Exception) {
            false
        }
    }

    fun resetSession() {
        scene = "UNKNOWN"
        playMode = ""
        mapName = ""
        rankedLabel = ""
        isThemedEvent = false
        teamMode = ""
        maxTeamSize = 4
        teamCount = null
        perspective = ""
        resultPlacement = ""
        releaseDisplay()
    }

    fun stopProjection() {
        releaseDisplay()
        try {
            mediaProjection?.stop()
        } catch (_: Exception) {
        }
        mediaProjection = null
    }

    fun pauseCapture() {
        releaseDisplay()
    }

    private fun releaseDisplay() {
        try {
            virtualDisplay?.release()
        } catch (_: Exception) {
        }
        virtualDisplay = null
        try {
            imageReader?.close()
        } catch (_: Exception) {
        }
        imageReader = null
        currentWidth = 0
        currentHeight = 0
    }

    private fun captureLandscapeBitmap(): Bitmap? {
        val mp = mediaProjection ?: return null
        val wm = context.getSystemService(Context.WINDOW_SERVICE) as WindowManager
        val dm = DisplayMetrics()
        @Suppress("DEPRECATION")
        wm.defaultDisplay.getRealMetrics(dm)

        val rawW = dm.widthPixels
        val rawH = dm.heightPixels
        if (rawW <= rawH) {
            // PUBG Mobile runs in landscape
            return null
        }

        val scale = (960f / rawW.toFloat()).coerceAtMost(1f)
        val targetW = ((rawW * scale).toInt() / 2 * 2).coerceAtLeast(640)
        val targetH = ((rawH * scale).toInt() / 2 * 2).coerceAtLeast(320)

        if (virtualDisplay == null || imageReader == null || targetW != currentWidth || targetH != currentHeight) {
            releaseDisplay()
            val reader = ImageReader.newInstance(targetW, targetH, PixelFormat.RGBA_8888, 2)
            val vd = mp.createVirtualDisplay(
                "PubgRpcOcr",
                targetW,
                targetH,
                dm.densityDpi,
                DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
                reader.surface,
                null,
                null
            )
            imageReader = reader
            virtualDisplay = vd
            currentWidth = targetW
            currentHeight = targetH
            Thread.sleep(220)
        }

        val image = imageReader?.acquireLatestImage() ?: return null
        return try {
            val plane = image.planes[0]
            val pixelStride = plane.pixelStride
            val rowStride = plane.rowStride
            val rowPadding = rowStride - pixelStride * targetW
            val paddedW = targetW + rowPadding / pixelStride
            val bmp = Bitmap.createBitmap(paddedW, targetH, Bitmap.Config.ARGB_8888)
            bmp.copyPixelsFromBuffer(plane.buffer)
            if (paddedW != targetW) {
                val cropped = Bitmap.createBitmap(bmp, 0, 0, targetW, targetH)
                bmp.recycle()
                cropped
            } else {
                bmp
            }
        } catch (_: Exception) {
            null
        } finally {
            image.close()
        }
    }

    private fun cropRoi(src: Bitmap, x1: Float, y1: Float, x2: Float, y2: Float): Bitmap? {
        val left = (src.width * x1).toInt().coerceIn(0, src.width - 2)
        val top = (src.height * y1).toInt().coerceIn(0, src.height - 2)
        val right = (src.width * x2).toInt().coerceIn(left + 1, src.width)
        val bottom = (src.height * y2).toInt().coerceIn(top + 1, src.height)
        return try {
            Bitmap.createBitmap(src, left, top, right - left, bottom - top)
        } catch (_: Exception) {
            null
        }
    }

    private fun readRoiText(src: Bitmap, x1: Float, y1: Float, x2: Float, y2: Float): String {
        val sub = cropRoi(src, x1, y1, x2, y2) ?: return ""
        val latch = CountDownLatch(1)
        var out = ""
        try {
            val input = InputImage.fromBitmap(sub, 0)
            recognizer.process(input)
                .addOnSuccessListener { visionText ->
                    out = visionText.text ?: ""
                    latch.countDown()
                }
                .addOnFailureListener {
                    latch.countDown()
                }
            latch.await(1500, TimeUnit.MILLISECONDS)
        } catch (_: Exception) {
        } finally {
            sub.recycle()
        }
        return out
    }

    fun analyze(gameName: String, lang: String, deviceTag: String, ocrEnabled: Boolean): PubgDetectionResult {
        val prevScene = scene
        if (ocrEnabled && mediaProjection != null) {
            val bmp = captureLandscapeBitmap()
            if (bmp != null) {
                try {
                    updateFromFrame(bmp)
                } finally {
                    bmp.recycle()
                }
            }
        }

        val resetTimer = prevScene != "IN_MATCH" && scene == "IN_MATCH"
        val stateLine = formatState(lang, deviceTag)
        val dispMap = if (mapName.isNotBlank()) I18n.pubgMap(mapName, lang) else ""
        val dispMode = if (playMode.isNotBlank()) I18n.pubgPlayMode(playMode, lang) else ""
        val largeText = dispMap.ifBlank { dispMode.ifBlank { gameName } }

        val hasSquadParty = scene in setOf("LOBBY", "MATCHMAKING", "IN_MATCH") &&
            teamCount != null && maxTeamSize > 1
        val partySize = if (hasSquadParty) Pair(teamCount!!, maxTeamSize) else null
        val partyId = if (hasSquadParty) "pubg-${teamMode.ifBlank { "squad" }}" else ""

        return PubgDetectionResult(
            stateLine = stateLine,
            largeText = largeText,
            partyId = partyId,
            partySize = partySize,
            resetTimer = resetTimer
        )
    }

    private fun updateFromFrame(bmp: Bitmap) {
        val startBtnRaw = readRoiText(bmp, 0.02f, 0.78f, 0.28f, 0.96f)
        val startAscii = I18n.stripAccents(startBtnRaw)

        // 1. Lobby / Matchmaking check
        if (Regex("\\b0\\d\\s*:\\s*\\d{2}\\b").containsMatchIn(startAscii) ||
            startAscii.contains("matching") || startAscii.contains("dang ghep") ||
            startAscii.contains("gan xong") || startAscii.contains("huy")
        ) {
            scene = "MATCHMAKING"
            parseLobbyCard(readRoiText(bmp, 0.02f, 0.63f, 0.30f, 0.81f))
            return
        }

        if (startAscii.contains("bat dau") || startAscii.contains("start") || startAscii.contains("san sang") || startAscii.contains("ready")) {
            scene = "LOBBY"
            resultPlacement = ""
            parseLobbyCard(readRoiText(bmp, 0.02f, 0.63f, 0.30f, 0.81f))
            return
        }

        // 2. Mode selection screen
        val modeSidebar = I18n.stripAccents(readRoiText(bmp, 0.01f, 0.12f, 0.22f, 0.72f))
        if ((modeSidebar.contains("xep hang") || modeSidebar.contains("ranked")) &&
            (modeSidebar.contains("khong xep hang") || modeSidebar.contains("unranked") || modeSidebar.contains("wow") || modeSidebar.contains("dau truong"))
        ) {
            scene = "MODE_SELECT"
            return
        }

        // 3. In-match alive counter
        val topHud = I18n.stripAccents(readRoiText(bmp, 0.70f, 0.0f, 0.99f, 0.10f))
        if (topHud.contains("con lai") || topHud.contains("nguoi choi") || topHud.contains("alive") || topHud.contains("joined")) {
            scene = "IN_MATCH"
            val matesRaw = readRoiText(bmp, 0.01f, 0.12f, 0.22f, 0.40f)
            val mateLines = matesRaw.lines().map { it.trim() }.filter { it.length >= 3 && it.any { ch -> ch.isLetter() } }
            if (mateLines.size in 1..4 && maxTeamSize > 1) {
                teamCount = mateLines.size.coerceAtMost(maxTeamSize)
            }
            return
        }

        // 4. Match results
        val resultBottom = I18n.stripAccents(readRoiText(bmp, 0.55f, 0.82f, 0.98f, 0.98f))
        if (resultBottom.contains("tiep tuc") || resultBottom.contains("continue") || resultBottom.contains("quay lai") || resultBottom.contains("return")) {
            scene = "MATCH_RESULTS"
            val rankCrop = readRoiText(bmp, 0.02f, 0.05f, 0.45f, 0.28f)
            Regex("#\\s*(\\d{1,3})\\b").find(rankCrop)?.groupValues?.getOrNull(1)?.let {
                resultPlacement = "#$it"
            }
            return
        }

        // 5. Loading / Launching transitions
        val loadingText = I18n.stripAccents(readRoiText(bmp, 0.15f, 0.72f, 0.85f, 0.98f))
        if (Regex("\\b\\d{1,3}\\s*%").containsMatchIn(loadingText) || loadingText.contains("dang tai") || loadingText.contains("loading")) {
            scene = when (scene) {
                "MATCH_RESULTS", "IN_MATCH" -> "RETURNING_LOBBY"
                "LOBBY", "MATCHMAKING", "MODE_SELECT" -> "LOADING_MATCH"
                "UNKNOWN", "LAUNCHING" -> "LAUNCHING"
                else -> scene
            }
            return
        }

        if (scene == "UNKNOWN") {
            scene = "LAUNCHING"
        }
    }

    private fun parseLobbyCard(raw: String) {
        if (raw.isBlank()) return
        val ascii = I18n.stripAccents(raw)

        if (ascii.contains("fpp")) perspective = "FPP"
        else if (ascii.contains("tpp")) perspective = "TPP"

        when {
            ascii.contains("khong xep hang") || ascii.contains("unranked") -> rankedLabel = "Unranked"
            ascii.contains("xep hang") || ascii.contains("ranked") -> rankedLabel = "Ranked"
        }

        val knownMaps = listOf("Erangel", "Livik", "Rondo", "Miramar", "Sanhok", "Vikendi", "Karakin", "Nusa")
        for (m in knownMaps) {
            if (ascii.contains(m.lowercase())) {
                mapName = m
                break
            }
        }

        when {
            ascii.contains("co dien") || ascii.contains("classic") -> playMode = "Classic"
            ascii.contains("dau truong") || ascii.contains("arena") -> playMode = "Arena"
            ascii.contains("metro") -> playMode = "Metro Royale"
            ascii.contains("wow") || ascii.contains("wonder") -> playMode = "World of Wonder"
        }

        isThemedEvent = ascii.contains("chu de") || ascii.contains("themed") || ascii.contains("su kien")

        val teamDigit = Regex("\\b(?:tpp|fpp)\\s*[|:/-]?\\s*([124])\\b").find(ascii)?.groupValues?.getOrNull(1)?.toIntOrNull()
        when {
            teamDigit == 1 || ascii.contains("solo") -> {
                teamMode = "Solo"
                maxTeamSize = 1
                teamCount = null
            }
            teamDigit == 2 || ascii.contains("duo") -> {
                teamMode = "Duo"
                maxTeamSize = 2
            }
            teamDigit == 4 || ascii.contains("squad") -> {
                teamMode = "Squad"
                maxTeamSize = 4
            }
        }
    }

    private fun formatState(lang: String, deviceTag: String): String {
        val sceneLabelBase = I18n.pubgScene(scene, lang)
        if (sceneLabelBase.isBlank()) {
            return I18n.playingState(lang, deviceTag)
        }
        if (scene in setOf("LAUNCHING", "MODE_SELECT", "RETURNING_LOBBY")) {
            return sceneLabelBase
        }
        val sceneLabel = if (scene == "MATCH_RESULTS" && resultPlacement.isNotBlank()) {
            "$sceneLabelBase ($resultPlacement)"
        } else {
            sceneLabelBase
        }

        val modeParts = mutableListOf<String>()
        if (playMode.isNotBlank()) modeParts.add(I18n.pubgPlayMode(playMode, lang))
        if (mapName.isNotBlank()) {
            val m = I18n.pubgMap(mapName, lang)
            val evSuffix = if (isThemedEvent) {
                if (I18n.normalizeLang(lang) == "vi") " (Sự kiện)" else " (Event)"
            } else ""
            modeParts.add("$m$evSuffix")
        }
        if (rankedLabel.isNotBlank()) modeParts.add(I18n.pubgRanked(rankedLabel, lang))

        val tail = mutableListOf<String>()
        when {
            teamMode == "Solo" -> tail.add("Solo")
            teamCount != null -> tail.add("${teamMode.ifBlank { "Squad" }} $teamCount/$maxTeamSize")
            teamMode.isNotBlank() -> tail.add(teamMode)
        }
        if (perspective.isNotBlank()) tail.add(perspective)

        val segments = mutableListOf(sceneLabel)
        if (modeParts.isNotEmpty()) segments.add(modeParts.joinToString(" - "))
        segments.addAll(tail)
        return segments.joinToString(" • ")
    }
}
