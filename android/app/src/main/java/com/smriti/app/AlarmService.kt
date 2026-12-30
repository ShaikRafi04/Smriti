package com.smriti.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.media.RingtoneManager
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.util.Log
import java.util.concurrent.Executors

class AlarmService : Service() {
    private var player: MediaPlayer? = null
    private val handler = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()
    private val queue = ArrayDeque<Pair<Int, Int>>()   // (medicine id, attempt)
    private var busy = false
    private var stopped = false
    private var played = false
    private var turn = 0   // ignores a late check from an earlier medicine
    private var currentId = 0
    private var currentAttempt = -1

    override fun onBind(i: Intent?): IBinder? = null

    override fun onStartCommand(i: Intent?, flags: Int, startId: Int): Int {
        val id = i?.getIntExtra("id", 0) ?: 0
        val attempt = i?.getIntExtra("attempt", 0) ?: 0
        if (id <= 0 || attempt !in 0..2) {
            stopSelf()
            return START_NOT_STICKY
        }
        if (queue.any { it.first == id && it.second == attempt } ||
            (busy && currentId == id && currentAttempt == attempt)
        ) {
            return START_NOT_STICKY
        }

        showNotification()
        // Book the next repeat now, so it survives if this sound is stopped early.
        if (attempt < 2) {
            Alarms.set(
                this,
                System.currentTimeMillis() + 5 * 60_000,
                Alarms.pending(this, id * 10 + attempt + 1, id, attempt + 1),
            )
        }
        // Two medicines can be due at the same minute: play them one after another.
        queue.addLast(id to attempt)
        if (!busy) next()
        return START_NOT_STICKY
    }

    private fun releasePlayer() {
        try {
            player?.release()
        } catch (_: Exception) {
            // Ignore release errors.
        }
        player = null
    }

    private fun next() {
        turn++
        val mine = turn
        handler.removeCallbacksAndMessages(null)
        releasePlayer()
        val job = queue.removeFirstOrNull()
        if (job == null) {
            busy = false
            currentId = 0
            currentAttempt = -1
            if (played) finishQuietly() else {
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
            }
            return
        }
        busy = true
        val (id, attempt) = job
        currentId = id
        currentAttempt = attempt
        if (stopped) return
        worker.execute {
            // Also checked on the first ring: a queued medicine may already be answered.
            val skip = Sync.answered(id, attempt)
            // Self-heal if an earlier sync missed the voice file (for example after a timeout).
            if (!skip) Sync.ensureAudio(this@AlarmService, id)
            handler.post {
                if (stopped || mine != turn) return@post
                if (skip) {
                    Alarms.cancelRetries(this@AlarmService, id)
                    next()
                } else {
                    played = true
                    handler.postDelayed({
                        if (!stopped && mine == turn) next()
                    }, 45_000)   // safety stop
                    play(id, 3)
                }
            }
        }
    }

    private fun showNotification() {
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(
                CHANNEL_ID,
                "Medicine reminders",
                NotificationManager.IMPORTANCE_HIGH,
            ).apply { setSound(null, null) }
        )
        val open = Alarms.openPendingIntent(this, 2)
        val n = Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_lock_idle_alarm)
            .setContentTitle("Medicine time")
            .setContentText("Tap to answer")
            .setCategory(Notification.CATEGORY_ALARM)
            .setVisibility(Notification.VISIBILITY_PRIVATE)
            .setAutoCancel(true)
            .setContentIntent(open)
            .addAction(Notification.Action.Builder(null, "Reply", open).build())
            .build()
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTIFICATION_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK)
        } else {
            startForeground(NOTIFICATION_ID, n)
        }
    }

    private fun play(id: Int, times: Int) {
        if (stopped) return
        val saved = Sync.audioFile(this, id)
        val voiceReady = id != 0 && Sync.isVoiceReady(this, id)
        if (id != 0 && !voiceReady) {
            Log.d("smriti", "voice missing id=$id; using fallback alarm tone")
        }
        val uri = when {
            voiceReady -> Uri.fromFile(saved)
            id == 0 -> Uri.parse("android.resource://$packageName/${R.raw.test}")
            else -> RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM)
        }
        try {
            start(uri, id, times)
        } catch (e: Exception) {
            // A damaged file must not silence the reminder.
            Log.d("smriti", "play failed: ${e.javaClass.simpleName}")
            saved.delete()
            try {
                start(RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM), id, 1)
            } catch (_: Exception) {
                next()
            }
        }
    }

    private fun start(uri: Uri, id: Int, times: Int) {
        releasePlayer()
        val mine = turn
        player = MediaPlayer().apply {
            setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build()
            )
            setWakeMode(this@AlarmService, PowerManager.PARTIAL_WAKE_LOCK)
            setDataSource(this@AlarmService, uri)
            setOnCompletionListener {
                if (stopped || mine != turn) return@setOnCompletionListener
                if (times > 1) {
                    handler.postDelayed({
                        if (!stopped && mine == turn) repeatUnlessAnswered(id, times - 1)
                    }, 3000)
                } else {
                    next()
                }
            }
            prepare()
            start()
        }
    }

    private fun repeatUnlessAnswered(id: Int, times: Int) {
        if (stopped) return
        val mine = turn
        worker.execute {
            val done = Sync.answered(id, 0)
            handler.post {
                if (stopped || mine != turn) return@post
                if (done) {
                    Alarms.cancelRetries(this@AlarmService, id)
                    next()
                } else {
                    play(id, times)
                }
            }
        }
    }

    private fun finishQuietly() {
        // Keep the notification so the elder can still reply.
        stopForeground(STOP_FOREGROUND_DETACH)
        stopSelf()
    }

    override fun onDestroy() {
        stopped = true
        handler.removeCallbacksAndMessages(null)
        worker.shutdownNow()
        releasePlayer()
        super.onDestroy()
    }

    companion object {
        const val ACTION_RING = "com.smriti.app.action.RING"
        const val NOTIFICATION_ID = 1
        const val CHANNEL_ID = "med"
    }
}
