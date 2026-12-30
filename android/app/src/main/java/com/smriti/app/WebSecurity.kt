package com.smriti.app

import java.net.URI
import java.net.URISyntaxException

/** Pure URL/origin checks for the WebView shell. */
object WebSecurity {
    private fun originOf(rawUrl: String?): String? {
        if (rawUrl.isNullOrBlank()) return null
        return try {
            val uri = URI(rawUrl.trim())
            val scheme = uri.scheme?.lowercase() ?: return null
            if (scheme != "https") return null
            val host = uri.host?.lowercase() ?: return null
            if (host.isBlank()) return null
            val port = when {
                uri.port != -1 -> uri.port
                else -> 443
            }
            "$scheme://$host:$port"
        } catch (_: URISyntaxException) {
            null
        } catch (_: IllegalArgumentException) {
            null
        }
    }

    fun isSameOrigin(candidateUrl: String?, baseUrl: String): Boolean {
        val candidate = originOf(candidateUrl) ?: return false
        val base = originOf(baseUrl) ?: return false
        return candidate == base
    }
}
