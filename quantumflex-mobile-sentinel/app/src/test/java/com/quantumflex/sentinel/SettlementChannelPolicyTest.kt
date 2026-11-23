package com.quantumflex.sentinel

import java.math.BigInteger
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class SettlementChannelPolicyTest {
    private val trusted = SigningChannelPolicy.TRUSTED_ORIGIN

    private val fields = listOf(
        "chainId=5042002",
        "settler=0x885cb5dF9c45f74AeF596f3B160a788dAe35e561",
        "blockHash=0x02be44f63c6cf95d99525e3e7561bf4a7026ce85472c1b5d5779867be1ccf0c7",
        "jobId=qf-tpm-quorum-arc-001",
        "recipient=0x2d7318a69b61bf914b300faedbee1bc8f0f5765a",
        "amountUSDC=10000",
        "correlationBps=9258",
        "witnessUcbBps=0",
        "deadline=1795473854",
    )

    private fun msg(lines: List<String>) = "QFK1 req-1 settle\n" + lines.joinToString("\n")

    @Test fun validSettlementParsesAndMatchesLiveDigest() {
        val d = SigningChannelPolicy.evaluate(msg(fields), trusted, true)
        assertTrue(d is SigningChannelPolicy.Decision.Accept)
        val s = ((d as SigningChannelPolicy.Decision.Accept).request as SigningChannelPolicy.Request.Settle).settlement
        assertEquals(BigInteger.valueOf(10_000), s.amountUsdc6)
        assertEquals("0.01", s.amountDisplay())
        assertEquals("0xf25e6e77d7b236deea213da4357ea7335d6e0f1e7189f0d52d9965a873a319f6",
            SettlementDigest.hex(SettlementDigest.digest(s)))
    }

    @Test fun untrustedOriginNeverReachesParser() {
        val d = SigningChannelPolicy.evaluate(msg(fields), "https://evil.example", true)
        assertEquals(SigningChannelPolicy.Decision.Reject("origin", null), d)
    }

    @Test fun subframeIsRejected() {
        val d = SigningChannelPolicy.evaluate(msg(fields), trusted, false)
        assertEquals(SigningChannelPolicy.Decision.Reject("subframe", null), d)
    }

    private fun rejected(lines: List<String>) {
        assertEquals(SigningChannelPolicy.Decision.Reject("not_settlement", "req-1"),
            SigningChannelPolicy.evaluate(msg(lines), trusted, true))
    }

    @Test fun missingFieldIsRejected() = rejected(fields.dropLast(1))

    @Test fun extraLineIsRejected() = rejected(fields + "note=hi")

    @Test fun reorderedFieldsAreRejected() = rejected(listOf(fields[1], fields[0]) + fields.drop(2))

    @Test fun nonDecimalAmountIsRejected() =
        rejected(fields.map { if (it.startsWith("amountUSDC=")) "amountUSDC=0x2710" else it })

    @Test fun rawDigestCannotBeSubmittedAsSettlement() =
        rejected(listOf("digest=0xf25e6e77d7b236deea213da4357ea7335d6e0f1e7189f0d52d9965a873a319f6"))
}
