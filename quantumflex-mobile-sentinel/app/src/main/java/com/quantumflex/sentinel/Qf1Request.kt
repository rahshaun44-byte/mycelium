package com.quantumflex.sentinel

import java.security.MessageDigest
import java.security.SecureRandom

/**
 * QF1 request signing format, shared with the cockpit (assets/cockpit/app.js qfSignedHeaders)
 * and verified by qf-bot (mcp_layer/qf_bot/device_auth.py canonical_message):
 *
 *   "QF1\n<METHOD>\n<path+query>\n<unix seconds>\n<nonce>\n<sha256 hex of body bytes>"
 *
 * Pure JVM code so it is unit-tested against a vector computed by the server's implementation.
 */
object Qf1Request {
    private val NONCE_RE = Regex("^[A-Za-z0-9_-]{16,128}$")
    private val rng = SecureRandom()

    fun sha256Hex(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

    fun canonicalMessage(method: String, pathAndQuery: String, timestamp: String, nonce: String, body: ByteArray): String {
        require(timestamp.all { it.isDigit() } && timestamp.isNotEmpty()) { "timestamp must be unix seconds" }
        require(NONCE_RE.matches(nonce)) { "nonce must match [A-Za-z0-9_-]{16,128}" }
        return listOf("QF1", method.uppercase(), pathAndQuery, timestamp, nonce, sha256Hex(body)).joinToString("\n")
    }

    /** 32 hex chars from SecureRandom, the same shape as the cockpit's randomUUID without dashes. */
    fun newNonce(): String {
        val b = ByteArray(16)
        rng.nextBytes(b)
        return b.joinToString("") { "%02x".format(it) }
    }
}
