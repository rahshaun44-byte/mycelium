package com.quantumflex.sentinel

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.util.Log

class SentinelService : Service() {

    companion object {
        const val TAG = "QuantumFlexSentinel"
        const val CHANNEL = "qflex_sentinel"
        const val NOTIFICATION_ID = 1001
    }

    override fun onCreate() {
        super.onCreate()
        Log.i(TAG, "Initializing SentinelService (Autonomous Node Integrity v0.3.0)...")

        createNotificationChannel()

        val notification = Notification.Builder(this, CHANNEL)
            .setContentTitle("QuantumFlex Edge Sentinel")
            .setContentText("Autonomous node integrity operational [Proof-of-Possession | Audit Chain]")
            .setSmallIcon(android.R.drawable.ic_lock_lock)
            .setOngoing(true)
            .build()

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(
                NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
            )
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }

        NativeBridge.initialize()
        val version = NativeBridge.getVersion()
        Log.i(TAG, "NativeBridge Initialized: $version")

        // Run Stage 5 Acceptance Tests asynchronously in background
        Thread {
            runStage5AcceptanceSuite()
        }.start()
    }

    private fun bytesToHex(bytes: ByteArray): String {
        val sb = StringBuilder()
        for (b in bytes) {
            sb.append(String.format("%02x", b))
        }
        return sb.toString()
    }

    private fun runStage5AcceptanceSuite() {
        Log.i(TAG, "==================================================")
        Log.i(TAG, "BEGIN STAGE 5 AUTONOMOUS NODE INTEGRITY SUITE")
        Log.i(TAG, "==================================================")

        val nowEpoch = System.currentTimeMillis() / 1000L

        // 1. StrongBox Key Attestation Audit
        val attestation = HardwareAdapter.auditStrongBoxIdentityKey(this)
        NativeBridge.recordAudit(nowEpoch, "STRONGBOX_AUDIT", InvariantDecision.ALLOW)
        Log.i(TAG, "[TEST 1] StrongBox Attestation: Level=${attestation.securityLevel}, Hardware=${attestation.isInsideSecureHardware}")

        // 2. Pixel Identity Challenge (Bidirectional Trust)
        val challengeRes = MeshClient.requestChallenge("qfx-pixel")
        val challengeVerifiedByPixel = if (challengeRes.success) {
            NativeBridge.checkSignature(
                challengeRes.yogaPublicKeyHex,
                challengeRes.canonicalChallenge,
                challengeRes.yogaSignatureHex
            )
        } else InvariantDecision.UNKNOWN
        NativeBridge.recordAudit(nowEpoch, "IDENTITY_CHALLENGE", challengeVerifiedByPixel)
        Log.i(TAG, "[TEST 2] Pixel Identity Challenge: ${if (challengeVerifiedByPixel == InvariantDecision.ALLOW) "PASS" else "FAIL"}")

        // 3. StrongBox Proof of Possession (Server-Side Admission)
        var popVerified = false
        var ticketSession = ""
        var ticketMsg = ""
        var ticketSig = ""
        var ticketPub = ""
        var ticketUntil = 0L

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
            ticketSession = verifyRes.sessionId
            ticketMsg = verifyRes.canonicalTicket
            ticketSig = verifyRes.yogaAuthTicketSignature
            ticketPub = verifyRes.yogaPublicKeyHex
            ticketUntil = verifyRes.authorizedUntil
            NativeBridge.recordAudit(nowEpoch, "STRONGBOX_PROOF_OF_POSSESSION", if (popVerified) InvariantDecision.ALLOW else InvariantDecision.DENY)
            Log.i(TAG, "[TEST 3] StrongBox Proof of Possession: ${if (popVerified) "PASS (ALLOW Ticket Issued)" else "FAIL"}")

            // 4. Replayed Challenge Rejection (DENY)
            val replayRes = MeshClient.submitProofOfPossession(
                nodeId = "qfx-pixel",
                sessionId = challengeRes.sessionId,
                challenge = challengeRes.challenge,
                timestamp = nowEpoch,
                signatureDerHex = responseSigHex,
                publicKeyPem = attestation.publicKeyPem
            )
            val replayRejected = (!replayRes.success && replayRes.httpCode in listOf(401, 409))
            NativeBridge.recordAudit(nowEpoch, "REPLAY_REJECTION", if (replayRejected) InvariantDecision.DENY else InvariantDecision.ALLOW)
            Log.i(TAG, "[TEST 4] Replayed Challenge Rejection: ${if (replayRejected) "PASS (DENY ${replayRes.httpCode})" else "FAIL"}")
        }

        // 5. Unknown Public Key Rejection (DENY)
        val unknownRes = MeshClient.requestChallenge("rogue-node-999")
        val unknownRejected = (!unknownRes.success && unknownRes.httpCode in listOf(401, 404))
        NativeBridge.recordAudit(nowEpoch, "UNKNOWN_KEY_REJECTION", if (unknownRejected) InvariantDecision.DENY else InvariantDecision.ALLOW)
        Log.i(TAG, "[TEST 5] Unknown Public Key: ${if (unknownRejected) "PASS (DENY 401 Unauthorized)" else "FAIL"}")

        // 6. Revoked Identity Rejection (DENY)
        val revokedRes = MeshClient.requestChallenge("revoked-node-123")
        val revokedRejected = (!revokedRes.success && revokedRes.httpCode == 403)
        NativeBridge.recordAudit(nowEpoch, "REVOCATION_REJECTION", if (revokedRejected) InvariantDecision.DENY else InvariantDecision.ALLOW)
        Log.i(TAG, "[TEST 6] Revoked Identity: ${if (revokedRejected) "PASS (DENY 403 Forbidden)" else "FAIL"}")

        // 7. Expired Authorization Rejection (DENY)
        val expiredDecision = NativeBridge.checkCommandAuthorization(
            currentEpoch = nowEpoch + 7200L, // 2 hours in the future (past ticket expiration)
            expiresAt = if (ticketUntil > 0) ticketUntil else nowEpoch + 3600L,
            canonicalCommand = ticketMsg,
            signatureHex = ticketSig,
            publicKeyHex = ticketPub
        )
        NativeBridge.recordAudit(nowEpoch, "EXPIRED_AUTH_CHECK", expiredDecision)
        Log.i(TAG, "[TEST 7] Expired Authorization: $expiredDecision (Expected: DENY)")

        // 8. Missing Policy Evidence Gate (UNKNOWN)
        val missingEvidence = NativeBridge.checkSolvency(1000L, 500L, false)
        NativeBridge.recordAudit(nowEpoch, "MISSING_EVIDENCE_GATE", missingEvidence)
        Log.i(TAG, "[TEST 8] Missing Policy Evidence: $missingEvidence (Expected: UNKNOWN)")

        // 9. Network Disconnection Gate (UNKNOWN)
        val networkDisconnection = NativeBridge.checkLedgerTip(
            currentEpoch = nowEpoch,
            tipTimestamp = 0L,
            canonicalMessage = "",
            signatureHex = "",
            publicKeyHex = "",
            maxSkewSeconds = 60L
        )
        NativeBridge.recordAudit(nowEpoch, "NETWORK_DISCONNECTION_GATE", networkDisconnection)
        Log.i(TAG, "[TEST 9] Network Disconnection Gate: $networkDisconnection (Expected: UNKNOWN)")

        // 10. Offline Policy Operation (Deterministic Solvency Invariant)
        val offlineAllow = NativeBridge.checkSolvency(2500L, 1000L, true)
        val offlineDeny = NativeBridge.checkSolvency(800L, 1000L, true)
        NativeBridge.recordAudit(nowEpoch, "OFFLINE_SOLVENCY_ALLOW", offlineAllow)
        NativeBridge.recordAudit(nowEpoch, "OFFLINE_SOLVENCY_DENY", offlineDeny)
        Log.i(TAG, "[TEST 10] Offline Policy Operation: Allow=$offlineAllow, Deny=$offlineDeny")

        // 11. Local Audit Log Hash Chain Integrity
        val auditValid = NativeBridge.verifyAuditIntegrity()
        val auditSummary = NativeBridge.getAuditSummary()
        Log.i(TAG, "[TEST 11] Local Audit Integrity: ${if (auditValid) "PASS (Cryptographic SHA-256 Hash Chain Verified)" else "FAIL"} ($auditSummary)")

        Log.i(TAG, "==================================================")
        Log.i(TAG, "STAGE 5 AUTONOMOUS NODE INTEGRITY SUITE COMPLETE")
        Log.i(TAG, "==================================================")
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        Log.i(TAG, "SentinelService active (START_STICKY)")
        return START_STICKY
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun createNotificationChannel() {
        val channel = NotificationChannel(
            CHANNEL,
            "QuantumFlex Sentinel",
            NotificationManager.IMPORTANCE_LOW
        ).apply {
            description = "QuantumFlex Sovereign Invariant & Edge Sentinel"
        }

        getSystemService(NotificationManager::class.java)?.createNotificationChannel(channel)
    }

    override fun onDestroy() {
        Log.i(TAG, "Shutting down SentinelService...")
        NativeBridge.shutdown()
        super.onDestroy()
    }
}
