package com.smriti.app

import android.content.Context
import android.util.Log
import android.webkit.CookieManager
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.time.OffsetDateTime

object Sync {
    private const val CONNECT_TIMEOUT_MS = 15_000
    private const val READ_TIMEOUT_MS = 20_000
    private const val TAG = "smriti"

    private data class FetchResult(
        val code: Int,
        val cookiePresent: Boolean,
        val body: ByteArray?,
        val error: String? = null,
    )

    private fun fetch(path: String, timeoutMs: Int? = null): FetchResult {
        val url = BASE_URL + path
        val cm = CookieManager.getInstance()
        val cookie = cm.getCookie(url) ?: cm.getCookie(BASE_URL)
        val cookiePresent = !cookie.isNullOrBlank()
        var con: HttpURLConnection? = null
        return try {
            con = (URL(url).openConnection() as HttpURLConnection).apply {
                connectTimeout = timeoutMs ?: CONNECT_TIMEOUT_MS
                readTimeout = timeoutMs ?: READ_TIMEOUT_MS
                if (cookiePresent) setRequestProperty("Cookie", cookie)
            }
            val code = con.responseCode
            val body = if (code == 200) con.inputStream.use { it.readBytes() } else null
            FetchResult(code = code, cookiePresent = cookiePresent, body = body)
        } catch (e: Exception) {
            FetchResult(
                code = -1,
                cookiePresent = cookiePresent,
                body = null,
                error = e.javaClass.simpleName,
            )
        } finally {
            con?.disconnect()
        }
    }

    fun get(path: String): ByteArray? = fetch(path).body

    fun audioFile(c: Context, id: Int) = File(c.filesDir, "med_$id.wav")

    /** Offline or logged out: keeps the old alarms and audio. */
    @Synchronized
    fun run(c: Context) {
        // A bad reply or full storage must not crash the app.
        try {
            update(c)
        } catch (e: Exception) {
            Log.d(TAG, "sync failed: ${e.javaClass.simpleName}")
        }
    }

    private fun update(c: Context) {
        val body = get("/api/schedule") ?: return
        val meds = JSONObject(String(body, Charsets.UTF_8)).getJSONArray("medicines")
        for (i in 0 until meds.length()) {
            val id = meds.getJSONObject(i).getInt("id")
            get("/api/medicines/$id/audio")?.let { audioFile(c, id).writeBytes(it) }
        }
        Alarms.apply(c, meds)
    }

    private fun parseDue(raw: String): OffsetDateTime? =
        if (raw.isBlank()) null else try { OffsetDateTime.parse(raw) } catch (_: Exception) { null }

    /** True only if the server clearly says today's latest dose is final (taken/not_taken/missed). */
    fun answered(id: Int, attempt: Int = -1): Boolean {
        // First ring: do not delay the reminder for a slow server.
        val res = fetch("/api/today", if (attempt == 0) 4_000 else null)
        if (res.body == null) {
            val err = res.error?.let { " err=$it" } ?: ""
            Log.d(
                TAG,
                "id=$id attempt=$attempt http=${res.code} cookie=${res.cookiePresent} status=none skip=false$err",
            )
            return false
        }
        return try {
            val doses = JSONObject(String(res.body, Charsets.UTF_8)).getJSONArray("doses")
            var found = false
            var latestDue: OffsetDateTime? = null
            var latestDueRaw = ""
            var latestId = Int.MIN_VALUE
            var status = ""
            for (i in 0 until doses.length()) {
                val d = doses.getJSONObject(i)
                if (d.getInt("medicine_id") != id) continue
                val dueRaw = d.optString("due_at", "")
                val due = parseDue(dueRaw)
                val doseId = d.optInt("id", i)
                val isNewer = when {
                    !found -> true
                    due != null && latestDue != null ->
                        due.isAfter(latestDue) || (due.isEqual(latestDue) && doseId >= latestId)
                    else ->
                        dueRaw > latestDueRaw || (dueRaw == latestDueRaw && doseId >= latestId)
                }
                if (isNewer) {
                    found = true
                    latestDue = due
                    latestDueRaw = dueRaw
                    latestId = doseId
                    status = d.optString("status", "")
                }
            }
            val skip = status == "taken" || status == "not_taken" || status == "missed"
            Log.d(
                TAG,
                "id=$id attempt=$attempt http=${res.code} cookie=${res.cookiePresent} status=${status.ifEmpty { "none" }} skip=$skip",
            )
            skip
        } catch (e: Exception) {
            Log.d(
                TAG,
                "id=$id attempt=$attempt http=${res.code} cookie=${res.cookiePresent} status=parse_error skip=false err=${e.javaClass.simpleName}",
            )
            false
        }
    }
}
