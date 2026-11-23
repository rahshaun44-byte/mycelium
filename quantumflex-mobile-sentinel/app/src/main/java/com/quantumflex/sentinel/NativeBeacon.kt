package com.quantumflex.sentinel

import android.content.Context
import android.os.PowerManager
import android.util.Log
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.TimeUnit

/**
 * Telemetry beacon sent from the always-running [SentinelService].
 *
 * It used to run as a setInterval in the cockpit WebView, which Android pauses whenever the
 * cockpit is not on screen, so the server saw the Pixel as stale most of the day. The service
 * already holds a foreground notification and a Doze exemption; this sends from there.
 *
 * Same request the cockpit sent (QF1-signed POST, verified by qf-bot device_auth.py) and the
 * same audit rule as MainActivity.signOperatorMessage: the signature leaves the device only
 * after its use is on the production ledger. Health is what the server accepted
 * (/api/v1/telemetry/beacon/status), never what this class dispatched.
 */
object NativeBeacon {
    private const val TAG = "QFNativeBeacon"
    const val INTERVAL_SECONDS = 30L
    private const val HOST = "https://quant-yoga-7-2-in-1-14akp10.tailad5805.ts.net"
    const val PATH = "/api/v1/telemetry/beacon"
    private const val DEVICE_ID = "pixel-11-pro"
    private const val WAKE_TIMEOUT_MS = 20_000L

    private const val BODY =
        """{"node_id":"qfx-pixel","hardware_claim":"Titan-M3","tailscale_ip":"100.108.225.93","entropy_h":0}"""

    @Volatile private var scheduler: ScheduledExecutorService? = null
    @Volatile var lastResult: String = "not started"
        private set

    @Synchronized
    fun start(context: Context) {
        if (scheduler != null) return
        val app = context.applicationContext
        scheduler = Executors.newSingleThreadScheduledExecutor { r -> Thread(r, "qf-native-beacon") }.also {
            it.scheduleWithFixedDelay({ emitSafely(app) }, 5, INTERVAL_SECONDS, TimeUnit.SECONDS)
        }
        Log.i(TAG, "native beacon started (every ${INTERVAL_SECONDS}s)")
    }

    @Synchronized
    fun stop() {
        scheduler?.shutdownNow()
        scheduler = null
    }

    private fun emitSafely(context: Context) {
        // A partial wake lock per send keeps the CPU up for signing + one HTTPS round trip;
        // it is time-bounded so a hung request cannot hold the device awake.
        val wl = (context.getSystemService(Context.POWER_SERVICE) as PowerManager)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "QuantumFlex:beacon")
        try {
            wl.acquire(WAKE_TIMEOUT_MS)
            lastResult = emit(context)
        } catch (t: Throwable) {
            // Never let one failure kill the scheduler.
            lastResult = "error: ${t.javaClass.simpleName}: ${t.message}"
        } finally {
            if (wl.isHeld) wl.release()
        }
        if (!lastResult.startsWith("202")) Log.w(TAG, "beacon: $lastResult")
    }

    private fun emit(context: Context): String {
        if (!HardwareAdapter.isKeyEnrolled()) {
            SecurityEventRecorder.recordUntrusted(context, SecurityEventRecorder.OPERATOR_KEY_SIGN_NOT_ENROLLED,
                InvariantDecision.DENY, "src" to "native_beacon")
            return "skipped: operator key not enrolled"
        }
        val body = BODY.toByteArray(Charsets.UTF_8)
        val timestamp = (System.currentTimeMillis() / 1000L).toString()
        val nonce = Qf1Request.newNonce()
        val message = Qf1Request.canonicalMessage("POST", PATH, timestamp, nonce, body)
        val msgDigest = SecurityEventRecorder.digest16(message)

        val signature = try {
            HardwareAdapter.signMessageBase64(message)
        } catch (e: Exception) {
            SecurityEventRecorder.recordUntrusted(context, SecurityEventRecorder.OPERATOR_KEY_SIGN_FAILED,
                InvariantDecision.DENY, "msg" to msgDigest, "src" to "native_beacon")
            return "signing failed: ${e.message}"
        }
        // Fail closed, as for every operator-key signature.
        if (!SecurityEventRecorder.record(context, SecurityEventRecorder.OPERATOR_KEY_SIGN,
                InvariantDecision.ALLOW, "msg" to msgDigest, "src" to "native_beacon")) {
            return "audit ledger unavailable; signature withheld"
        }

        val conn = URL(HOST + PATH).openConnection() as HttpURLConnection
        return try {
            conn.requestMethod = "POST"
            conn.connectTimeout = 5_000
            conn.readTimeout = 5_000
            conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json")
            conn.setRequestProperty("X-QF-Device", DEVICE_ID)
            conn.setRequestProperty("X-QF-Timestamp", timestamp)
            conn.setRequestProperty("X-QF-Nonce", nonce)
            conn.setRequestProperty("X-QF-Signature", signature)
            conn.outputStream.use { it.write(body) }
            val code = conn.responseCode
            if (code == 202) "202 accepted" else {
                val detail = (conn.errorStream ?: conn.inputStream)?.bufferedReader()?.use { it.readText() }?.take(200)
                "HTTP $code ${detail ?: ""}".trim()
            }
        } finally {
            conn.disconnect()
        }
    }
}
