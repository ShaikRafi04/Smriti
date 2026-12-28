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
    private var run = 0
    private val handler = Handler(Looper.getMainLooper())

    override fun onBind(i: Intent?): IBinder? = null

    override fun onStartCommand(i: Intent?, flags: Int, startId: Int): Int {
        showNotification()
        val id = i?.getIntExtra("id", 0) ?: 0
        val attempt = i?.getIntExtra("attempt", 0) ?: 0
        val mine = ++run
        Thread {
            val skip = if (attempt > 0) {
                Sync.answered(id, attempt)
            } else {
                Log.d("smriti", "id=$id attempt=$attempt http=skipped cookie=n/a status=n/a skip=false")
                false
            }
            handler.post {
                if (mine != run) return@post
                if (skip) {
                    Alarms.cancelRetries(this@AlarmService, id)
                    stopForeground(STOP_FOREGROUND_REMOVE)
                    getSystemService(NotificationManager::class.java).cancel(1)
                    stopSelf()
                } else {
                    // up to 2 repeats, 5 minutes apart, only when not answered
                    if (attempt < 2) Alarms.set(
                        this@AlarmService,
                        System.currentTimeMillis() + 5 * 60_000,
                        Alarms.pending(this@AlarmService, id * 10 + attempt + 1, id, attempt + 1),
                    )
                    play(id, 3)
                }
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