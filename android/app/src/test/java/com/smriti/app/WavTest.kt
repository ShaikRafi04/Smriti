package com.smriti.app

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class WavTest {
    private fun validWav(size: Int = Wav.MIN_BYTES): ByteArray {
        val bytes = ByteArray(size)
        bytes[0] = 'R'.code.toByte()
        bytes[1] = 'I'.code.toByte()
        bytes[2] = 'F'.code.toByte()
        bytes[3] = 'F'.code.toByte()
        val riffSize = Wav.MIN_BYTES - 8
        bytes[4] = riffSize.toByte()
        bytes[5] = 0
        bytes[6] = 0
        bytes[7] = 0
        bytes[8] = 'W'.code.toByte()
        bytes[9] = 'A'.code.toByte()
        bytes[10] = 'V'.code.toByte()
        bytes[11] = 'E'.code.toByte()
        return bytes
    }

    @Test
    fun validMinimalWavPasses() {
        assertTrue(Wav.hasHeader(validWav()))
        assertTrue(Wav.isValid(validWav()))
    }

    @Test
    fun truncatedOrWrongHeaderFails() {
        assertFalse(Wav.isValid(validWav(43)))
        assertFalse(Wav.hasHeader(validWav().copyOf(11)))
        val bad = validWav()
        bad[0] = 'X'.code.toByte()
        assertFalse(Wav.isValid(bad))
    }

    @Test
    fun declaredLengthMustMatchAvailableBytes() {
        val tooLong = validWav(64)
        tooLong[4] = 100
        assertFalse(Wav.isValid(tooLong))
        assertFalse(Wav.hasValidShape(validWav(), 43))
    }
}
