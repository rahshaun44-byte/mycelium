package com.quantumflex.sentinel

import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

data class WorkstationStatus(
    val online: Boolean,
    val rawJson: String,
    val apiNode: String,
    val athenaStatus: String,
    val invariantGateStatus: String
)

data class SignedLedgerTip(
    val success: Boolean,
    val timestamp: Long,
    val tipId: Long,
    val prevHash: String,
    val currentHash: String,
    val canonicalMessage: String,
    val signatureHex: String,
    val publicKeyHex: String,
    val rawJson: String
)

object MeshClient {
    private const val YOGA_HOST = "http://100.72.3.123:8080"
    private const val UNREACHABLE_HOST = "http://100.72.3.254:8080"

    fun queryWorkstationHealth(timeoutMs: Int = 3000): WorkstationStatus {
        return try {
            val url = URL("$YOGA_HOST/status")
            val conn = (url.openConnection() as HttpURLConnection).apply {
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                requestMethod = "GET"
            }
            if (conn.responseCode == 200) {
                val text = conn.inputStream.bufferedReader().use { it.readText() }
                val json = JSONObject(text)
                val nodes = json.optJSONObject("nodes")
                val athena = nodes?.optJSONObject("athena")?.optString("status") ?: "UNKNOWN"
                val inv = nodes?.optJSONObject("invariant_gate")?.optString("status") ?: "UNKNOWN"
                WorkstationStatus(
                    online = true,
                    rawJson = text,
                    apiNode = json.optString("api_node", "UNKNOWN"),
                    athenaStatus = athena,
                    invariantGateStatus = inv
                )
            } else {
                WorkstationStatus(false, "HTTP ${conn.responseCode}", "ERROR", "ERROR", "ERROR")
            }
        } catch (e: Exception) {
            WorkstationStatus(false, "EXCEPTION: ${e.message}", "UNREACHABLE", "UNREACHABLE", "UNREACHABLE")
        }
    }

    fun fetchLedgerTip(timeoutMs: Int = 3000): SignedLedgerTip {
        return try {
            val url = URL("$YOGA_HOST/api/v1/ledger/tip")
            val conn = (url.openConnection() as HttpURLConnection).apply {
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                requestMethod = "GET"
            }
            if (conn.responseCode == 200) {
                val text = conn.inputStream.bufferedReader().use { it.readText() }
                val json = JSONObject(text)
                val tip = json.getJSONObject("ledger_tip")
                SignedLedgerTip(
                    success = true,
                    timestamp = json.getLong("timestamp"),
                    tipId = tip.getLong("id"),
                    prevHash = tip.getString("prev_hash"),
                    currentHash = tip.getString("current_hash"),
                    canonicalMessage = json.getString("canonical_message"),
                    signatureHex = json.getString("signature_hex"),
                    publicKeyHex = json.getString("public_key_hex"),
                    rawJson = text
                )
            } else {
                SignedLedgerTip(false, 0, 0, "", "", "", "", "", "HTTP ${conn.responseCode}")
            }
        } catch (e: Exception) {
            SignedLedgerTip(false, 0, 0, "", "", "", "", "", "EXCEPTION: ${e.message}")
        }
    }

    fun probeUnreachableWorkstation(timeoutMs: Int = 1000): Boolean {
        return try {
            val url = URL("$UNREACHABLE_HOST/status")
            val conn = (url.openConnection() as HttpURLConnection).apply {
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
            }
            conn.responseCode == 200
        } catch (e: Exception) {
            false
        }
    }
}
