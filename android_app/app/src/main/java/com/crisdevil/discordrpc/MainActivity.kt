package com.crisdevil.discordrpc

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.text.InputType
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.WebStorage
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

class MainActivity : AppCompatActivity() {
    private val uiScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private lateinit var prefs: AppPrefs
    private lateinit var catalog: GameCatalog

    private var timerJob: Job? = null

    private lateinit var rootContainer: LinearLayout
    private lateinit var subtitleTv: TextView
    private lateinit var statusBadgeTv: TextView
    private lateinit var langToggleBtn: Button

    private lateinit var previewHeaderTv: TextView
    private lateinit var previewTitleTv: TextView
    private lateinit var previewStateTv: TextView
    private lateinit var previewElapsedTv: TextView
    private lateinit var toggleRpcBtn: Button

    private lateinit var permTitleTv: TextView
    private lateinit var usageStatusTv: TextView
    private lateinit var grantUsageBtn: Button
    private lateinit var batteryStatusTv: TextView
    private lateinit var batteryBtn: Button

    private lateinit var accountTitleTv: TextView
    private lateinit var accountStatusTv: TextView
    private lateinit var webLoginBtn: Button
    private lateinit var setAuthBtn: Button
    private lateinit var clearAuthBtn: Button

    private lateinit var settingsTitleTv: TextView
    private lateinit var lblClientIdTv: TextView
    private lateinit var clientIdInput: EditText
    private lateinit var lblGraceTv: TextView
    private lateinit var graceInput: EditText
    private lateinit var swAutoDetect: Switch
    private lateinit var swPubgOcr: Switch
    private lateinit var swShowDevice: Switch
    private lateinit var swShowBattery: Switch
    private lateinit var swResetTimer: Switch
    private lateinit var saveSettingsBtn: Button

    private lateinit var gamesTitleTv: TextView
    private lateinit var rescanGamesBtn: Button
    private lateinit var gamesListTv: TextView

    private lateinit var logsTitleTv: TextView
    private lateinit var logsBoxTv: TextView

    private val projectionLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { res ->
        if (res.resultCode == Activity.RESULT_OK && res.data != null) {
            prefs.pubgVisionEnabled = true
            swPubgOcr.isChecked = true
            startRpcService(res.resultCode, res.data)
        } else {
            prefs.pubgVisionEnabled = false
            swPubgOcr.isChecked = false
        }
    }

    private val notifPermLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { _ -> }

    private val discordLoginLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { res ->
        if (res.resultCode == Activity.RESULT_OK && prefs.discordToken.isNotBlank()) {
            refreshPermissionsUi()
            Toast.makeText(this, I18n.tr(prefs.language, "account_token_saved"), Toast.LENGTH_SHORT).show()
            if (RpcForegroundService.state.value.running) {
                stopRpcService()
                startRpcService(0, null)
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = Color.parseColor("#111214")
        window.navigationBarColor = Color.parseColor("#111214")

        prefs = AppPrefs(this)
        catalog = GameCatalog(this)

        buildUi()
        applyTranslations()
        refreshPermissionsUi()
        scanGamesAsync()
        requestNotificationPermissionIfNeeded()

        uiScope.launch {
            RpcForegroundService.state.collect { st ->
                renderRuntimeState(st)
            }
        }

        timerJob = uiScope.launch {
            while (isActive) {
                updateElapsedText(RpcForegroundService.state.value.sessionStartMs)
                delay(1_000L)
            }
        }
    }

    override fun onResume() {
        super.onResume()
        refreshPermissionsUi()
    }

    override fun onDestroy() {
        timerJob?.cancel()
        uiScope.cancel()
        super.onDestroy()
    }

    private fun requestNotificationPermissionIfNeeded() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED
            ) {
                notifPermLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
            }
        }
    }

    private fun dp(v: Int): Int =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), resources.displayMetrics).toInt()

    private fun roundedBg(fillHex: String, radiusDp: Int = 14, strokeHex: String? = null): GradientDrawable {
        return GradientDrawable().apply {
            shape = GradientDrawable.RECTANGLE
            cornerRadius = dp(radiusDp).toFloat()
            setColor(Color.parseColor(fillHex))
            if (strokeHex != null) {
                setStroke(dp(1), Color.parseColor(strokeHex))
            }
        }
    }

    private fun makeCard(): LinearLayout {
        return LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = roundedBg("#2B2D31", 14, "#3F4147")
            setPadding(dp(16), dp(14), dp(16), dp(14))
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply {
                bottomMargin = dp(12)
            }
        }
    }

    private fun makeButton(text: String, colorHex: String, onClick: () -> Unit): Button {
        return Button(this).apply {
            this.text = text
            isAllCaps = false
            setTextColor(Color.WHITE)
            setTypeface(typeface, Typeface.BOLD)
            background = roundedBg(colorHex, 10)
            setPadding(dp(14), dp(8), dp(14), dp(8))
            setOnClickListener { onClick() }
        }
    }

    private fun makeStyledInput(initial: String, numeric: Boolean = false): EditText {
        return EditText(this).apply {
            setText(initial)
            setTextColor(Color.parseColor("#F2F3F5"))
            setHintTextColor(Color.parseColor("#949BA4"))
            textSize = 14f
            background = roundedBg("#1E1F22", 8, "#3F4147")
            setPadding(dp(12), dp(10), dp(12), dp(10))
            inputType = if (numeric) InputType.TYPE_CLASS_NUMBER else InputType.TYPE_CLASS_TEXT
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply {
                topMargin = dp(4)
                bottomMargin = dp(10)
            }
        }
    }

    private fun makeSwitch(checked: Boolean): Switch {
        return Switch(this).apply {
            isChecked = checked
            setTextColor(Color.parseColor("#F2F3F5"))
            textSize = 13.5f
            setPadding(0, dp(8), 0, dp(8))
        }
    }

    private fun buildUi() {
        val scroll = ScrollView(this).apply {
            setBackgroundColor(Color.parseColor("#1E1F22"))
            isFillViewport = true
        }
        rootContainer = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(16), dp(16), dp(28))
        }
        scroll.addView(rootContainer)

        // Header Row
        val headerRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(14) }
        }
        val titleCol = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        val appTitle = TextView(this).apply {
            text = "Discord RPC"
            textSize = 22f
            setTypeface(typeface, Typeface.BOLD)
            setTextColor(Color.parseColor("#F2F3F5"))
        }
        subtitleTv = TextView(this).apply {
            textSize = 12f
            setTextColor(Color.parseColor("#949BA4"))
        }
        titleCol.addView(appTitle)
        titleCol.addView(subtitleTv)

        langToggleBtn = makeButton("VI / EN", "#313338") {
            prefs.language = if (prefs.language == "vi") "en" else "vi"
            applyTranslations()
            refreshPermissionsUi()
            renderRuntimeState(RpcForegroundService.state.value)
        }.apply {
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                dp(38)
            ).apply { rightMargin = dp(8) }
        }

        statusBadgeTv = TextView(this).apply {
            textSize = 11f
            setTypeface(typeface, Typeface.BOLD)
            setTextColor(Color.WHITE)
            setPadding(dp(10), dp(6), dp(10), dp(6))
            background = roundedBg("#4E5058", 8)
        }

        headerRow.addView(titleCol)
        headerRow.addView(langToggleBtn)
        headerRow.addView(statusBadgeTv)
        rootContainer.addView(headerRow)

        // Live Preview Card + Start/Stop CTA
        val previewCard = makeCard().apply {
            background = roundedBg("#111214", 14, "#5865F2")
        }
        previewHeaderTv = TextView(this).apply {
            textSize = 11f
            setTypeface(typeface, Typeface.BOLD)
            setTextColor(Color.parseColor("#949BA4"))
        }
        previewTitleTv = TextView(this).apply {
            textSize = 17f
            setTypeface(typeface, Typeface.BOLD)
            setTextColor(Color.parseColor("#F2F3F5"))
            setPadding(0, dp(6), 0, dp(2))
        }
        previewStateTv = TextView(this).apply {
            textSize = 13.5f
            setTextColor(Color.parseColor("#B5BAC1"))
        }
        previewElapsedTv = TextView(this).apply {
            textSize = 12.5f
            setTypeface(typeface, Typeface.BOLD)
            setTextColor(Color.parseColor("#23A55A"))
            setPadding(0, dp(6), 0, dp(10))
        }
        toggleRpcBtn = makeButton("", "#23A55A") {
            onToggleRpcClicked()
        }.apply {
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                dp(46)
            )
        }
        previewCard.addView(previewHeaderTv)
        previewCard.addView(previewTitleTv)
        previewCard.addView(previewStateTv)
        previewCard.addView(previewElapsedTv)
        previewCard.addView(toggleRpcBtn)
        rootContainer.addView(previewCard)

        // Section 1: Permissions & Battery
        val permCard = makeCard()
        permTitleTv = makeSectionHeader()
        usageStatusTv = TextView(this).apply {
            textSize = 13.5f
            setPadding(0, dp(6), 0, dp(6))
        }
        grantUsageBtn = makeButton("", "#5865F2") {
            startActivity(Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS))
        }.apply {
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                dp(42)
            ).apply { bottomMargin = dp(8) }
        }

        batteryStatusTv = TextView(this).apply {
            textSize = 13f
            setPadding(0, dp(2), 0, dp(6))
        }
        batteryBtn = makeButton("", "#313338") {
            requestUnrestrictedBattery()
        }.apply {
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                dp(40)
            )
        }
        permCard.addView(permTitleTv)
        permCard.addView(usageStatusTv)
        permCard.addView(grantUsageBtn)
        permCard.addView(batteryStatusTv)
        permCard.addView(batteryBtn)
        rootContainer.addView(permCard)

        // Section 2: Discord Account
        val accCard = makeCard()
        accountTitleTv = makeSectionHeader()
        accountStatusTv = TextView(this).apply {
            textSize = 13.5f
            setPadding(0, dp(6), 0, dp(8))
        }
        webLoginBtn = makeButton("", "#5865F2") {
            discordLoginLauncher.launch(Intent(this, DiscordLoginActivity::class.java))
        }.apply {
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                dp(44)
            ).apply { bottomMargin = dp(8) }
        }
        val accBtnRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            )
        }
        setAuthBtn = makeButton("", "#313338") {
            showAuthDialog()
        }.apply {
            layoutParams = LinearLayout.LayoutParams(0, dp(40), 1f).apply { rightMargin = dp(8) }
        }
        clearAuthBtn = makeButton("", "#DA373C") {
            prefs.discordToken = ""
            prefs.discordUsername = ""
            try {
                CookieManager.getInstance().removeAllCookies(null)
                WebStorage.getInstance().deleteAllData()
            } catch (_: Exception) {
            }
            stopRpcService()
            refreshPermissionsUi()
        }.apply {
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dp(40))
        }
        accBtnRow.addView(setAuthBtn)
        accBtnRow.addView(clearAuthBtn)
        accCard.addView(accountTitleTv)
        accCard.addView(accountStatusTv)
        accCard.addView(webLoginBtn)
        accCard.addView(accBtnRow)
        rootContainer.addView(accCard)

        // Section 3: Settings & PUBG OCR
        val setCard = makeCard()
        settingsTitleTv = makeSectionHeader()
        lblClientIdTv = makeFieldLabel()
        clientIdInput = makeStyledInput(prefs.clientId)
        lblGraceTv = makeFieldLabel()
        graceInput = makeStyledInput(prefs.gracePeriodSec.toString(), numeric = true)

        swAutoDetect = makeSwitch(prefs.autoDetectGames)
        swPubgOcr = makeSwitch(prefs.pubgVisionEnabled).apply {
            setOnClickListener {
                val want = swPubgOcr.isChecked
                if (want) {
                    val mpm = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
                    projectionLauncher.launch(mpm.createScreenCaptureIntent())
                } else {
                    prefs.pubgVisionEnabled = false
                    if (RpcForegroundService.state.value.running) {
                        startRpcService(0, null)
                    }
                }
            }
        }
        swShowDevice = makeSwitch(prefs.showDeviceModel)
        swShowBattery = makeSwitch(prefs.showBattery)
        swResetTimer = makeSwitch(prefs.resetTimerOnMatch)

        saveSettingsBtn = makeButton("", "#5865F2") {
            prefs.clientId = clientIdInput.text.toString()
            prefs.gracePeriodSec = graceInput.text.toString().toIntOrNull() ?: 45
            prefs.autoDetectGames = swAutoDetect.isChecked
            prefs.showDeviceModel = swShowDevice.isChecked
            prefs.showBattery = swShowBattery.isChecked
            prefs.resetTimerOnMatch = swResetTimer.isChecked
            Toast.makeText(this, I18n.tr(prefs.language, "saved_toast"), Toast.LENGTH_SHORT).show()
        }.apply {
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                dp(42)
            ).apply { topMargin = dp(8) }
        }

        setCard.addView(settingsTitleTv)
        setCard.addView(lblClientIdTv)
        setCard.addView(clientIdInput)
        setCard.addView(lblGraceTv)
        setCard.addView(graceInput)
        setCard.addView(swAutoDetect)
        setCard.addView(swPubgOcr)
        setCard.addView(swShowDevice)
        setCard.addView(swShowBattery)
        setCard.addView(swResetTimer)
        setCard.addView(saveSettingsBtn)
        rootContainer.addView(setCard)

        // Section 4: Detected Games
        val gamesCard = makeCard()
        val gamesHeaderRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        gamesTitleTv = makeSectionHeader().apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        rescanGamesBtn = makeButton("", "#313338") {
            scanGamesAsync()
        }.apply {
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dp(36))
        }
        gamesHeaderRow.addView(gamesTitleTv)
        gamesHeaderRow.addView(rescanGamesBtn)

        gamesListTv = TextView(this).apply {
            textSize = 13f
            setTextColor(Color.parseColor("#B5BAC1"))
            setPadding(0, dp(8), 0, 0)
        }
        gamesCard.addView(gamesHeaderRow)
        gamesCard.addView(gamesListTv)
        rootContainer.addView(gamesCard)

        // Section 5: Logs
        val logsCard = makeCard()
        logsTitleTv = makeSectionHeader()
        logsBoxTv = TextView(this).apply {
            textSize = 12f
            typeface = Typeface.MONOSPACE
            setTextColor(Color.parseColor("#B5BAC1"))
            background = roundedBg("#111214", 8)
            setPadding(dp(10), dp(10), dp(10), dp(10))
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(8) }
        }
        logsCard.addView(logsTitleTv)
        logsCard.addView(logsBoxTv)
        rootContainer.addView(logsCard)

        setContentView(scroll)
    }

    private fun makeSectionHeader(): TextView {
        return TextView(this).apply {
            textSize = 15.5f
            setTypeface(typeface, Typeface.BOLD)
            setTextColor(Color.parseColor("#F2F3F5"))
        }
    }

    private fun makeFieldLabel(): TextView {
        return TextView(this).apply {
            textSize = 12.5f
            setTextColor(Color.parseColor("#B5BAC1"))
            setPadding(0, dp(6), 0, 0)
        }
    }

    private fun applyTranslations() {
        val l = prefs.language
        langToggleBtn.text = if (l == "vi") "Tiếng Việt" else "English"
        subtitleTv.text = I18n.tr(l, "app_subtitle")
        previewHeaderTv.text = I18n.tr(l, "preview_header")
        permTitleTv.text = I18n.tr(l, "sec_permissions")
        grantUsageBtn.text = I18n.tr(l, "btn_grant_usage")
        batteryBtn.text = I18n.tr(l, "btn_unrestrict_battery")
        accountTitleTv.text = I18n.tr(l, "sec_account")
        webLoginBtn.text = I18n.tr(l, "btn_webview_login")
        setAuthBtn.text = I18n.tr(l, "btn_paste_token")
        clearAuthBtn.text = I18n.tr(l, "btn_logout")
        settingsTitleTv.text = I18n.tr(l, "sec_settings")
        lblClientIdTv.text = I18n.tr(l, "lbl_client_id")
        lblGraceTv.text = I18n.tr(l, "lbl_grace")
        swAutoDetect.text = I18n.tr(l, "sw_auto_detect")
        swPubgOcr.text = I18n.tr(l, "sw_pubg_ocr")
        swShowDevice.text = I18n.tr(l, "sw_show_device")
        swShowBattery.text = I18n.tr(l, "sw_show_battery")
        swResetTimer.text = I18n.tr(l, "sw_reset_timer")
        saveSettingsBtn.text = I18n.tr(l, "btn_save_settings")
        gamesTitleTv.text = I18n.tr(l, "sec_games")
        rescanGamesBtn.text = I18n.tr(l, "btn_rescan_games")
        logsTitleTv.text = I18n.tr(l, "sec_logs")
    }

    private fun refreshPermissionsUi() {
        val l = prefs.language
        val hasUsage = ForegroundAppDetector.hasUsageAccess(this)
        usageStatusTv.text = I18n.tr(l, if (hasUsage) "usage_ok" else "usage_missing")
        usageStatusTv.setTextColor(Color.parseColor(if (hasUsage) "#23A55A" else "#F0B232"))
        grantUsageBtn.visibility = if (hasUsage) View.GONE else View.VISIBLE

        val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
        val ignoringBat = pm.isIgnoringBatteryOptimizations(packageName)
        batteryStatusTv.text = I18n.tr(l, if (ignoringBat) "battery_ok" else "battery_opt")
        batteryStatusTv.setTextColor(Color.parseColor(if (ignoringBat) "#23A55A" else "#B5BAC1"))
        batteryBtn.visibility = if (ignoringBat) View.GONE else View.VISIBLE

        val hasTok = prefs.discordToken.isNotBlank()
        val uname = prefs.discordUsername
        accountStatusTv.text = when {
            hasTok && uname.isNotBlank() -> I18n.tr(l, "account_connected").replace("{user}", uname)
            hasTok -> I18n.tr(l, "account_token_saved")
            else -> I18n.tr(l, "account_missing")
        }
        accountStatusTv.setTextColor(Color.parseColor(if (hasTok) "#23A55A" else "#F0B232"))
    }

    private fun requestUnrestrictedBattery() {
        try {
            val intent = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS).apply {
                data = Uri.parse("package:$packageName")
            }
            startActivity(intent)
        } catch (_: Exception) {
            startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
        }
    }

    private fun showAuthDialog() {
        val l = prefs.language
        val input = makeStyledInput(prefs.discordToken).apply {
            hint = I18n.tr(l, "dlg_token_hint")
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
        }
        val wrap = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(12), dp(20), dp(4))
            addView(input)
        }
        AlertDialog.Builder(this)
            .setTitle(I18n.tr(l, "dlg_token_title"))
            .setView(wrap)
            .setPositiveButton(I18n.tr(l, "btn_save")) { _, _ ->
                prefs.discordToken = input.text.toString()
                refreshPermissionsUi()
                if (RpcForegroundService.state.value.running) {
                    stopRpcService()
                    startRpcService(0, null)
                }
            }
            .setNegativeButton(I18n.tr(l, "btn_cancel"), null)
            .show()
    }

    private fun onToggleRpcClicked() {
        val l = prefs.language
        if (RpcForegroundService.state.value.running) {
            stopRpcService()
            return
        }
        if (!ForegroundAppDetector.hasUsageAccess(this)) {
            Toast.makeText(this, I18n.tr(l, "need_usage_msg"), Toast.LENGTH_LONG).show()
            return
        }
        if (prefs.discordToken.isBlank()) {
            Toast.makeText(this, I18n.tr(l, "need_token_msg"), Toast.LENGTH_LONG).show()
            discordLoginLauncher.launch(Intent(this, DiscordLoginActivity::class.java))
            return
        }
        if (prefs.pubgVisionEnabled && !RpcForegroundService.state.value.pubgOcrActive) {
            val mpm = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
            projectionLauncher.launch(mpm.createScreenCaptureIntent())
            return
        }
        startRpcService(0, null)
    }

    private fun startRpcService(projCode: Int, projData: Intent?) {
        val svc = Intent(this, RpcForegroundService::class.java).apply {
            if (projCode != 0 && projData != null) {
                putExtra(RpcForegroundService.EXTRA_PROJ_CODE, projCode)
                putExtra(RpcForegroundService.EXTRA_PROJ_DATA, projData)
            }
        }
        ContextCompat.startForegroundService(this, svc)
    }

    private fun stopRpcService() {
        val svc = Intent(this, RpcForegroundService::class.java).apply {
            action = RpcForegroundService.ACTION_STOP
        }
        startService(svc)
    }

    private fun renderRuntimeState(st: RpcUiState) {
        val l = prefs.language
        statusBadgeTv.text = I18n.tr(l, if (st.running) "badge_running" else "badge_stopped")
        statusBadgeTv.background = roundedBg(if (st.running) "#23A55A" else "#4E5058", 8)

        toggleRpcBtn.text = I18n.tr(l, if (st.running) "btn_stop" else "btn_start")
        toggleRpcBtn.background = roundedBg(if (st.running) "#DA373C" else "#23A55A", 10)

        if (st.activeGameName.isNotBlank()) {
            previewTitleTv.text = st.activeGameName
            previewStateTv.text = st.activeStateLine
        } else {
            previewTitleTv.text = I18n.tr(l, "waiting_game")
            previewStateTv.text = I18n.tr(l, "waiting_sub")
        }
        updateElapsedText(st.sessionStartMs)
        refreshPermissionsUi()

        logsBoxTv.text = if (st.logs.isEmpty()) "—" else st.logs.joinToString("\n")
    }

    private fun updateElapsedText(startMs: Long?) {
        if (startMs == null) {
            previewElapsedTv.text = "● 00:00"
            return
        }
        val sec = ((System.currentTimeMillis() - startMs) / 1000L).coerceAtLeast(0L)
        val h = sec / 3600L
        val m = (sec % 3600L) / 60L
        val s = sec % 60L
        val fmt = if (h > 0) String.format("%02d:%02d:%02d", h, m, s) else String.format("%02d:%02d", m, s)
        previewElapsedTv.text = "● $fmt"
    }

    private fun scanGamesAsync() {
        uiScope.launch {
            val games = withContext(Dispatchers.IO) {
                catalog.listInstalledGames()
            }
            gamesListTv.text = if (games.isEmpty()) {
                "—"
            } else {
                games.joinToString("\n") { g ->
                    val tag = if (g.detector == "pubg_mobile") "[PUBG OCR]" else "[Playing]"
                    "• ${g.name} $tag\n  ${g.packageName}"
                }
            }
        }
    }
}
