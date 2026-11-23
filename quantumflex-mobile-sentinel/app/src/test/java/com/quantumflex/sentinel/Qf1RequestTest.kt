package com.quantumflex.sentinel

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class Qf1RequestTest {
    // Vector produced by qf-bot's own mcp_layer/qf_bot/device_auth.py canonical_message(),
    // so a drift between the native signer and the server verifier fails here, not in the field.
    private val body =
        """{"node_id":"qfx-pixel","hardware_claim":"Titan-M3","tailscale_ip":"100.108.225.93","entropy_h":0}"""
            .toByteArray(Charsets.UTF_8)

    @Test
    fun canonicalMessageMatchesServerVector() {
        val expected = "QF1\nPOST\n/api/v1/telemetry/beacon\n1795420000\n" +
            "0123456789abcdef0123456789abcdef\n" +
            "e8c9fa06c57158d71b2c06b088b0d63e546f95ce8e75fbd049236880935cda88"
        assertEquals(expected, Qf1Request.canonicalMessage(
            "post", "/api/v1/telemetry/beacon", "1795420000", "0123456789abcdef0123456789abcdef", body))
    }

    @Test
    fun newNonceSatisfiesServerPattern() {
        repeat(50) {
            val n = Qf1Request.newNonce()
            assertTrue(n, Regex("^[A-Za-z0-9_-]{16,128}$").matches(n))
        }
    }

    @Test(expected = IllegalArgumentException::class)
    fun rejectsNonceTheServerWouldRefuse() {
        Qf1Request.canonicalMessage("POST", "/x", "1", "short", body)
    }

    @Test(expected = IllegalArgumentException::class)
    fun rejectsNonNumericTimestamp() {
        Qf1Request.canonicalMessage("POST", "/x", "12a", "0123456789abcdef", body)
    }
}
