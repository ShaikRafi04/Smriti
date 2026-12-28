package com.smriti.app

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import org.json.JSONArray
import java.util.Calendar
import java.util.TimeZone

const val BASE_URL = "https://smriti-luel.onrender.com"   // no slash at the end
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

    fun cancelRetries(c: Context, id: Int) {
        val am = c.getSystemService(AlarmManager::class.java)
        for (a in 1..2) {
            val op = pending(c, id * 10 + a, id, a)
            am.cancel(op)
            op.cancel()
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
        if (attempt == 0) Alarms.restore(c)   // sets tomorrow's alarm
    }
}

class BootReceiver : BroadcastReceiver() {
    // Only schedule here. Playing audio after boot is not allowed.
    override fun onReceive(c: Context, i: Intent) {
        if (i.action == Intent.ACTION_BOOT_COMPLETED) Alarms.restore(c)
    }
}
