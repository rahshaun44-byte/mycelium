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
        Log.i(TAG, "Initializing SentinelService (Mesh Edition v0.2.0)...")

        createNotificationChannel()

        val notification = Notification.Builder(this, CHANNEL)
            .setContentTitle("QuantumFlex Edge Sentinel")
            .setContentText("Mesh engine operational [Subsystems: Policy, Identity, Mesh]")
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

        // Run Stage 4 Acceptance Tests asynchronously in background
        Thread {
            runStage4MeshSuite()
        }.start()
    }

    private fun runStage4MeshSuite() {
        Log.i(TAG, "==================================================")
        Log.i(TAG, "BEGIN STAGE 4 SECURE MESH ACCEPTANCE SUITE")
        Log.i(TAG, "==================================================")

        // 1. StrongBox Hardware Key Attestation
        val attestation = HardwareAdapter.auditStrongBoxIdentityKey(this)
        Log.i(TAG, "[TEST 1] StrongBox Attestation: securityLevel=${attestation.securityLevel}, isInsideSecureHardware=${attestation.isInsideSecureHardware}, selfTest=${attestation.selfTestSignatureVerified}")

        // 2. Pixel-to-Yoga Connectivity & Workstation Health
        val health = MeshClient.queryWorkstationHealth()
        Log.i(TAG, "[TEST 2] Workstation Health Query: reachable=${health.online}, api_node=${health.apiNode}, athena=${health.athenaStatus}, invariant_gate=${health.invariantGateStatus}")

        // 3. Ledger-Tip Synchronization
        val tip = MeshClient.fetchLedgerTip()
        Log.i(TAG, "[TEST 3] Ledger-Tip Sync: success=${tip.success}, tip_id=${tip.tipId}, current_hash=${tip.currentHash.take(16)}..., timestamp=${tip.timestamp}")

        if (tip.success) {
            val nowEpoch = System.currentTimeMillis() / 1000L

            // 4. Cryptographic Signature Verification (Yoga Ed25519)
            val sigDecision = NativeBridge.checkSignature(
                tip.publicKeyHex,
                tip.canonicalMessage,
                tip.signatureHex
            )
            Log.i(TAG, "[TEST 4] Signature Verification: $sigDecision (Expected: ALLOW)")

            // 5. Full Freshness & Ledger Tip Verification Gate
            val tipDecision = NativeBridge.checkLedgerTip(
                currentEpoch = nowEpoch,
                tipTimestamp = tip.timestamp,
                canonicalMessage = tip.canonicalMessage,
                signatureHex = tip.signatureHex,
                publicKeyHex = tip.publicKeyHex,
                maxSkewSeconds = 60L
            )
            Log.i(TAG, "[TEST 5] Ledger-Tip Freshness & Signature Gate: $tipDecision (Expected: ALLOW)")

            // 6. Tampered Signature Injection (DENY)
            val tamperedSig = if (tip.signatureHex.length >= 2) {
                val firstByte = tip.signatureHex.take(2).toInt(16)
                val flipped = (firstByte xor 0xFF).toString(16).padStart(2, '0')
                flipped + tip.signatureHex.drop(2)
            } else "00"
            val tamperedDecision = NativeBridge.checkSignature(
                tip.publicKeyHex,
                tip.canonicalMessage,
                tamperedSig
            )
            Log.i(TAG, "[TEST 6] Tampered Signature Injection: $tamperedDecision (Expected: DENY)")

            // 7. Stale Telemetry Injection (> 60s skew -> UNKNOWN)
            val staleEpoch = nowEpoch + 120L // 120s in the future
            val staleDecision = NativeBridge.checkLedgerTip(
                currentEpoch = staleEpoch,
                tipTimestamp = tip.timestamp,
                canonicalMessage = tip.canonicalMessage,
                signatureHex = tip.signatureHex,
                publicKeyHex = tip.publicKeyHex,
                maxSkewSeconds = 60L
            )
            Log.i(TAG, "[TEST 7] Stale Telemetry Injection (> 60s skew): $staleDecision (Expected: UNKNOWN)")
        }

        // 8. Missing / Unreachable Workstation Gate
        val unreachableDecision = NativeBridge.checkLedgerTip(
            currentEpoch = System.currentTimeMillis() / 1000L,
            tipTimestamp = 0L,
            canonicalMessage = "",
            signatureHex = "",
            publicKeyHex = "",
            maxSkewSeconds = 60L
        )
        Log.i(TAG, "[TEST 8] Missing Workstation Response: $unreachableDecision (Expected: UNKNOWN)")

        // 9. Independent Solvency Policy Gate (R >= O)
        val solvencyAllow = NativeBridge.checkSolvency(1000L, 500L, true)
        val solvencyDeny = NativeBridge.checkSolvency(500L, 1000L, true)
        val solvencyUnknown = NativeBridge.checkSolvency(1000L, 500L, false)
        Log.i(TAG, "[TEST 9] Independent Solvency: allow=$solvencyAllow, deny=$solvencyDeny, invalid=$solvencyUnknown")

        Log.i(TAG, "==================================================")
        Log.i(TAG, "STAGE 4 SECURE MESH ACCEPTANCE SUITE FINISHED")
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
