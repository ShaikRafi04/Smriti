package com.smriti.app

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.webkit.*

class MainActivity : Activity() {
    private lateinit var web: WebView

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        if (Build.VERSION.SDK_INT >= 27) { setShowWhenLocked(true); setTurnScreenOn(true) }
        web = WebView(this)
        setContentView(web)
        web.settings.javaScriptEnabled = true
        web.settings.domStorageEnabled = true
        web.settings.mediaPlaybackRequiresUserGesture = false
        val host = Uri.parse(BASE_URL).host
        web.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(v: WebView, r: WebResourceRequest) =
                r.url.host != host
            override fun onPageFinished(v: WebView, url: String) {
                CookieManager.getInstance().flush()
                sync()
            }
        }
        web.webChromeClient = object : WebChromeClient() {
            override fun onPermissionRequest(r: PermissionRequest) {
                if (r.origin.host == host)
                    r.grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE))
                else r.deny()
            }
        }
        val perms = mutableListOf(Manifest.permission.RECORD_AUDIO)
        if (Build.VERSION.SDK_INT >= 33) perms.add(Manifest.permission.POST_NOTIFICATIONS)
        requestPermissions(perms.toTypedArray(), 1)
        handle(intent)
        web.loadUrl("$BASE_URL/elder?auto=1")
        Alarms.scheduleSync(this)
        Alarms.set(this, System.currentTimeMillis() + 60_000, Alarms.pending(this, 999, 0, 2))
    }

    override fun onNewIntent(i: Intent) {
        super.onNewIntent(i)
        handle(i)
        web.loadUrl("$BASE_URL/elder?auto=1")
    }

    override fun onResume() {
        super.onResume()
        sync()
    }

    /** Opened from the alarm: stop the alarm sound before the page speaks. */
    private fun handle(i: Intent) {
        if (i.getBooleanExtra("alarm", false)) stopService(Intent(this, AlarmService::class.java))
    }

    private fun sync() {
        val app = applicationContext
        Thread { Sync.run(app) }.start()
    }
}
