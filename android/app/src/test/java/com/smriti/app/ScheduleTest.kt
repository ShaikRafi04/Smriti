package com.smriti.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test
import java.util.Calendar
import java.util.TimeZone

class ScheduleTest {
    private val ist = TimeZone.getTimeZone("Asia/Kolkata")

    private fun istMillis(
        year: Int,
        month: Int,
        day: Int,
        hour: Int,
        minute: Int,
        second: Int = 0,
        millis: Int = 0,
    ): Long {
        val cal = Calendar.getInstance(ist)
        cal.clear()
        cal.set(year, month - 1, day, hour, minute, second)
        cal.set(Calendar.MILLISECOND, millis)
        return cal.timeInMillis
    }

    @Test
    fun nextTimeLaterTodayStaysTodayInIndia() {
        val now = istMillis(2026, 12, 30, 8, 59, 59)
        val expected = istMillis(2026, 12, 30, 9, 0, 0)
        assertEquals(expected, Schedule.nextTime("09:00", now))
    }

    @Test
    fun nextTimeAfterTodaysTimeMovesToTomorrow() {
        val now = istMillis(2026, 12, 30, 9, 0, 1)
        val expected = istMillis(2026, 12, 31, 9, 0, 0)
        assertEquals(expected, Schedule.nextTime("09:00", now))
    }

    @Test
    fun nextTimeAtExactMinuteSchedulesTomorrowInsteadOfLooping() {
        val now = istMillis(2026, 12, 30, 9, 0, 0, 0)
        val expected = istMillis(2026, 12, 31, 9, 0, 0)
        assertEquals(expected, Schedule.nextTime("09:00", now))
    }

    @Test
    fun nextTimeIsIndependentOfDeviceDefaultTimeZone() {
        val previous = TimeZone.getDefault()
        try {
            TimeZone.setDefault(TimeZone.getTimeZone("UTC"))
            val now = istMillis(2026, 12, 30, 20, 30, 0)
            val expected = istMillis(2026, 12, 30, 21, 0, 0)
            assertEquals(expected, Schedule.nextTime("21:00", now))
        } finally {
            TimeZone.setDefault(previous)
        }
    }

    @Test
    fun parseTimeRejectsInvalidValues() {
        assertThrows(IllegalArgumentException::class.java) { Schedule.parseTime("9") }
        assertThrows(IllegalArgumentException::class.java) { Schedule.parseTime("24:00") }
        assertThrows(IllegalArgumentException::class.java) { Schedule.parseTime("09:60") }
        assertThrows(IllegalArgumentException::class.java) { Schedule.parseTime("ab:cd") }
    }
}
