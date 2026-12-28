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
