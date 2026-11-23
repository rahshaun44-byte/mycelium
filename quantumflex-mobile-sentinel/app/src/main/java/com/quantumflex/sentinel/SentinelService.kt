package com.quantumflex.sentinel

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.SystemClock
import android.util.Log

class SentinelService : Service() {

    companion object {
        const val TAG = "QuantumFlexSentinel"
        const val CHANNEL = "qflex_sentinel"
        const val NOTIFICATION_ID = 1001
        const val ACTION_ENERGY_BENCHMARK = "com.quantumflex.sentinel.ACTION_ENERGY_BENCHMARK"
    }

    override fun onCreate() {
        super.onCreate()
        Log.i(TAG, "Initializing SentinelService (Phase 6.1 Hardened Edition)...")

        createNotificationChannel()

        val notification = Notification.Builder(this, CHANNEL)
            .setContentTitle("QuantumFlex Edge Sentinel")
            .setContentText("Durable audit & authorization hardening active")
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

        // Telemetry beacon from the service, not the WebView: it must run while the cockpit
        // is off screen, which is most of the time.
        NativeBeacon.start(this)

        Thread {
            // Real state check first: records only if the operator key changed or
            // vanished since the last observation. Routine starts add nothing.
            SecurityEventRecorder.observeOperatorKey(this)
            // Install / re-verify registered models in private storage before anything
            // can load one. Never loads from staging; failures are production events.
            val models = AppModels.storage(this).installAll()
            Log.i(TAG, "[MODELS] ${models.entries.joinToString { "${it.key}=${it.value}" }}")
            // Backend benchmark: only on an operator request written into private storage
            // (adb run-as), never from an intent. Runs before the startup suite so nothing
            // else competes for CPU/GPU/NPU during measurement.
            val benchRequest = java.io.File(filesDir, BackendBenchmark.REQUEST_FILE)
            if (benchRequest.exists() && benchRequest.delete()) {
                BackendBenchmark.runSuite(this)
            }
            runPhase61HardeningSuite()
        }.start()
    }

    private fun bytesToHex(bytes: ByteArray): String {
        val sb = StringBuilder()
        for (b in bytes) {
            sb.append(String.format("%02x", b))
        }
        return sb.toString()
    }

    private fun runPhase61HardeningSuite() {
        Log.i(TAG, "==================================================")
        Log.i(TAG, "BEGIN PHASE 6.1: DURABLE AUDIT & SECURITY HARDENING")
        Log.i(TAG, "==================================================")

        // Self-test events go to the diagnostic ledger; the production audit
        // ledger is read-only here and is the only one ever checkpointed.
        val ledger = DurableAuditLedger.getDiagnosticInstance(this)
        val productionLedger = DurableAuditLedger.getInstance(this)
        val startEpoch = System.currentTimeMillis() / 1000L
        val monotonicStart = SystemClock.elapsedRealtime()

        // 1. Startup Integrity Verification of the production and diagnostic ledgers
        val productionReport = productionLedger.verifyIntegrity()
        Log.i(TAG, "[TEST 6.1.0] Production Ledger Integrity: valid=${productionReport.valid}, events=${productionReport.count}, head=${productionReport.headHash.take(16)}..., failureReason=${productionReport.failureReason}")
        val initialReport = ledger.verifyIntegrity()
        Log.i(TAG, "[TEST 6.1.1] Startup Ledger Integrity: valid=${initialReport.valid}, prior_events=${initialReport.count}, head=${initialReport.headHash.take(16)}...")

        // 2. Append Batch of Events to SQLite WAL Ledger
        val batchSize = 100
        for (i in 1..batchSize) {
            ledger.appendEvent(
                timestamp = startEpoch,
                eventType = "LIFECYCLE_TICK_$i",
                decision = if (i % 2 == 0) InvariantDecision.ALLOW else InvariantDecision.DENY
            )
        }
        val postBatchReport = ledger.verifyIntegrity()
        Log.i(TAG, "[TEST 6.1.2] 100 Append Batch: valid=${postBatchReport.valid}, total_count=${postBatchReport.count}, head=${postBatchReport.headHash.take(16)}...")

        // 3. Concurrent Writers Test (2 threads writing 50 events concurrently)
        val thread1 = Thread {
            for (i in 1..50) {
                ledger.appendEvent(startEpoch, "CONCURRENT_WRITER_A_$i", InvariantDecision.ALLOW)
            }
        }
        val thread2 = Thread {
            for (i in 1..50) {
                ledger.appendEvent(startEpoch, "CONCURRENT_WRITER_B_$i", InvariantDecision.UNKNOWN)
            }
        }
        thread1.start()
        thread2.start()
        thread1.join()
        thread2.join()

        val postConcurrentReport = ledger.verifyIntegrity()
        Log.i(TAG, "[TEST 6.1.3] Concurrent Writers Test: valid=${postConcurrentReport.valid}, count_after_concurrent=${postConcurrentReport.count}, failureReason=${postConcurrentReport.failureReason}")

        // 4. StrongBox Challenge-Response & Bound Ticket Authorization
        val attestation = HardwareAdapter.auditStrongBoxIdentityKey(this)
        val challengeRes = MeshClient.requestChallenge("qfx-pixel")

        if (challengeRes.success) {
            val responseCanonical = "QF-RESPONSE-v1\nNODE_ID:qfx-pixel\nSESSION:${challengeRes.sessionId}\nNONCE:${challengeRes.challenge}\nTIMESTAMP:$startEpoch"
            val responseSig = bytesToHex(HardwareAdapter.signChallenge(responseCanonical.toByteArray(Charsets.UTF_8)))

            val verifyRes = MeshClient.submitProofOfPossession(
                nodeId = "qfx-pixel",
                sessionId = challengeRes.sessionId,
                challenge = challengeRes.challenge,
                timestamp = startEpoch,
                signatureDerHex = responseSig,
                publicKeyPem = attestation.publicKeyPem
            )

            if (verifyRes.success) {
                val elapsedMs = SystemClock.elapsedRealtime() - monotonicStart
                val maxAllowedMs = 60000L // 60 seconds monotonic window

                // Canonical bound ticket representation
                val boundTicketCanonical = "QF-BOUND-TICKET-v1\nNODE_ID:qfx-pixel\nSESSION:${verifyRes.sessionId}\nOP:INFERENCE:PROPOSE\nISSUED:$startEpoch\nEXPIRES:${verifyRes.authorizedUntil}"
                
                // Yoga signature over bound ticket (verified using Yoga public key)
                // Test 4A: Valid Bound Ticket (ALLOW)
                // We use checkCommandAuthorization with Yoga's signature on canonical ticket
                val validAuth = NativeBridge.checkCommandAuthorization(
                    currentEpoch = startEpoch,
                    expiresAt = verifyRes.authorizedUntil,
                    canonicalCommand = verifyRes.canonicalTicket,
                    signatureHex = verifyRes.yogaAuthTicketSignature,
                    publicKeyHex = verifyRes.yogaPublicKeyHex
                )
                ledger.appendEvent(startEpoch, "BOUND_TICKET_VALIDATION", validAuth)
                Log.i(TAG, "[TEST 6.1.4] Valid Ticket Authorization: $validAuth (Expected: ALLOW)")

                // Test 4B: Replay Rejection
                val replayRes = MeshClient.submitProofOfPossession(
                    nodeId = "qfx-pixel",
                    sessionId = challengeRes.sessionId,
                    challenge = challengeRes.challenge,
                    timestamp = startEpoch,
                    signatureDerHex = responseSig,
                    publicKeyPem = attestation.publicKeyPem
                )
                val replayBlocked = (!replayRes.success && replayRes.httpCode in listOf(401, 409))
                ledger.appendEvent(startEpoch, "REPLAY_PREVENTION_CHECK", if (replayBlocked) InvariantDecision.DENY else InvariantDecision.ALLOW)
                Log.i(TAG, "[TEST 6.1.5] Replay Rejection Check: ${if (replayBlocked) "PASS (DENY ${replayRes.httpCode})" else "FAIL"}")

                // Test 4C: Monotonic Clock Timeout Gate
                val monotonicExpiredAuth = NativeBridge.checkBoundTicket(
                    expectedNodeId = "qfx-pixel",
                    expectedSessionId = verifyRes.sessionId,
                    expectedOp = "INFERENCE:PROPOSE",
                    canonicalTicket = boundTicketCanonical,
                    issuedEpoch = startEpoch,
                    expiresEpoch = verifyRes.authorizedUntil,
                    currentEpoch = startEpoch,
                    elapsedMs = 70000L, // Exceeds 60000L monotonic max duration
                    maxDurationMs = maxAllowedMs,
                    signatureHex = verifyRes.yogaAuthTicketSignature,
                    publicKeyHex = verifyRes.yogaPublicKeyHex
                )
                ledger.appendEvent(startEpoch, "MONOTONIC_TIMEOUT_CHECK", monotonicExpiredAuth)
                Log.i(TAG, "[TEST 6.1.6] Monotonic Clock Deadline Gate: $monotonicExpiredAuth (Expected: DENY)")

                // Test 4D: Operation Mismatch Gate (Target op mismatch)
                val opMismatchAuth = NativeBridge.checkBoundTicket(
                    expectedNodeId = "qfx-pixel",
                    expectedSessionId = verifyRes.sessionId,
                    expectedOp = "ROOT_DATABASE_DROP", // Wrong operation!
                    canonicalTicket = boundTicketCanonical,
                    issuedEpoch = startEpoch,
                    expiresEpoch = verifyRes.authorizedUntil,
                    currentEpoch = startEpoch,
                    elapsedMs = elapsedMs,
                    maxDurationMs = maxAllowedMs,
                    signatureHex = verifyRes.yogaAuthTicketSignature,
                    publicKeyHex = verifyRes.yogaPublicKeyHex
                )
                ledger.appendEvent(startEpoch, "OP_MISMATCH_CHECK", opMismatchAuth)
                Log.i(TAG, "[TEST 6.1.7] Operation-Binding Mismatch Gate: $opMismatchAuth (Expected: DENY)")

                // Test 4E: Node Identity Mismatch Gate
                val nodeMismatchAuth = NativeBridge.checkBoundTicket(
                    expectedNodeId = "rogue-device-beta", // Wrong node!
                    expectedSessionId = verifyRes.sessionId,
                    expectedOp = "INFERENCE:PROPOSE",
                    canonicalTicket = boundTicketCanonical,
                    issuedEpoch = startEpoch,
                    expiresEpoch = verifyRes.authorizedUntil,
                    currentEpoch = startEpoch,
                    elapsedMs = elapsedMs,
                    maxDurationMs = maxAllowedMs,
                    signatureHex = verifyRes.yogaAuthTicketSignature,
                    publicKeyHex = verifyRes.yogaPublicKeyHex
                )
                ledger.appendEvent(startEpoch, "NODE_MISMATCH_CHECK", nodeMismatchAuth)
                Log.i(TAG, "[TEST 6.1.8] Node-Binding Mismatch Gate: $nodeMismatchAuth (Expected: DENY)")
            }
        }

        // 5. Final Audit Chain Verification for Phase 6.1
        val finalReport = ledger.verifyIntegrity()
        Log.i(TAG, "[TEST 6.1.9] Final Ledger Verification: valid=${finalReport.valid}, total_events=${finalReport.count}, head=${finalReport.headHash.take(16)}...")
        Log.i(TAG, "==================================================")
        Log.i(TAG, "PHASE 6.1 AUDIT & SECURITY HARDENING COMPLETE")
        Log.i(TAG, "==================================================")

        // 6. Execute Phase 6.2 QuantumFlex Intelligence Assurance (QIAL) Suite
        QuantumFlexIntelligenceAssurance.runAssuranceVerificationSuite(this)

        // No padding toward the witness's sequence. If the local ledger is
        // shorter than what the witness last recorded, that is a rollback, and
        // the witness's 409 ROLLBACK DETECTED is the correct outcome. Synthetic
        // ALLOW events appended to clear that check would be fabricated evidence.

        // 7. Execute Stage 6.4 QuantumFlex External Trust Anchoring (QETA)
        Log.i(TAG, "==================================================")
        Log.i(TAG, "BEGIN STAGE 6.4: EXTERNAL TRUST ANCHORING (QETA)")
        Log.i(TAG, "==================================================")
        val checkpoint = productionLedger.createSignedCheckpoint("pixel-11-pro")
        if (checkpoint != null) {
            Log.i(TAG, "[QETA] Created signed checkpoint: seq=${checkpoint.sequence}, head=${checkpoint.headHash.take(16)}...")
            val dispatchRes = MeshClient.dispatchAuditCheckpoint(
                nodeId = checkpoint.nodeId,
                sequence = checkpoint.sequence,
                timestamp = checkpoint.timestamp,
                headHash = checkpoint.headHash,
                signatureDerHex = checkpoint.signatureDerHex
            )
            Log.i(TAG, "[QETA] Checkpoint Dispatch Result: status=${dispatchRes.status}, http=${dispatchRes.httpCode}, decision=${dispatchRes.decision}, witness_ts=${dispatchRes.witnessTimestamp}")
            SecurityEventRecorder.recordWitnessDispatch(this, dispatchRes)

            val verifyRes = MeshClient.verifyAuditCheckpointWithWitness(
                nodeId = "pixel-11-pro",
                sequence = checkpoint.sequence,
                headHash = checkpoint.headHash
            )
            Log.i(TAG, "[QETA] Witness Verification Result: status=${verifyRes.status}, valid=${verifyRes.isValid}, decision=${verifyRes.decision}, reason=${verifyRes.reason}")
            SecurityEventRecorder.recordWitnessVerify(this, verifyRes, checkpoint.sequence)
        } else {
            Log.w(TAG, "[QETA] No audit records present to checkpoint")
        }
        Log.i(TAG, "==================================================")
        Log.i(TAG, "STAGE 6.4 EXTERNAL TRUST ANCHORING COMPLETE")
        Log.i(TAG, "==================================================")
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        Log.i(TAG, "SentinelService active (START_STICKY)")
        if (intent?.action == ACTION_ENERGY_BENCHMARK) {
            val backendStr = intent.getStringExtra("backend") ?: "CPU"
            val iterations = intent.getIntExtra("iterations", 500)
            Log.i(TAG, "Received ACTION_ENERGY_BENCHMARK: backend=$backendStr, iterations=$iterations")
            Thread {
                val target = if (backendStr.equals("NPU", ignoreCase = true)) TargetBackend.NPU else TargetBackend.CPU
                QuantumFlexIntelligenceAssurance.runEnergyBenchmark(this, target, iterations)
            }.start()
        }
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
        NativeBeacon.stop()
        NativeBridge.shutdown()
        super.onDestroy()
    }
}
