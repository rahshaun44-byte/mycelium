package com.quantumflex.sentinel

enum class InvariantDecision(val code: Int) {
    ALLOW(1),
    DENY(2),
    UNKNOWN(3);

    companion object {
        fun fromCode(code: Int): InvariantDecision = when (code) {
            1 -> ALLOW
            2 -> DENY
            else -> UNKNOWN
        }
    }
}

object NativeBridge {

    init {
        System.loadLibrary("qflex_edge")
    }

    external fun initialize(): Boolean

    external fun getVersion(): String

    external fun evaluateSolvency(
        resources: Long,
        obligations: Long,
        measurementValid: Boolean
    ): Int

    fun checkSolvency(
        resources: Long,
        obligations: Long,
        measurementValid: Boolean = true
    ): InvariantDecision {
        val code = evaluateSolvency(resources, obligations, measurementValid)
        return InvariantDecision.fromCode(code)
    }

    external fun verifySignature(
        publicKeyHex: String,
        message: String,
        signatureHex: String
    ): Int

    fun checkSignature(
        publicKeyHex: String,
        message: String,
        signatureHex: String
    ): InvariantDecision {
        val code = verifySignature(publicKeyHex, message, signatureHex)
        return InvariantDecision.fromCode(code)
    }

    external fun verifyLedgerTip(
        currentEpoch: Long,
        tipTimestamp: Long,
        canonicalMessage: String,
        signatureHex: String,
        publicKeyHex: String,
        maxSkewSeconds: Long
    ): Int

    fun checkLedgerTip(
        currentEpoch: Long,
        tipTimestamp: Long,
        canonicalMessage: String,
        signatureHex: String,
        publicKeyHex: String,
        maxSkewSeconds: Long = 60L
    ): InvariantDecision {
        val code = verifyLedgerTip(
            currentEpoch,
            tipTimestamp,
            canonicalMessage,
            signatureHex,
            publicKeyHex,
            maxSkewSeconds
        )
        return InvariantDecision.fromCode(code)
    }

    external fun verifyCommandAuthorization(
        currentEpoch: Long,
        expiresAt: Long,
        canonicalCommand: String,
        signatureHex: String,
        publicKeyHex: String
    ): Int

    fun checkCommandAuthorization(
        currentEpoch: Long,
        expiresAt: Long,
        canonicalCommand: String,
        signatureHex: String,
        publicKeyHex: String
    ): InvariantDecision {
        val code = verifyCommandAuthorization(
            currentEpoch,
            expiresAt,
            canonicalCommand,
            signatureHex,
            publicKeyHex
        )
        return InvariantDecision.fromCode(code)
    }

    external fun verifyBoundTicket(
        expectedNodeId: String,
        expectedSessionId: String,
        expectedOp: String,
        canonicalTicket: String,
        issuedEpoch: Long,
        expiresEpoch: Long,
        currentEpoch: Long,
        elapsedMs: Long,
        maxDurationMs: Long,
        signatureHex: String,
        publicKeyHex: String
    ): Int

    fun checkBoundTicket(
        expectedNodeId: String,
        expectedSessionId: String,
        expectedOp: String,
        canonicalTicket: String,
        issuedEpoch: Long,
        expiresEpoch: Long,
        currentEpoch: Long,
        elapsedMs: Long,
        maxDurationMs: Long,
        signatureHex: String,
        publicKeyHex: String
    ): InvariantDecision {
        val code = verifyBoundTicket(
            expectedNodeId,
            expectedSessionId,
            expectedOp,
            canonicalTicket,
            issuedEpoch,
            expiresEpoch,
            currentEpoch,
            elapsedMs,
            maxDurationMs,
            signatureHex,
            publicKeyHex
        )
        return InvariantDecision.fromCode(code)
    }

    external fun computeAuditHash(
        prevHash: String,
        sequence: Long,
        timestamp: Long,
        eventType: String,
        decisionCode: Int
    ): String

    external fun verifyAuditEntry(
        prevHash: String,
        sequence: Long,
        timestamp: Long,
        eventType: String,
        decisionCode: Int,
        currentHash: String
    ): Boolean

    external fun recordAuditEvent(
        timestamp: Long,
        eventType: String,
        decisionCode: Int
    ): String

    fun recordAudit(
        timestamp: Long,
        eventType: String,
        decision: InvariantDecision
    ): String {
        return recordAuditEvent(timestamp, eventType, decision.code)
    }

    external fun verifyAuditIntegrity(): Boolean

    external fun getAuditSummary(): String

    external fun shutdown()
}
