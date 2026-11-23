package com.quantumflex.sentinel

import java.math.BigInteger
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class SettlementDigestTest {
    private fun hex(b: ByteArray) = SettlementDigest.hex(b)

    @Test fun keccakEmpty() =
        assertEquals("0xc5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470", hex(Keccak256.hash(ByteArray(0))))

    @Test fun keccakAbc() =
        assertEquals("0x4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45", hex(Keccak256.hash("abc".toByteArray())))

    @Test fun keccakMultiBlock() {
        // 200 bytes crosses the 136-byte rate boundary; vector from `cast keccak`.
        val input = ByteArray(200) { (it % 251).toByte() }
        assertEquals(KECCAK_200, hex(Keccak256.hash(input)))
    }

    // Settlement qf-tpm-quorum-arc-001, digest read from settler 0x885c...e561 on Arc testnet
    // with `cast call settlementDigest(...)` on 2026-11-23 (paid in block 73742580).
    private val live = SettlementDigest.Settlement(
        chainId = 5042002,
        settler = "0x885cb5dF9c45f74AeF596f3B160a788dAe35e561",
        blockHash = "0x02be44f63c6cf95d99525e3e7561bf4a7026ce85472c1b5d5779867be1ccf0c7",
        jobId = "qf-tpm-quorum-arc-001",
        recipient = "0x2d7318a69b61bf914b300faedbee1bc8f0f5765a",
        amountUsdc6 = BigInteger.valueOf(10_000),
        correlationBps = BigInteger.valueOf(9258),
        witnessUcbBps = BigInteger.ZERO,
        deadline = 1795473854,
    )

    @Test fun digestMatchesLiveContract() =
        assertEquals("0xf25e6e77d7b236deea213da4357ea7335d6e0f1e7189f0d52d9965a873a319f6", hex(SettlementDigest.digest(live)))

    // witness -42: digest read from the live Arc contract, independent of this code.
    @Test fun negativeWitnessEncodesAsTwosComplement() {
        val d = SettlementDigest.digest(live.copy(witnessUcbBps = BigInteger.valueOf(-42)))
        assertEquals(NEG_WITNESS_DIGEST, hex(d))
    }

    @Test fun validLiveSettlementHasNoProblems() =
        assertTrue(SettlementDigest.problems(live, nowSeconds = live.deadline - 60).isEmpty())

    @Test fun refusesMainnetExpiredAndMalformed() {
        val now = live.deadline - 60
        assertTrue(SettlementDigest.problems(live.copy(chainId = 8453), now).any { "chain" in it })
        assertTrue(SettlementDigest.problems(live, live.deadline + 1).any { "deadline" in it })
        assertTrue(SettlementDigest.problems(live.copy(deadline = now + 2 * 24 * 3600), now).any { "24 h" in it })
        assertTrue(SettlementDigest.problems(live.copy(recipient = "0x1234"), now).any { "recipient" in it })
        assertTrue(SettlementDigest.problems(live.copy(amountUsdc6 = BigInteger.ZERO), now).any { "amount" in it })
    }

    @Test fun derToLowS() {
        val n = SettlementDigest.P256_N
        val r = BigInteger("1234567890abcdef", 16)
        val highS = n.subtract(BigInteger.valueOf(5))
        val raw = SettlementDigest.toLowSRaw(der(r, highS))
        assertEquals(64, raw.size)
        assertEquals(r, BigInteger(1, raw.copyOfRange(0, 32)))
        assertEquals(BigInteger.valueOf(5), BigInteger(1, raw.copyOfRange(32, 64)))
        val lowS = BigInteger.valueOf(7)
        assertArrayEquals(raw.copyOfRange(0, 32), SettlementDigest.toLowSRaw(der(r, lowS)).copyOfRange(0, 32))
        assertEquals(lowS, BigInteger(1, SettlementDigest.toLowSRaw(der(r, lowS)).copyOfRange(32, 64)))
    }

    private fun der(r: BigInteger, s: BigInteger): ByteArray {
        val rb = r.toByteArray(); val sb = s.toByteArray()
        return byteArrayOf(0x30, (4 + rb.size + sb.size).toByte(), 0x02, rb.size.toByte()) + rb +
            byteArrayOf(0x02, sb.size.toByte()) + sb
    }

    companion object {
        const val KECCAK_200 = "0xbfb0aa97863e797943cf7c33bb7e880bb4543f3d2703c0923c6901c2af57b890"
        const val NEG_WITNESS_DIGEST = "0x1e3b758a500317b02b3d0dd2b1fb0ac4f9dbb4712cd3223e40de263f5280404a"
    }
}
