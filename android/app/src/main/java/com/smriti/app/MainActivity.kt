package com.smriti.app

import android.Manifest
import android.app.Activity
import android.app.NotificationManager
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.webkit.CookieManager
import android.webkit.PermissionRequest
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import java.util.concurrent.Executors

class MainActivity : Activity() {
    private lateinit var web: WebView
    private val syncExecutor = Executors.newSingleThreadExecutor()

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG)
        web = WebView(this)
        setContentView(web)
        web.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            mediaPlaybackRequiresUserGesture = false
            allowFileAccess = false
            allowContentAccess = false
            javaScriptCanOpenWindowsAutomatically = false
            setSupportMultipleWindows(false)
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            safeBrowsingEnabled = true
        }
        CookieManager.getInstance().apply {
            setAcceptCookie(true)
            setAcceptThirdPartyCookies(web, false)
        }
        web.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(v: WebView, r: WebResourceRequest): Boolean {
                return !WebSecurity.isSameOrigin(r.url?.toString(), BASE_URL)
            }

            override fun onPageFinished(v: WebView, url: String) {
                if (!WebSecurity.isSameOrigin(url, BASE_URL)) return
                CookieManager.getInstance().flush()
                sync()
            }
        }
        web.webChromeClient = object : WebChromeClient() {
            override fun onPermissionRequest(r: PermissionRequest) {
                val origin = r.origin?.toString()
                val wantsAudio = r.resources.contains(PermissionRequest.RESOURCE_AUDIO_CAPTURE)
                val audioAllowed = checkSelfPermission(Manifest.permission.RECORD_AUDIO) ==
                    PackageManager.PERMISSION_GRANTED
                if (wantsAudio && audioAllowed && WebSecurity.isSameOrigin(origin, BASE_URL)) {
                    r.grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE))
                } else {
                    r.deny()
                }
            }
        }
        val missing = mutableListOf<String>()
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            missing.add(Manifest.permission.RECORD_AUDIO)
        }
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) !=
            PackageManager.PERMISSION_GRANTED
        ) {
            missing.add(Manifest.permission.POST_NOTIFICATIONS)
        }
        if (missing.isNotEmpty()) requestPermissions(missing.toTypedArray(), 1)
        handleLaunchIntent(intent)
        web.loadUrl("$BASE_URL/elder?auto=1")
        Alarms.scheduleSync(this)
    }

    override fun onNewIntent(i: Intent) {
        super.onNewIntent(i)
        setIntent(i)
        handleLaunchIntent(i)
        web.loadUrl("$BASE_URL/elder?auto=1")
    }

    override fun onResume() {
        super.onResume()
        sync()
    }

    override fun onPause() {
        CookieManager.getInstance().flush()
        super.onPause()
    }

    override fun onStop() {
        CookieManager.getInstance().flush()
        super.onStop()
    }

    override fun onDestroy() {
        CookieManager.getInstance().flush()
        syncExecutor.shutdownNow()
        super.onDestroy()
    }

    /** Opened from the alarm: stop the alarm sound before the page speaks. */
    private fun handleLaunchIntent(i: Intent?) {
        if (i == null) return
        val fromAlarm = i.action == ACTION_OPEN_ALARM &&
            Alarms.isValidAlarmToken(this, i.getStringExtra(EXTRA_ALARM_TOKEN))
        // Show over the lock screen only when answering a genuine reminder.
        if (Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(fromAlarm)
            setTurnScreenOn(fromAlarm)
        }
        if (fromAlarm) {
            stopService(Intent(this, AlarmService::class.java))
            getSystemService(NotificationManager::class.java)?.cancel(AlarmService.NOTIFICATION_ID)
        }
    }

    private fun sync() {
        CookieManager.getInstance().flush()
        val app = applicationContext
        if (syncExecutor.isShutdown) return
        try {
            syncExecutor.execute { Sync.run(app) }
        } catch (_: Exception) {
            // Never crash the UI if the executor is shutting down.
        }
    }
}
