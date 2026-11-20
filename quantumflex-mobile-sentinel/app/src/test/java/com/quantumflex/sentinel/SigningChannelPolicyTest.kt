package com.quantumflex.sentinel

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SigningChannelPolicyTest {

    private val trusted = SigningChannelPolicy.TRUSTED_ORIGIN
    private val qf1 = listOf(
        "QF1", "GET", "/api/device/role", "1795204114",
        "0123456789abcdef0123456789abcdef",
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    ).joinToString("\n")

    private fun eval(raw: String?, origin: String? = trusted, main: Boolean = true) =
        SigningChannelPolicy.evaluate(raw, origin, main)

    private fun reason(d: SigningChannelPolicy.Decision) = (d as SigningChannelPolicy.Decision.Reject).reason

    @Test fun trustedMainFrameSignIsAccepted() {
        val d = eval("QFK1 r1_1 sign\n$qf1")
        assertEquals(SigningChannelPolicy.Request.Sign("r1_1", qf1), (d as SigningChannelPolicy.Decision.Accept).request)
    }

    @Test fun statusIsAccepted() {
        assertTrue(eval("QFK1 r2 status") is SigningChannelPolicy.Decision.Accept)
    }

    // ---- origin binding ----

    @Test fun otherOriginsAreRejectedBeforeParsing() {
        for (o in listOf("https://localhost:8443", "http://localhost", "https://evil.example",
                         "https://100.72.3.123", "null", "", "https://localhost.evil.example")) {
            val d = eval("QFK1 r1 sign\n$qf1", origin = o)
            assertEquals(o, "origin", reason(d))
            assertNull("no id echoed to an untrusted origin", (d as SigningChannelPolicy.Decision.Reject).id)
        }
    }

    @Test fun missingOriginIsRejected() {
        assertEquals("origin", reason(eval("QFK1 r1 sign\n$qf1", origin = null)))
    }

    @Test fun subframeIsRejectedEvenFromTrustedOrigin() {
        assertEquals("subframe", reason(eval("QFK1 r1 sign\n$qf1", main = false)))
    }

    // ---- not a general signing oracle ----

    @Test fun arbitraryPayloadIsNotSigned() {
        for (p in listOf("hello", "QF1", qf1 + "\nextra", qf1.replace("GET", "TRACE"),
                         qf1.replace("/api/device/role", "api/device/role"),
                         qf1.replace("0123456789abcdef0123456789abcdef", "short"),
                         qf1.replace("1795204114", "soon"),
                         qf1.replace("/api/device/role", "/a b"))) {
            val d = eval("QFK1 r9 sign\n$p")
            assertEquals(p, "not_qf1", reason(d))
            assertEquals("r9", (d as SigningChannelPolicy.Decision.Reject).id)
        }
    }

    // ---- framing ----

    @Test fun malformedFramingIsRejected() {
        for (raw in listOf(null, "", "sign", "QFK2 r1 sign\n$qf1", "QFK1 r1\n$qf1", "QFK1 bad!id sign\n$qf1",
                           "QFK1 r1 sign extra\n$qf1", "QFK1 r1 status\npayload")) {
            val d = eval(raw)
            assertTrue("$raw -> $d", d is SigningChannelPolicy.Decision.Reject)
        }
    }

    @Test fun oversizedRequestIsRejected() {
        assertEquals("malformed", reason(eval("QFK1 r1 sign\n" + "x".repeat(SigningChannelPolicy.MAX_REQUEST_CHARS))))
    }

    @Test fun unknownOperationIsRejected() {
        assertEquals("unknown_op", reason(eval("QFK1 r1 enroll\n")))
    }
}
