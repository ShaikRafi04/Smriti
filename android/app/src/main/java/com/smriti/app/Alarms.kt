package com.smriti.app

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import org.json.JSONArray
import java.security.MessageDigest
import java.util.UUID

val BASE_URL: String = BuildConfig.SMRITI_BASE_URL.trim().trimEnd('/')

const val ACTION_OPEN_ALARM = "com.smriti.app.action.OPEN_ALARM"
const val EXTRA_ALARM_TOKEN = "alarm_token"

/** Legacy sync action from older versions; new syncs use JobScheduler. */
const val SYNC = "sync"

object Alarms {
    private const val TAG = "smriti"
    private const val PREFS = "smriti"
    private const val KEY_MEDS = "meds"
    private const val KEY_ALARM_TOKEN = "alarm_token"

    private fun prefs(c: Context) = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    @Synchronized
    fun alarmToken(c: Context): String {
        val p = prefs(c)
        val existing = p.getString(KEY_ALARM_TOKEN, null)
        if (!existing.isNullOrBlank()) return existing
        val token = UUID.randomUUID().toString()
        p.edit().putString(KEY_ALARM_TOKEN, token).apply()
        return token
    }

    fun isValidAlarmToken(c: Context, token: String?): Boolean {
        if (token.isNullOrEmpty()) return false
        val expected = prefs(c).getString(KEY_ALARM_TOKEN, null) ?: return false
        return MessageDigest.isEqual(
            token.toByteArray(Charsets.UTF_8),
            expected.toByteArray(Charsets.UTF_8),
        )
    }

    fun openPendingIntent(c: Context, requestCode: Int): PendingIntent {
        val i = Intent(c, MainActivity::class.java)
            .setAction(ACTION_OPEN_ALARM)
            .putExtra(EXTRA_ALARM_TOKEN, alarmToken(c))
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        return PendingIntent.getActivity(
            c,
            requestCode,
            i,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
    }

    fun pending(c: Context, code: Int, id: Int, attempt: Int, action: String = "ring"): PendingIntent {
        val i = Intent(c, AlarmReceiver::class.java).setAction(action)
            .putExtra("id", id).putExtra("attempt", attempt)
        return PendingIntent.getBroadcast(
            c,
            code,
            i,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
    }

    fun set(c: Context, at: Long, op: PendingIntent) {
        val am = c.getSystemService(AlarmManager::class.java)
        val show = openPendingIntent(c, 0)
        try {
            am.setAlarmClock(AlarmManager.AlarmClockInfo(at, show), op)
        } catch (_: SecurityException) {
            am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, op)
        }
    }

    /** Next time HH:MM happens in India. */
    fun nextTime(hhmm: String): Long = Schedule.nextTime(hhmm)

    private fun cancelMedicine(c: Context, id: Int) {
        val am = c.getSystemService(AlarmManager::class.java)
        for (attempt in 0..2) {
            val op = pending(c, id * 10 + attempt, id, attempt)
            am.cancel(op)
            op.cancel()
        }
    }

    private fun storedMedicines(c: Context): JSONArray =
        runCatching { JSONArray(prefs(c).getString(KEY_MEDS, "[]")) }
            .getOrDefault(JSONArray())

    /** Replace all daily alarms with this list. */
    fun apply(c: Context, medicines: JSONArray) {
        val old = storedMedicines(c)
        val keep = mutableSetOf<Int>()
        for (i in 0 until medicines.length()) {
            val m = medicines.optJSONObject(i) ?: continue
            if (m.has("id")) keep.add(m.getInt("id"))
        }
        for (i in 0 until old.length()) {
            val oldMed = old.optJSONObject(i) ?: continue
            val id = oldMed.optInt("id", 0)
            if (id > 0 && id !in keep) cancelMedicine(c, id)
        }
        prefs(c).edit().putString(KEY_MEDS, medicines.toString()).apply()
        for (i in 0 until medicines.length()) {
            val m = medicines.optJSONObject(i) ?: continue
            val id = m.optInt("id", 0)
            val time = m.optString("time", "")
            if (id <= 0) continue
            val at = runCatching { nextTime(time) }.getOrNull() ?: continue
            set(c, at, pending(c, id * 10, id, 0))
        }
    }

    /** Cancel cached alarms and audio when the session is gone or account changes. */
    fun clearAll(c: Context) {
        val old = storedMedicines(c)
        for (i in 0 until old.length()) {
            val oldMed = old.optJSONObject(i) ?: continue
            val id = oldMed.optInt("id", 0)
            if (id > 0) cancelMedicine(c, id)
        }
        prefs(c).edit().putString(KEY_MEDS, "[]").apply()
        Log.d(TAG, "alarms cleared")
    }

    fun cancelRetries(c: Context, id: Int) {
        val am = c.getSystemService(AlarmManager::class.java)
        for (attempt in 1..2) {
            val op = pending(c, id * 10 + attempt, id, attempt)
            am.cancel(op)
            op.cancel()
        }
    }

    fun restore(c: Context) {
        apply(c, storedMedicines(c))
        scheduleSync(c)
    }

    /** Schedule periodic background sync through JobScheduler, plus cancel legacy alarm. */
    fun scheduleSync(c: Context) {
        val am = c.getSystemService(AlarmManager::class.java)
        val legacy = Intent(c, AlarmReceiver::class.java).setAction(SYNC)
        val legacyOp = PendingIntent.getBroadcast(
            c,
            1,
            legacy,
            PendingIntent.FLAG_NO_CREATE or PendingIntent.FLAG_IMMUTABLE,
        )
        if (legacyOp != null) {
            am.cancel(legacyOp)
            legacyOp.cancel()
        }
        SyncJobService.schedule(c)
    }
}

class AlarmReceiver : BroadcastReceiver() {
    override fun onReceive(c: Context, i: Intent) {
        if (i.action == SYNC) {
            // Migrate an old-style sync alarm to the JobScheduler path.
            Alarms.scheduleSync(c)
            return
        }
        val id = i.getIntExtra("id", 0)
        val attempt = i.getIntExtra("attempt", 0)
        if (id <= 0 || attempt !in 0..2) return
        try {
            c.startForegroundService(
                Intent(c, AlarmService::class.java)
                    .setAction(AlarmService.ACTION_RING)
                    .putExtra("id", id)
                    .putExtra("attempt", attempt)
            )
        } catch (e: Exception) {
            Log.d("smriti", "could not start alarm service: ${e.javaClass.simpleName}")
        }
        if (attempt == 0) Alarms.restore(c) // sets tomorrow's alarm
    }
}

class BootReceiver : BroadcastReceiver() {
    // Only schedule here. Playing audio after boot is not allowed.
    override fun onReceive(c: Context, i: Intent) {
        when (i.action) {
            Intent.ACTION_BOOT_COMPLETED,
            Intent.ACTION_MY_PACKAGE_REPLACED,
            Intent.ACTION_TIME_CHANGED,
            Intent.ACTION_TIMEZONE_CHANGED,
            -> Alarms.restore(c)
        }
    }
}
