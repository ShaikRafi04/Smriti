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

    override fun onPause() {
        CookieManager.getInstance().flush()
        super.onPause()
    }

    override fun onStop() {
        CookieManager.getInstance().flush()
        super.onStop()
    }

    /** Opened from the alarm: stop the alarm sound before the page speaks. */
    private fun handle(i: Intent) {
        val fromAlarm = i.getBooleanExtra("alarm", false)
        // Show over the lock screen only when answering a reminder.
        if (Build.VERSION.SDK_INT >= 27) { setShowWhenLocked(fromAlarm); setTurnScreenOn(fromAlarm) }
        if (fromAlarm) stopService(Intent(this, AlarmService::class.java))
    }

    private fun sync() {
        CookieManager.getInstance().flush()
        val app = applicationContext
        Thread { Sync.run(app) }.start()
    }
}
