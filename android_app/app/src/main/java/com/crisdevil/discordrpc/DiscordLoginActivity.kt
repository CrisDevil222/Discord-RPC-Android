package com.crisdevil.discordrpc

import android.annotation.SuppressLint
import android.app.Activity
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.util.TypedValue
import android.view.Gravity
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import java.util.concurrent.atomic.AtomicBoolean

class DiscordLoginActivity : AppCompatActivity() {
    private var webView: WebView? = null
    private val captured = AtomicBoolean(false)

    private fun dp(v: Int): Int =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), resources.displayMetrics).toInt()

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = Color.parseColor("#111214")
        window.navigationBarColor = Color.parseColor("#111214")

        val prefs = AppPrefs(this)
        val lang = prefs.language

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#1E1F22"))
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        }

        val topBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.parseColor("#111214"))
            setPadding(dp(14), dp(10), dp(14), dp(10))
        }

        val titleTv = TextView(this).apply {
            text = if (lang == "vi") "Đăng nhập Discord" else "Sign in to Discord"
            textSize = 16f
            setTypeface(typeface, Typeface.BOLD)
            setTextColor(Color.parseColor("#F2F3F5"))
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }

        val closeBtn = Button(this).apply {
            text = I18n.tr(lang, "btn_cancel")
            isAllCaps = false
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#313338"))
            setOnClickListener {
                setResult(Activity.RESULT_CANCELED)
                finish()
            }
        }

        topBar.addView(titleTv)
        topBar.addView(closeBtn)

        val progressBar = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply {
            max = 100
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                dp(3)
            )
        }

        val wv = WebView(this).apply {
            setBackgroundColor(Color.parseColor("#1E1F22"))
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                0,
                1f
            )
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.databaseEnabled = true
            settings.mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            CookieManager.getInstance().setAcceptCookie(true)
            CookieManager.getInstance().setAcceptThirdPartyCookies(this, true)

            webChromeClient = object : WebChromeClient() {
                override fun onProgressChanged(view: WebView?, newProgress: Int) {
                    progressBar.progress = newProgress
                    progressBar.alpha = if (newProgress >= 100) 0f else 1f
                }
            }

            webViewClient = object : WebViewClient() {
                override fun shouldInterceptRequest(
                    view: WebView?,
                    request: WebResourceRequest?
                ): WebResourceResponse? {
                    val url = request?.url?.toString() ?: ""
                    val method = request?.method ?: ""
                    if (url.contains("discord.com/api/") && !method.equals("OPTIONS", ignoreCase = true)) {
                        val authHeader = request?.requestHeaders?.entries
                            ?.firstOrNull { it.key.equals("authorization", ignoreCase = true) }
                            ?.value
                            ?.trim()

                        if (!authHeader.isNullOrBlank() &&
                            !authHeader.equals("null", ignoreCase = true) &&
                            !authHeader.equals("undefined", ignoreCase = true) &&
                            authHeader.length >= 40 &&
                            captured.compareAndSet(false, true)
                        ) {
                            prefs.discordToken = authHeader
                            runOnUiThread {
                                setResult(Activity.RESULT_OK)
                                finish()
                            }
                        }
                    }
                    return super.shouldInterceptRequest(view, request)
                }
            }
        }

        webView = wv
        root.addView(topBar)
        root.addView(progressBar)
        root.addView(wv)
        setContentView(root)

        wv.loadUrl("https://discord.com/login")
    }

    override fun onDestroy() {
        webView?.apply {
            stopLoading()
            destroy()
        }
        webView = null
        super.onDestroy()
    }
}
