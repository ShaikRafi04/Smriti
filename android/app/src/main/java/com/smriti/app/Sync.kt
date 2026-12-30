package com.smriti.app

import android.app.NotificationManager
import android.content.Context
import android.util.Log
import android.webkit.CookieManager
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URL
import java.time.OffsetDateTime

object Sync {
    private const val TAG = "smriti"
    private const val PREFS = "smriti"
    private const val KEY_ACCOUNT = "account_key"
    private const val CONNECT_TIMEOUT_MS = 15_000
    private const val READ_TIMEOUT_MS = 45_000
    // The free server may wake up and Sarvam TTS may need a retry, so audio gets longer.
    private const val AUDIO_CONNECT_TIMEOUT_MS = 15_000
    private const val AUDIO_READ_TIMEOUT_MS = 60_000
    // At alarm time try to fetch missing voice quickly, then fall back to the alarm tone.
    private const val ALARM_CONNECT_TIMEOUT_MS = 5_000
    private const val ALARM_READ_TIMEOUT_MS = 10_000
    private const val ANSWER_READ_TIMEOUT_MS = 20_000
    private const val HTTP_ATTEMPTS = 2
    private const val RETRY_DELAY_MS = 1_500L
    private const val MAX_RESPONSE_BYTES = 10 * 1024 * 1024

    private data class FetchResult(
        val code: Int,
        val cookiePresent: Boolean,
        val body: ByteArray?,
        val error: String? = null,
    )

    private fun readLimited(input: InputStream, maxBytes: Int): ByteArray {
        val output = ByteArrayOutputStream()
        val buffer = ByteArray(16 * 1024)
        var total = 0
        input.use { stream ->
            while (true) {
                val read = stream.read(buffer)
                if (read < 0) break
                total += read
                if (total > maxBytes) throw IOException("response too large")
                output.write(buffer, 0, read)
            }
        }
        return output.toByteArray()
    }

    private fun fetchOnce(
        path: String,
        connectTimeoutMs: Int,
        readTimeoutMs: Int,
    ): FetchResult {
        val url = BASE_URL + path
        val cm = CookieManager.getInstance()
        val cookie = cm.getCookie(url) ?: cm.getCookie(BASE_URL)
        val cookiePresent = !cookie.isNullOrBlank()
        var con: HttpURLConnection? = null
        return try {
            con = (URL(url).openConnection() as HttpURLConnection).apply {
                connectTimeout = connectTimeoutMs
                readTimeout = readTimeoutMs
                instanceFollowRedirects = false
                setRequestProperty("User-Agent", "SmritiAndroid/1.0")
                if (cookiePresent) setRequestProperty("Cookie", cookie)
            }
            val code = con.responseCode
            val body = if (code == 200) {
                readLimited(con.inputStream, MAX_RESPONSE_BYTES)
            } else {
                null
            }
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

    private fun fetch(
        path: String,
        connectTimeoutMs: Int = CONNECT_TIMEOUT_MS,
        readTimeoutMs: Int = READ_TIMEOUT_MS,
        attempts: Int = HTTP_ATTEMPTS,
    ): FetchResult {
        var last = FetchResult(-1, false, null, "no_attempt")
        val total = attempts.coerceAtLeast(1)
        for (attempt in 1..total) {
            last = fetchOnce(path, connectTimeoutMs, readTimeoutMs)
            if (last.body != null) return last
            val retryable = last.error != null ||
                last.code == 408 ||
                last.code == 429 ||
                last.code >= 500
            if (!retryable || attempt >= total) break
            try {
                Thread.sleep(RETRY_DELAY_MS * attempt)
            } catch (_: InterruptedException) {
                Thread.currentThread().interrupt()
                break
            }
        }
        return last
    }

    fun get(path: String): ByteArray? = fetch(path).body

    fun audioFile(c: Context, id: Int) = File(c.filesDir, "med_$id.wav")

    fun isVoiceReady(c: Context, id: Int): Boolean {
        val file = audioFile(c, id)
        if (!file.isFile || file.length() < Wav.MIN_BYTES) return false
        return try {
            val head = ByteArray(12)
            file.inputStream().use { input ->
                var read = 0
                while (read < head.size) {
                    val n = input.read(head, read, head.size - read)
                    if (n < 0) break
                    read += n
                }
            }
            Wav.hasValidShape(head, file.length())
        } catch (_: Exception) {
            false
        }
    }

    private fun saveAtomically(target: File, bytes: ByteArray): Boolean {
        var tmp: File? = null
        return try {
            val file = File.createTempFile(target.name + ".", ".tmp", target.parentFile)
            tmp = file
            file.writeBytes(bytes)
            if (file.renameTo(target)) return true
            target.delete()
            if (file.renameTo(target)) return true
            false
        } catch (e: Exception) {
            Log.d(TAG, "save audio failed: ${e.javaClass.simpleName}")
            false
        } finally {
            tmp?.delete()
        }
    }

    fun downloadAudio(
        c: Context,
        id: Int,
        connectTimeoutMs: Int = AUDIO_CONNECT_TIMEOUT_MS,
        readTimeoutMs: Int = AUDIO_READ_TIMEOUT_MS,
        attempts: Int = HTTP_ATTEMPTS,
    ): Boolean {
        val res = fetch(
            "/api/medicines/$id/audio",
            connectTimeoutMs = connectTimeoutMs,
            readTimeoutMs = readTimeoutMs,
            attempts = attempts,
        )
        val bytes = res.body
        if (bytes == null || !Wav.isValid(bytes)) {
            Log.d(
                TAG,
                "audio id=$id failed http=${res.code} cookie=${res.cookiePresent} " +
                    "err=${res.error ?: "invalid_wav"} bytes=${bytes?.size ?: 0}",
            )
            return false
        }
        val saved = saveAtomically(audioFile(c, id), bytes)
        Log.d(TAG, "audio id=$id bytes=${bytes.size} saved=$saved")
        return saved
    }

    /** Make sure the voice WAV exists; at alarm time fetch it quickly if it is missing. */
    fun ensureAudio(c: Context, id: Int): Boolean {
        if (isVoiceReady(c, id)) return true
        audioFile(c, id).delete()
        return downloadAudio(
            c,
            id,
            connectTimeoutMs = ALARM_CONNECT_TIMEOUT_MS,
            readTimeoutMs = ALARM_READ_TIMEOUT_MS,
            attempts = 1,
        )
    }

    private fun deleteAudioFiles(c: Context) {
        c.filesDir.listFiles()?.forEach { file ->
            val name = file.name
            if (name.startsWith("med_") && (name.endsWith(".wav") || name.endsWith(".tmp"))) {
                file.delete()
            }
        }
    }

    private fun clearCachedData(c: Context) {
        Alarms.clearAll(c)
        deleteAudioFiles(c)
    }

    /** Remove alarms, cached audio and account identity after logout/401. */
    @Synchronized
    fun clearSession(c: Context) {
        clearCachedData(c)
        c.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .edit()
            .remove(KEY_ACCOUNT)
            .apply()
        c.getSystemService(NotificationManager::class.java)?.cancel(AlarmService.NOTIFICATION_ID)
        Log.d(TAG, "session cleared; alarms and audio removed")
    }

    /** Offline keeps cached alarms/audio; 401/403 clears them. */
    @Synchronized
    fun run(c: Context) {
        // A bad reply or full storage must not crash the app.
        try {
            update(c)
        } catch (e: Exception) {
            Log.d(TAG, "sync failed: ${e.javaClass.simpleName}")
        }
    }

    private fun parseAccountKey(body: ByteArray): String? = try {
        val obj = JSONObject(String(body, Charsets.UTF_8))
        val id = obj.optInt("id", 0)
        val email = obj.optString("email", "")
        if (id > 0 && email.isNotBlank()) "$id:${email.lowercase()}" else null
    } catch (_: Exception) {
        null
    }

    private fun update(c: Context) {
        val me = fetch("/api/me")
        if (me.code == 401 || me.code == 403) {
            clearSession(c)
            return
        }
        val accountKey = me.body?.let { parseAccountKey(it) }
        if (me.body == null) {
            Log.d(
                TAG,
                "me failed http=${me.code} cookie=${me.cookiePresent} " +
                    "err=${me.error ?: "none"}",
            )
        }

        val res = fetch("/api/schedule")
        if (res.code == 401 || res.code == 403) {
            clearSession(c)
            return
        }
        val body = res.body
        if (body == null) {
            Log.d(
                TAG,
                "schedule failed http=${res.code} cookie=${res.cookiePresent} " +
                    "err=${res.error ?: "none"}; keeping cached alarms",
            )
            return
        }

        val prefs = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        if (accountKey != null) {
            val previous = prefs.getString(KEY_ACCOUNT, null)
            if (previous != null && previous != accountKey) {
                Log.d(TAG, "account changed; clearing old alarms and audio")
                clearCachedData(c)
            }
            prefs.edit().putString(KEY_ACCOUNT, accountKey).apply()
        }

        val meds = JSONObject(String(body, Charsets.UTF_8)).getJSONArray("medicines")
        val activeIds = mutableSetOf<Int>()
        var readyCount = 0
        var missingCount = 0
        for (i in 0 until meds.length()) {
            val id = meds.getJSONObject(i).getInt("id")
            activeIds.add(id)
            downloadAudio(c, id)
            if (isVoiceReady(c, id)) readyCount++ else missingCount++
        }
        // Drop audio for medicines that are no longer active (or belong to another account).
        c.filesDir.listFiles()?.forEach { file ->
            val name = file.name
            if (name.startsWith("med_") && name.endsWith(".wav")) {
                val id = name.removePrefix("med_").removeSuffix(".wav").toIntOrNull()
                if (id != null && id !in activeIds) file.delete()
            } else if (name.startsWith("med_") && name.endsWith(".tmp")) {
                file.delete()
            }
        }
        Alarms.apply(c, meds)
        Log.d(
            TAG,
            "sync medicines=${meds.length()} audio_ready=$readyCount audio_missing=$missingCount",
        )
    }

    private fun parseDue(raw: String): OffsetDateTime? =
        if (raw.isBlank()) null else try {
            OffsetDateTime.parse(raw)
        } catch (_: Exception) {
            null
        }

    /** True only if the server clearly says today's latest dose is final (taken/not_taken/missed). */
    fun answered(id: Int, attempt: Int = -1): Boolean {
        // First ring: do not delay the reminder for a slow server.
        val res = if (attempt == 0) {
            fetch(
                "/api/today",
                connectTimeoutMs = 4_000,
                readTimeoutMs = 4_000,
                attempts = 1,
            )
        } else {
            fetch(
                "/api/today",
                readTimeoutMs = ANSWER_READ_TIMEOUT_MS,
                attempts = 1,
            )
        }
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
