package com.smriti.app

/** Pure WAV shape validation used before saving or playing cached reminder audio. */
object Wav {
    const val MIN_BYTES = 44

    fun hasHeader(bytes: ByteArray): Boolean {
        if (bytes.size < 12) return false
        return bytes[0] == 0x52.toByte() && // R
            bytes[1] == 0x49.toByte() && // I
            bytes[2] == 0x46.toByte() && // F
            bytes[3] == 0x46.toByte() && // F
            bytes[8] == 0x57.toByte() && // W
            bytes[9] == 0x41.toByte() && // A
            bytes[10] == 0x56.toByte() && // V
            bytes[11] == 0x45.toByte() // E
    }

    fun readUInt32LE(bytes: ByteArray, offset: Int): Long =
        (bytes[offset].toLong() and 0xFF) or
            ((bytes[offset + 1].toLong() and 0xFF) shl 8) or
            ((bytes[offset + 2].toLong() and 0xFF) shl 16) or
            ((bytes[offset + 3].toLong() and 0xFF) shl 24)

    fun hasValidShape(head: ByteArray, totalLength: Long): Boolean {
        if (!hasHeader(head)) return false
        val declaredLength = readUInt32LE(head, 4) + 8L
        return declaredLength >= MIN_BYTES && declaredLength <= totalLength
    }

    fun isValid(bytes: ByteArray): Boolean =
        bytes.size >= MIN_BYTES && hasValidShape(bytes, bytes.size.toLong())
}
