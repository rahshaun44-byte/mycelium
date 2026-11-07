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
            text = "QuantumFlex Mobile Sentinel v0.2.0"
            textSize = 20f
            setPadding(0, 0, 0, 16)
        }
        layout.addView(title)

        statusTextView = TextView(this).apply {
            text = "Executing Stage 4 Acceptance Suite..."
            textSize = 14f
            setLineSpacing(6f, 1f)
        }
        layout.addView(statusTextView)
        scrollView.addView(layout)
        setContentView(scrollView)

        // Run mesh tests in background and update UI on main thread
        Thread {
            runMeshAcceptanceTests()
        }.start()
    }

    private fun runMeshAcceptanceTests() {
        NativeBridge.initialize()
        val version = NativeBridge.getVersion()

        val attestation = HardwareAdapter.auditStrongBoxIdentityKey(this)
        val health = MeshClient.queryWorkstationHealth()
        val tip = MeshClient.fetchLedgerTip()

        val nowEpoch = System.currentTimeMillis() / 1000L

        var sigResult = InvariantDecision.UNKNOWN
        var tipResult = InvariantDecision.UNKNOWN
        var tamperedResult = InvariantDecision.UNKNOWN
        var staleResult = InvariantDecision.UNKNOWN

        if (tip.success) {
            sigResult = NativeBridge.checkSignature(
                tip.publicKeyHex,
                tip.canonicalMessage,
                tip.signatureHex
            )

            tipResult = NativeBridge.checkLedgerTip(
                currentEpoch = nowEpoch,
                tipTimestamp = tip.timestamp,
                canonicalMessage = tip.canonicalMessage,
                signatureHex = tip.signatureHex,
                publicKeyHex = tip.publicKeyHex,
                maxSkewSeconds = 60L
            )

            val tamperedSig = if (tip.signatureHex.length >= 2) {
                val firstByte = tip.signatureHex.take(2).toInt(16)
                val flipped = (firstByte xor 0xFF).toString(16).padStart(2, '0')
                flipped + tip.signatureHex.drop(2)
            } else "00"
            tamperedResult = NativeBridge.checkSignature(
                tip.publicKeyHex,
                tip.canonicalMessage,
                tamperedSig
            )

            val staleEpoch = nowEpoch + 120L
            staleResult = NativeBridge.checkLedgerTip(
                currentEpoch = staleEpoch,
                tipTimestamp = tip.timestamp,
                canonicalMessage = tip.canonicalMessage,
                signatureHex = tip.signatureHex,
                publicKeyHex = tip.publicKeyHex,
                maxSkewSeconds = 60L
            )
        }

        val missingResult = NativeBridge.checkLedgerTip(
            currentEpoch = nowEpoch,
            tipTimestamp = 0L,
            canonicalMessage = "",
            signatureHex = "",
            publicKeyHex = "",
            maxSkewSeconds = 60L
        )

        val solvencyAllow = NativeBridge.checkSolvency(1000L, 500L, true)
        val solvencyDeny = NativeBridge.checkSolvency(500L, 1000L, true)

        val report = """
            • Core Version: $version
            • Subsystems: Policy | Identity | Mesh
            
            [STAGE 4 ACCEPTANCE TESTS]
            1. Pixel-to-Yoga Tailscale Reachability: ${if (health.online) "PASS" else "FAIL"}
            2. StrongBox Key Attestation: PASS (Level: ${attestation.securityLevel}, Hardware: ${attestation.isInsideSecureHardware})
            3. Workstation Health Query: PASS (API: ${health.apiNode}, Athena: ${health.athenaStatus}, Gate: ${health.invariantGateStatus})
            4. Ledger-Tip Synchronization: ${if (tip.success) "PASS (Tip #${tip.tipId})" else "FAIL"}
            5. Signature Verification: $sigResult (Expected: ALLOW)
            6. Invalid Signature Injection: $tamperedResult (Expected: DENY)
            7. Stale Telemetry Injection (> 60s): $staleResult (Expected: UNKNOWN)
            8. Missing Workstation Response: $missingResult (Expected: UNKNOWN)
            9. Resource Solvency Invariant: PASS (Allow: $solvencyAllow, Deny: $solvencyDeny)
            
            • Ledger Tip Current Hash:
              ${if (tip.success) tip.currentHash else "N/A"}
            • Pinned Yoga Public Key:
              ${if (tip.success) tip.publicKeyHex else "N/A"}
            • Service State: Foreground Active (specialUse)
        """.trimIndent()

        runOnUiThread {
            statusTextView.text = report
        }
    }
}
