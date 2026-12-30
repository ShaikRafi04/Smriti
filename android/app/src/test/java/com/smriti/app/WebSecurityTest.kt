package com.smriti.app

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class WebSecurityTest {
    private val base = "https://smriti.example.com"

    @Test
    fun sameOriginAllowsBaseHostAndPaths() {
        assertTrue(WebSecurity.isSameOrigin("$base/elder?auto=1", base))
        assertTrue(WebSecurity.isSameOrigin("https://SMRITI.example.com:443/login", base))
        assertTrue(WebSecurity.isSameOrigin("$base/privacy#note", base))
    }

    @Test
    fun sameOriginRejectsOtherHostsSchemesAndPorts() {
        assertFalse(WebSecurity.isSameOrigin("http://smriti.example.com/elder", base))
        assertFalse(WebSecurity.isSameOrigin("https://evil.example.com/elder", base))
        assertFalse(WebSecurity.isSameOrigin("https://smriti.example.com.evil.com/", base))
        assertFalse(WebSecurity.isSameOrigin("https://smriti.example.com:8443/", base))
        assertFalse(WebSecurity.isSameOrigin("https://sub.smriti.example.com/", base))
    }

    @Test
    fun sameOriginRejectsMalformedAndEmptyUrls() {
        assertFalse(WebSecurity.isSameOrigin(null, base))
        assertFalse(WebSecurity.isSameOrigin("", base))
        assertFalse(WebSecurity.isSameOrigin("javascript:alert(1)", base))
        assertFalse(WebSecurity.isSameOrigin("not a url", base))
        assertFalse(WebSecurity.isSameOrigin(base, "not a url"))
    }

    @Test
    fun explicitNonDefaultPortsMustMatch() {
        val local = "https://smriti.example.com:8443"
        assertTrue(WebSecurity.isSameOrigin("https://smriti.example.com:8443/elder", local))
        assertFalse(WebSecurity.isSameOrigin("https://smriti.example.com/elder", local))
    }
}
