package com.quantumflex.sentinel

/**
 * Keccak-256 as used by Ethereum (original Keccak padding 0x01, not SHA3-256's 0x06).
 * Android's JCA has no Keccak; this avoids pulling a full crypto provider into the APK
 * for one hash. Pinned to published vectors in SettlementDigestTest.
 * Pure JVM.
 */
object Keccak256 {
    private const val RATE = 136 // bytes, for a 256-bit output

    private val RC = longArrayOf(
        0x0000000000000001L, 0x0000000000008082L, -0x7fffffffffff7f76L, -0x7fffffff7fff8000L,
        0x000000000000808bL, 0x0000000080000001L, -0x7fffffff7fff7f7fL, -0x7fffffffffff7ff7L,
        0x000000000000008aL, 0x0000000000000088L, 0x0000000080008009L, 0x000000008000000aL,
        0x000000008000808bL, -0x7fffffffffffff75L, -0x7fffffffffff7f77L, -0x7fffffffffff7ffdL,
        -0x7fffffffffff7ffeL, -0x7fffffffffffff80L, 0x000000000000800aL, -0x7fffffff7ffffff6L,
        -0x7fffffff7fff7f7fL, -0x7fffffffffff7f80L, 0x0000000080000001L, -0x7fffffff7fff7ff8L,
    )
    private val ROT = intArrayOf(
        0, 1, 62, 28, 27, 36, 44, 6, 55, 20, 3, 10, 43, 25, 39, 41, 45, 15, 21, 8, 18, 2, 61, 56, 14,
    )

    fun hash(input: ByteArray): ByteArray {
        val state = LongArray(25)
        val padded = pad(input)
        var off = 0
        while (off < padded.size) {
            for (i in 0 until RATE / 8) state[i] = state[i] xor leLong(padded, off + 8 * i)
            permute(state)
            off += RATE
        }
        val out = ByteArray(32)
        for (i in 0 until 4) for (b in 0 until 8) out[8 * i + b] = (state[i] ushr (8 * b)).toByte()
        return out
    }

    private fun pad(input: ByteArray): ByteArray {
        val len = (input.size / RATE + 1) * RATE
        val p = input.copyOf(len)
        p[input.size] = (p[input.size].toInt() xor 0x01).toByte()
        p[len - 1] = (p[len - 1].toInt() xor 0x80).toByte()
        return p
    }

    private fun leLong(b: ByteArray, o: Int): Long {
        var v = 0L
        for (i in 7 downTo 0) v = (v shl 8) or (b[o + i].toLong() and 0xff)
        return v
    }

    private fun permute(a: LongArray) {
        val c = LongArray(5)
        val b = LongArray(25)
        for (round in 0 until 24) {
            for (x in 0 until 5) c[x] = a[x] xor a[x + 5] xor a[x + 10] xor a[x + 15] xor a[x + 20]
            for (x in 0 until 5) {
                val d = c[(x + 4) % 5] xor java.lang.Long.rotateLeft(c[(x + 1) % 5], 1)
                for (y in 0 until 25 step 5) a[y + x] = a[y + x] xor d
            }
            for (x in 0 until 5) for (y in 0 until 5) {
                val i = x + 5 * y
                b[y + 5 * ((2 * x + 3 * y) % 5)] = java.lang.Long.rotateLeft(a[i], ROT[i])
            }
            for (x in 0 until 5) for (y in 0 until 5) {
                val i = x + 5 * y
                a[i] = b[i] xor (b[(x + 1) % 5 + 5 * y].inv() and b[(x + 2) % 5 + 5 * y])
            }
            a[0] = a[0] xor RC[round]
        }
    }
}
