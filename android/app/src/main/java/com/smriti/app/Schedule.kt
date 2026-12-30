package com.smriti.app

import java.util.Calendar
import java.util.TimeZone

/** Pure time helpers so scheduling behaviour can be unit tested without Android. */
object Schedule {
    val INDIA_TIME_ZONE: TimeZone = TimeZone.getTimeZone("Asia/Kolkata")

    fun parseTime(hhmm: String): Pair<Int, Int> {
        val parts = hhmm.trim().split(":")
        require(parts.size == 2) { "Time must be HH:MM" }
        val hour = parts[0].toIntOrNull()
        val minute = parts[1].toIntOrNull()
        require(hour != null && minute != null) { "Time must be numeric HH:MM" }
        require(hour in 0..23 && minute in 0..59) { "Time must be between 00:00 and 23:59" }
        return hour to minute
    }

    /** Next time HH:MM happens in India at or after [nowMillis]. */
    fun nextTime(
        hhmm: String,
        nowMillis: Long = System.currentTimeMillis(),
        zone: TimeZone = INDIA_TIME_ZONE,
    ): Long {
        val (hour, minute) = parseTime(hhmm)
        val calendar = Calendar.getInstance(zone)
        calendar.timeInMillis = nowMillis
        calendar.set(Calendar.HOUR_OF_DAY, hour)
        calendar.set(Calendar.MINUTE, minute)
        calendar.set(Calendar.SECOND, 0)
        calendar.set(Calendar.MILLISECOND, 0)
        if (calendar.timeInMillis <= nowMillis) {
            calendar.add(Calendar.DAY_OF_MONTH, 1)
        }
        return calendar.timeInMillis
    }
}
