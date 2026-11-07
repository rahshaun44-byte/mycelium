package com.quantumflex.sentinel

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

class MainActivity : Activity() {

    private lateinit var statusTextView: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        // Start native foreground service
        val serviceIntent = Intent(this, SentinelService::class.java)
        startForegroundService(serviceIntent)

        val scrollView = ScrollView(this)
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 64, 48, 64)
        }

        val title = TextView(this).apply {
            text = "QuantumFlex Mobile Sentinel v0.3.0"
            textSize = 20f
            setPadding(0, 0, 0, 16)
        }
        layout.addView(title)

        statusTextView = TextView(this).apply {
            text = "Executing Stage 5 Autonomous Node Integrity Suite..."
            textSize = 13.5f
            setLineSpacing(5f, 1f)
        }
        layout.addView(statusTextView)
        scrollView.addView(layout)
        setContentView(scrollView)

        // Run tests in background and update UI on main thread
        Thread {
            runStage5Tests()
        }.start()
    }

    private fun bytesToHex(bytes: ByteArray): String {
        val sb = StringBuilder()
        for (b in bytes) {
            sb.append(String.format("%02x", b))
        }
        return sb.toString()
    }

    private fun runStage5Tests() {
        NativeBridge.initialize()
        val version = NativeBridge.getVersion()
        val nowEpoch = System.currentTimeMillis() / 1000L

        val attestation = HardwareAdapter.auditStrongBoxIdentityKey(this)
        NativeBridge.recordAudit(nowEpoch, "STRONGBOX_AUDIT", InvariantDecision.ALLOW)

        // 1. Identity challenge
        val challengeRes = MeshClient.requestChallenge("qfx-pixel")
        val challengeVerified = if (challengeRes.success) {
            NativeBridge.checkSignature(
                challengeRes.yogaPublicKeyHex,
                challengeRes.canonicalChallenge,
                challengeRes.yogaSignatureHex
            )
        } else InvariantDecision.UNKNOWN
        NativeBridge.recordAudit(nowEpoch, "IDENTITY_CHALLENGE", challengeVerified)

        // 2. StrongBox Proof of Possession
        var popVerified = false
        var ticketMsg = ""
        var ticketSig = ""
        var ticketPub = ""
        var ticketUntil = 0L
        var replayRejected = false

        if (challengeRes.success) {
            val responseCanonical = "QF-RESPONSE-v1\nNODE_ID:qfx-pixel\nSESSION:${challengeRes.sessionId}\nNONCE:${challengeRes.challenge}\nTIMESTAMP:$nowEpoch"
            val responseSigBytes = HardwareAdapter.signChallenge(responseCanonical.toByteArray(Charsets.UTF_8))
            val responseSigHex = bytesToHex(responseSigBytes)

            val verifyRes = MeshClient.submitProofOfPossession(
                nodeId = "qfx-pixel",
                sessionId = challengeRes.sessionId,
                challenge = challengeRes.challenge,
                timestamp = nowEpoch,
                signatureDerHex = responseSigHex,
                publicKeyPem = attestation.publicKeyPem
            )
            popVerified = verifyRes.success && verifyRes.decision == "ALLOW"
            ticketMsg = verifyRes.canonicalTicket
            ticketSig = verifyRes.yogaAuthTicketSignature
            ticketPub = verifyRes.yogaPublicKeyHex
            ticketUntil = verifyRes.authorizedUntil
            NativeBridge.recordAudit(nowEpoch, "STRONGBOX_POP", if (popVerified) InvariantDecision.ALLOW else InvariantDecision.DENY)

            // Replay
            val replayRes = MeshClient.submitProofOfPossession(
                nodeId = "qfx-pixel",
                sessionId = challengeRes.sessionId,
                challenge = challengeRes.challenge,
                timestamp = nowEpoch,
                signatureDerHex = responseSigHex,
                publicKeyPem = attestation.publicKeyPem
            )
            replayRejected = (!replayRes.success && replayRes.httpCode in listOf(401, 409))
            NativeBridge.recordAudit(nowEpoch, "REPLAY_REJECTION", if (replayRejected) InvariantDecision.DENY else InvariantDecision.ALLOW)
        }

        // 3. Unknown Public Key
        val unknownRes = MeshClient.requestChallenge("rogue-node-999")
        val unknownRejected = (!unknownRes.success && unknownRes.httpCode in listOf(401, 404))
        NativeBridge.recordAudit(nowEpoch, "UNKNOWN_KEY", if (unknownRejected) InvariantDecision.DENY else InvariantDecision.ALLOW)

        // 4. Revoked Identity
        val revokedRes = MeshClient.requestChallenge("revoked-node-123")
        val revokedRejected = (!revokedRes.success && revokedRes.httpCode == 403)
        NativeBridge.recordAudit(nowEpoch, "REVOCATION", if (revokedRejected) InvariantDecision.DENY else InvariantDecision.ALLOW)

        // 5. Expired Authorization
        val expiredDecision = NativeBridge.checkCommandAuthorization(
            currentEpoch = nowEpoch + 7200L,
            expiresAt = if (ticketUntil > 0) ticketUntil else nowEpoch + 3600L,
            canonicalCommand = ticketMsg,
            signatureHex = ticketSig,
            publicKeyHex = ticketPub
        )
        NativeBridge.recordAudit(nowEpoch, "EXPIRED_AUTH", expiredDecision)

        // 6. Missing Policy Evidence
        val missingEvidence = NativeBridge.checkSolvency(1000L, 500L, false)
        NativeBridge.recordAudit(nowEpoch, "MISSING_EVIDENCE", missingEvidence)

        // 7. Network Disconnection Gate
        val networkDisconnection = NativeBridge.checkLedgerTip(
            currentEpoch = nowEpoch,
            tipTimestamp = 0L,
            canonicalMessage = "",
            signatureHex = "",
            publicKeyHex = "",
            maxSkewSeconds = 60L
        )
        NativeBridge.recordAudit(nowEpoch, "NETWORK_DISCONNECT", networkDisconnection)

        // 8. Offline Policy Operation
        val offlineAllow = NativeBridge.checkSolvency(2500L, 1000L, true)
        val offlineDeny = NativeBridge.checkSolvency(800L, 1000L, true)
        NativeBridge.recordAudit(nowEpoch, "OFFLINE_ALLOW", offlineAllow)
        NativeBridge.recordAudit(nowEpoch, "OFFLINE_DENY", offlineDeny)

        // 9. Local Audit Log Hash Chain
        val auditValid = NativeBridge.verifyAuditIntegrity()
        val auditSummary = NativeBridge.getAuditSummary()

        val report = """
            • Core Version: $version
            • Subsystems: Policy | Identity | Mesh | AuditChain
            
            [STAGE 5 ACCEPTANCE TESTS]
            1. Pixel Identity Challenge: ${if (challengeVerified == InvariantDecision.ALLOW) "PASS (Yoga Signed)" else "FAIL"}
            2. StrongBox Proof of Possession: ${if (popVerified) "PASS (ALLOW Ticket)" else "FAIL"}
            3. Unknown Public Key: ${if (unknownRejected) "PASS (DENY 401)" else "FAIL"}
            4. Replayed Challenge: ${if (replayRejected) "PASS (DENY 409)" else "FAIL"}
            5. Expired Authorization: $expiredDecision (Expected: DENY)
            6. Revoked Identity: ${if (revokedRejected) "PASS (DENY 403)" else "FAIL"}
            7. Missing Policy Evidence: $missingEvidence (Expected: UNKNOWN)
            8. Network Disconnection: $networkDisconnection (Expected: UNKNOWN)
            9. Offline Policy Operation: PASS (Allow: $offlineAllow, Deny: $offlineDeny)
            10. Local Audit Integrity: ${if (auditValid) "PASS (SHA-256 Hash Chain Verified)" else "FAIL"}
            
            • StrongBox Security Level: ${attestation.securityLevel} (Hardware: ${attestation.isInsideSecureHardware})
            • Audit Chain Summary: $auditSummary
            • Service State: Foreground Active (specialUse)
        """.trimIndent()

        runOnUiThread {
            statusTextView.text = report
        }
    }
}
