# Smriti Android app: complete build guide

**Goal:** at medicine time the phone speaks the reminder, even with the app closed. The elder taps and answers by voice.

> **Current status (2026-12-30):** the authoritative, compiled source is in `android/`. The historical snippets in sections 6–10 are kept as reference and may differ from the current files. Current implementation adds: configurable HTTPS `SMRITI_BASE_URL` (build env/gradle property, default `https://smriti-luel.onrender.com`), release signing via `SMRITI_KEYSTORE*` env vars/gradle properties, same-origin WebView navigation and microphone permission checks, authenticated alarm-open intents (`alarm_token`), JobScheduler-based background sync (`SyncJobService`), session cleanup (cached alarms and audio removed) on 401/account change, WAV validation before saving/playing, atomic audio writes, alarm retry cancellation when answered, and unit tests for pure schedule/URL/WAV helpers (`ScheduleTest`, `WebSecurityTest`, `WavTest`). `AlarmReceiver` and services are not exported; `USE_FULL_SCREEN_INTENT` is intentionally not requested.

## Current build and test commands

From `android/` (needs JDK 21 and Android SDK; `android/local.properties` points to the SDK and is git-ignored):

```powershell
.\gradlew.bat testDebugUnitTest assembleDebug
```

Optional release build (set all four signing values; never commit keystores or passwords):

```powershell
$env:SMRITI_KEYSTORE = "C:\path\to\release.jks"
$env:SMRITI_KEYSTORE_PASSWORD = "..."
$env:SMRITI_KEY_ALIAS = "..."
$env:SMRITI_KEY_PASSWORD = "..."
$env:SMRITI_BASE_URL = "https://your-production-origin.example"
.\gradlew.bat testReleaseUnitTest assembleRelease
```

The base URL must be `https://` (enforced at Gradle configuration time); cleartext traffic is disabled in the manifest. A debug build uses the default production HTTPS URL unless overridden.

**Status of the old snippets below:** written before compilation and NOT kept in sync with `android/`; do not copy them over the current files.

## 1. Design
The app is a thin shell. Server, dose rules, dashboard and Sarvam code stay as they are.

| Part | Job |
|---|---|
| MainActivity | WebView showing /elder (login and voice reply) |
| Sync | Downloads schedule and reminder audio |
| Alarms | setAlarmClock for each medicine, and reschedule after restart |
| AlarmService | Plays the saved audio on the ALARM volume, shows a notification |

The Sarvam key never enters the app. No extra libraries.

**Limits:** Android 8+ only. Force stop cancels alarms. A powered-off phone cannot ring. Some battery savers block alarms. A new medicine reaches the phone on app open, or at the next background sync (about 15 minutes, sometimes later).

## 2. Deadline and go/no-go
| Date | Work | Gate |
|---|---|---|
| Dec 26 | B7, B8 (live HTTPS link), install Android Studio | Web version works on your phone |
| Dec 27 morning | A1: test alarm | Locked phone speaks with app swiped away |
| Dec 27 afternoon | A0 server routes, A2 full app | Real medicine rings |
| Dec 27 8 PM | Decide | If alarms still fail, ship Level 1 |
| Dec 28 | Fix, APK, video | No new features after 6 PM |
| Dec 29 | Submit by 6 PM | |

**You get a mobile app either way.** Level 1: the WebView app (install, open, reply by voice). Level 2: Level 1 plus background alarms.

## 3. Saving AI credits
1. Create the project with Android Studio's template. Do not ask AI to generate a project.
2. Copy the code below yourself. That costs nothing.
3. Build errors: paste only the error and that one file into Gemini (web). Then OpenCode. Use Antigravity last.
4. Never ask any tool to "review the whole project".
5. A0 is the only server task; give it to OpenCode.

## 4. Task A0: server changes (OpenCode)
> Read AGENTS.md and section 4 of docs/ANDROID.md. Write tests first. Add, PIN-protected:
> 1. GET /api/schedule returning {"medicines":[{"id":1,"time":"20:00"}]} for active medicines.
> 2. GET /api/medicines/{id}/audio returning the cached reminder WAV in the saved language (404 if missing or removed).
> (/elder?auto=1 already works.)
> Do not change dose rules. Run pytest.

Commit, push, redeploy. Then log in at LIVE_URL/elder in the phone's Chrome to confirm it works.

## 5. Phone and project setup
Phone: Settings > About phone > tap Build number 7 times. Then Developer options > USB debugging. Connect the cable and accept the prompt.

Android Studio: New Project > **Empty Views Activity**. Name `Smriti`, package `com.smriti.app`, Kotlin, minimum SDK 26, save inside your repo as `android/`. Press Run once to see the blank app on your phone.

Then replace or create the files below in `app/src/main/`. Put any short WAV as `res/raw/test.wav` (create the `raw` folder; one of your demo WAVs works).

## 6. AndroidManifest.xml
```xml
<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
  <uses-permission android:name="android.permission.INTERNET"/>
  <uses-permission android:name="android.permission.RECORD_AUDIO"/>
  <uses-permission android:name="android.permission.MODIFY_AUDIO_SETTINGS"/>
  <uses-permission android:name="android.permission.POST_NOTIFICATIONS"/>
  <uses-permission android:name="android.permission.USE_EXACT_ALARM"/>
  <uses-permission android:name="android.permission.SCHEDULE_EXACT_ALARM" android:maxSdkVersion="32"/>
  <uses-permission android:name="android.permission.FOREGROUND_SERVICE"/>
  <uses-permission android:name="android.permission.FOREGROUND_SERVICE_MEDIA_PLAYBACK"/>
  <uses-permission android:name="android.permission.RECEIVE_BOOT_COMPLETED"/>
  <uses-permission android:name="android.permission.USE_FULL_SCREEN_INTENT"/>
  <uses-permission android:name="android.permission.WAKE_LOCK"/>

  <application android:label="Smriti" android:icon="@mipmap/ic_launcher"
      android:theme="@style/Theme.Smriti" android:allowBackup="false">
    <activity android:name=".MainActivity" android:exported="true" android:launchMode="singleTop">
      <intent-filter>
        <action android:name="android.intent.action.MAIN"/>
        <category android:name="android.intent.category.LAUNCHER"/>
      </intent-filter>
    </activity>
    <service android:name=".AlarmService" android:exported="false"
        android:foregroundServiceType="mediaPlayback"/>
    <receiver android:name=".AlarmReceiver" android:exported="false"/>
    <receiver android:name=".BootReceiver" android:exported="false">
      <intent-filter>
        <action android:name="android.intent.action.BOOT_COMPLETED"/>
      </intent-filter>
    </receiver>
  </application>
</manifest>
```

## 7. Alarms.kt
```kotlin
package com.smriti.app

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import org.json.JSONArray
import java.util.Calendar
import java.util.TimeZone

const val BASE_URL = "https://YOUR-LIVE-LINK"   // no slash at the end
const val SYNC = "sync"

object Alarms {
    private fun prefs(c: Context) = c.getSharedPreferences("smriti", Context.MODE_PRIVATE)

    fun pending(c: Context, code: Int, id: Int, attempt: Int, action: String = "ring"): PendingIntent {
        val i = Intent(c, AlarmReceiver::class.java).setAction(action)
            .putExtra("id", id).putExtra("attempt", attempt)
        return PendingIntent.getBroadcast(c, code, i,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
    }

    fun set(c: Context, at: Long, op: PendingIntent) {
        val am = c.getSystemService(AlarmManager::class.java)
        val show = PendingIntent.getActivity(c, 0, Intent(c, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE)
        try { am.setAlarmClock(AlarmManager.AlarmClockInfo(at, show), op) }
        catch (e: SecurityException) { am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, op) }
    }

    /** Next time HH:MM happens in India. */
    fun nextTime(hhmm: String): Long {
        val cal = Calendar.getInstance(TimeZone.getTimeZone("Asia/Kolkata"))
        val (h, m) = hhmm.split(":").map { it.toInt() }
        cal.set(Calendar.HOUR_OF_DAY, h); cal.set(Calendar.MINUTE, m)
        cal.set(Calendar.SECOND, 0); cal.set(Calendar.MILLISECOND, 0)
        if (cal.timeInMillis <= System.currentTimeMillis()) cal.add(Calendar.DAY_OF_MONTH, 1)
        return cal.timeInMillis
    }

    /** Replace all daily alarms with this list. */
    fun apply(c: Context, medicines: JSONArray) {
        val am = c.getSystemService(AlarmManager::class.java)
        val old = JSONArray(prefs(c).getString("meds", "[]"))
        val keep = (0 until medicines.length()).map { medicines.getJSONObject(it).getInt("id") }.toSet()
        for (i in 0 until old.length()) {
            val id = old.getJSONObject(i).getInt("id")
            if (id !in keep) for (a in 0..2) am.cancel(pending(c, id * 10 + a, id, a))
        }
        prefs(c).edit().putString("meds", medicines.toString()).apply()
        for (i in 0 until medicines.length()) {
            val m = medicines.getJSONObject(i)
            val id = m.getInt("id")
            set(c, nextTime(m.getString("time")), pending(c, id * 10, id, 0))
        }
    }

    fun restore(c: Context) {
        apply(c, JSONArray(prefs(c).getString("meds", "[]")))
        scheduleSync(c)
    }

    fun scheduleSync(c: Context) {
        c.getSystemService(AlarmManager::class.java).setAndAllowWhileIdle(
            AlarmManager.RTC_WAKEUP, System.currentTimeMillis() + 15 * 60_000,
            pending(c, 1, 0, 0, SYNC))
    }
}

class AlarmReceiver : BroadcastReceiver() {
    override fun onReceive(c: Context, i: Intent) {
        if (i.action == SYNC) {
            val result = goAsync()
            Thread {
                try { Sync.run(c) } finally { Alarms.scheduleSync(c); result.finish() }
            }.start()
            return
        }
        val id = i.getIntExtra("id", 0)
        val attempt = i.getIntExtra("attempt", 0)
        c.startForegroundService(Intent(c, AlarmService::class.java)
            .putExtra("id", id).putExtra("attempt", attempt))
        // up to 2 repeats, 5 minutes apart
        if (attempt < 2) Alarms.set(c, System.currentTimeMillis() + 5 * 60_000,
            Alarms.pending(c, id * 10 + attempt + 1, id, attempt + 1))
        if (attempt == 0) Alarms.restore(c)   // sets tomorrow's alarm
    }
}

class BootReceiver : BroadcastReceiver() {
    // Only schedule here. Playing audio after boot is not allowed.
    override fun onReceive(c: Context, i: Intent) {
        if (i.action == Intent.ACTION_BOOT_COMPLETED) Alarms.restore(c)
    }
}
```

## 8. Sync.kt
```kotlin
package com.smriti.app

import android.content.Context
import android.webkit.CookieManager
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL

object Sync {
    fun get(path: String): ByteArray? = try {
        val con = URL(BASE_URL + path).openConnection() as HttpURLConnection
        con.connectTimeout = 8000; con.readTimeout = 8000
        CookieManager.getInstance().getCookie(BASE_URL)?.let { con.setRequestProperty("Cookie", it) }
        try { if (con.responseCode == 200) con.inputStream.use { it.readBytes() } else null }
        finally { con.disconnect() }
    } catch (e: Exception) { null }

    fun audioFile(c: Context, id: Int) = File(c.filesDir, "med_$id.wav")

    /** Offline or logged out: keeps the old alarms and audio. */
    fun run(c: Context) {
        val body = get("/api/schedule") ?: return
        val meds = JSONObject(String(body)).getJSONArray("medicines")
        for (i in 0 until meds.length()) {
            val id = meds.getJSONObject(i).getInt("id")
            get("/api/medicines/$id/audio")?.let { audioFile(c, id).writeBytes(it) }
        }
        Alarms.apply(c, meds)
    }

    /** True only if the server clearly says today's latest dose is answered. */
    fun answered(id: Int): Boolean = try {
        val doses = JSONObject(String(get("/api/today")!!)).getJSONArray("doses")
        var status = ""
        for (i in 0 until doses.length()) {
            val d = doses.getJSONObject(i)
            if (d.getInt("medicine_id") == id) status = d.getString("status")
        }
        status == "taken" || status == "not_taken"
    } catch (e: Exception) { false }
}
```

## 9. AlarmService.kt
```kotlin
package com.smriti.app

import android.app.*
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.media.RingtoneManager
import android.net.Uri
import android.os.*

class AlarmService : Service() {
    private var player: MediaPlayer? = null
    private var run = 0
    private val handler = Handler(Looper.getMainLooper())

    override fun onBind(i: Intent?): IBinder? = null

    override fun onStartCommand(i: Intent?, flags: Int, startId: Int): Int {
        showNotification()
        val id = i?.getIntExtra("id", 0) ?: 0
        val attempt = i?.getIntExtra("attempt", 0) ?: 0
        val mine = ++run
        Thread {
            val skip = attempt > 0 && Sync.answered(id)
            handler.post {
                if (mine != run) return@post
                if (skip) stopSelf() else play(id, 3)
            }
        }.start()
        return START_NOT_STICKY
    }

    private fun showNotification() {
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel("med", "Medicine reminders",
            NotificationManager.IMPORTANCE_HIGH).apply { setSound(null, null) })
        val open = PendingIntent.getActivity(this, 2,
            Intent(this, MainActivity::class.java).putExtra("alarm", true)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val n = Notification.Builder(this, "med")
            .setSmallIcon(android.R.drawable.ic_lock_idle_alarm)
            .setContentTitle("Medicine time")
            .setContentText("Tap to answer")
            .setCategory(Notification.CATEGORY_ALARM)
            .setContentIntent(open)
            .setFullScreenIntent(open, true)
            .addAction(Notification.Action.Builder(null, "Reply", open).build())
            .build()
        if (Build.VERSION.SDK_INT >= 29)
            startForeground(1, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK)
        else startForeground(1, n)
    }

    private fun play(id: Int, times: Int) {
        player?.release()
        val saved = Sync.audioFile(this, id)
        val uri = when {
            saved.exists() -> Uri.fromFile(saved)
            id == 0 -> Uri.parse("android.resource://$packageName/${R.raw.test}")
            else -> RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM)
        }
        player = MediaPlayer().apply {
            setAudioAttributes(AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_ALARM)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            setWakeMode(this@AlarmService, PowerManager.PARTIAL_WAKE_LOCK)
            setDataSource(this@AlarmService, uri)
            setOnCompletionListener {
                if (times > 1) handler.postDelayed({ play(id, times - 1) }, 3000) else finishQuietly()
            }
            prepare()
            start()
        }
        // safety stop, e.g. for a looping ringtone
        handler.postDelayed({ finishQuietly() }, 45_000)
    }

    private fun finishQuietly() {
        // keep the notification so the elder can still reply
        stopForeground(STOP_FOREGROUND_DETACH)
        stopSelf()
    }

    override fun onDestroy() {
        run++
        handler.removeCallbacksAndMessages(null)
        player?.release()
        player = null
        super.onDestroy()
    }
}
```

## 10. MainActivity.kt
```kotlin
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
```

## 11. Task A1: the go/no-go test (do before A0)
Temporarily add this at the end of `onCreate`:
```kotlin
Alarms.set(this, System.currentTimeMillis() + 60_000, Alarms.pending(this, 999, 0, 2))
```
Run, allow the permissions, swipe the app away, lock the phone and wait one minute. `test.wav` must play three times. Set BASE_URL to any https address until B8 is done. **Delete this line afterwards.**

## 12. Task A2: full test
1. Set BASE_URL to your live link and run. Log in with the PIN.
2. On the dashboard add a medicine 20 minutes ahead. Open the app once so it syncs.
3. Swipe it away and lock the phone.
4. It speaks. Tap Reply, unlock if asked, answer, and check the dashboard.

"Remind now" does not ring the native alarm; it only works while the elder page is open. For the video, use a medicine a few minutes ahead.

## 13. If it does not ring
| Check | Where |
|---|---|
| Alarm volume up | Phone volume panel |
| Notifications allowed | App info > Notifications |
| Battery: Unrestricted | App info > Battery |
| Autostart on (Xiaomi, Oppo, Vivo, Realme) | App info or the phone's security app |
| Full screen alerts allowed (Android 14+) | App info or special app access |
| What failed | Android Studio > Logcat, filter `smriti` |

Silent playback on Android 17: confirm USE_EXACT_ALARM is in the manifest and the audio uses USAGE_ALARM.

## 14. Test checklist
- [ ] Rings with app swiped away and screen locked
- [ ] Rings after restart without opening the app
- [ ] Rings with mobile data off (audio is saved)
- [ ] Repeats if ignored, stops repeating after "taken"
- [ ] Removed medicine does not ring after a sync
- [ ] Reply updates the dashboard; unclear never shows Taken

## 15. Release for the hackathon
Android Studio: Build > Build APK(s). For a production release, sign with a keystore kept outside the repo using the `SMRITI_KEYSTORE`, `SMRITI_KEYSTORE_PASSWORD`, `SMRITI_KEY_ALIAS`, and `SMRITI_KEY_PASSWORD` environment variables (or matching Gradle properties). Test that APK on a phone, then attach it to a GitHub Release. Say in the README: "Android app; allow install from unknown sources." Keep the web link too, since judges may not install an APK.

Security notes:
- Use only an `https://` `SMRITI_BASE_URL`; the WebView blocks off-origin navigation and only grants microphone permission to the configured origin.
- Alarm launch intents carry a per-install random `alarm_token` that is verified before showing over the lock screen or stopping the alarm.
- Signing out, a 401/403 from sync, or switching accounts clears cached alarms and audio.
- Background sync uses JobScheduler (15-minute periodic minimum, persisted), and falls back gracefully if scheduling is unavailable.
- Never commit `local.properties`, keystores, `build/` folders, secrets, or real health data.
