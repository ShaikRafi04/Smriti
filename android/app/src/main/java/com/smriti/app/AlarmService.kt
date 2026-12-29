package com.smriti.app

import android.app.*
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.media.RingtoneManager
import android.net.Uri
import android.os.*
import android.util.Log

class AlarmService : Service() {
    private var player: MediaPlayer? = null
    private val handler = Handler(Looper.getMainLooper())
    private val queue = ArrayDeque<Pair<Int, Int>>()   // (medicine id, attempt)
    private var busy = false
    private var stopped = false
    private var played = false
    private var turn = 0   // ignores a late check from an earlier medicine

    override fun onBind(i: Intent?): IBinder? = null

    override fun onStartCommand(i: Intent?, flags: Int, startId: Int): Int {
        showNotification()
        val id = i?.getIntExtra("id", 0) ?: 0
        val attempt = i?.getIntExtra("attempt", 0) ?: 0
        // Book the next repeat now, so it survives if this sound is stopped early.
        if (attempt < 2) Alarms.set(
            this,
            System.currentTimeMillis() + 5 * 60_000,
            Alarms.pending(this, id * 10 + attempt + 1, id, attempt + 1),
        )
        // Two medicines can be due at the same minute: play them one after another.
        queue.addLast(id to attempt)
        if (!busy) next()
        return START_NOT_STICKY
    }

    private fun next() {
        turn++
        handler.removeCallbacksAndMessages(null)
        player?.release()
        player = null
        val job = queue.removeFirstOrNull()
        if (job == null) {
            busy = false
            if (played) finishQuietly() else {
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
            }
            return
        }
        busy = true
        val (id, attempt) = job
        Thread {
            // Also checked on the first ring: a queued medicine may already be answered.
            val skip = id != 0 && Sync.answered(id, attempt)
            // Self-heal if an earlier sync missed the voice file (for example after a timeout).
            if (!skip && id != 0) Sync.ensureAudio(this@AlarmService, id)
            handler.post {
                if (stopped) return@post
                if (skip) {
                    Alarms.cancelRetries(this@AlarmService, id)
                    next()
                } else {
                    played = true
                    handler.postDelayed({ next() }, 45_000)   // safety stop
                    play(id, 3)
                }
            }
        }.start()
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
            .addAction(Notification.Action.Builder(null, "Reply", open).build())
            .build()
        if (Build.VERSION.SDK_INT >= 29)
            startForeground(1, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK)
        else startForeground(1, n)
    }

    private fun play(id: Int, times: Int) {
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
        player?.release()
        player = MediaPlayer().apply {
            setAudioAttributes(AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_ALARM)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            setWakeMode(this@AlarmService, PowerManager.PARTIAL_WAKE_LOCK)
            setDataSource(this@AlarmService, uri)
            setOnCompletionListener {
                if (times > 1) handler.postDelayed({ repeatUnlessAnswered(id, times - 1) }, 3000) else next()
            }
            prepare()
            start()
        }
    }

    private fun repeatUnlessAnswered(id: Int, times: Int) {
        val mine = turn
        Thread {
            val done = id != 0 && Sync.answered(id, 0)
            handler.post {
                if (stopped || mine != turn) return@post
                if (done) {
                    Alarms.cancelRetries(this@AlarmService, id)
                    next()
                } else play(id, times)
            }
        }.start()
    }

    private fun finishQuietly() {
        // keep the notification so the elder can still reply
        stopForeground(STOP_FOREGROUND_DETACH)
        stopSelf()
    }

    override fun onDestroy() {
        stopped = true
        handler.removeCallbacksAndMessages(null)
        player?.release()
        player = null
        super.onDestroy()
    }
}
