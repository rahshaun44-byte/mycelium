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

data class AuthChallengeResponse(
    val success: Boolean,
    val httpCode: Int,
    val nodeId: String,
    val sessionId: String,
    val challenge: String,
    val expiresAt: Long,
    val canonicalChallenge: String,
    val yogaSignatureHex: String,
    val yogaPublicKeyHex: String,
    val errorDetail: String
)

data class AuthVerifyResponse(
    val success: Boolean,
    val httpCode: Int,
    val decision: String,
    val sessionId: String,
    val proofOfPossession: String,
    val authorizedUntil: Long,
    val canonicalTicket: String,
    val yogaAuthTicketSignature: String,
    val yogaPublicKeyHex: String,
    val errorDetail: String
)

data class CheckpointDispatchResult(
    val success: Boolean,
    val httpCode: Int,
    val status: String,
    val decision: String,
    val sequence: Long,
    val headHash: String,
    val witnessTimestamp: Long,
    val witnessSignatureHex: String,
    val errorDetail: String
)

data class CheckpointVerifyResult(
    val status: String,
    val isValid: Boolean,
    val decision: String,
    val reason: String,
    val witnessSequence: Long,
    val witnessHeadHash: String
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

    fun requestChallenge(nodeId: String, timeoutMs: Int = 3000): AuthChallengeResponse {
        return try {
            val url = URL("$YOGA_HOST/api/v1/auth/challenge")
            val conn = (url.openConnection() as HttpURLConnection).apply {
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                requestMethod = "POST"
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
            }
            val reqBody = JSONObject().put("node_id", nodeId).toString()
            conn.outputStream.use { it.write(reqBody.toByteArray()) }

            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader()?.use { it.readText() } ?: ""

            if (code in 200..299) {
                val json = JSONObject(text)
                AuthChallengeResponse(
                    success = true,
                    httpCode = code,
                    nodeId = json.optString("node_id"),
                    sessionId = json.optString("session_id"),
                    challenge = json.optString("challenge"),
                    expiresAt = json.optLong("expires_at"),
                    canonicalChallenge = json.optString("canonical_challenge"),
                    yogaSignatureHex = json.optString("yoga_signature_hex"),
                    yogaPublicKeyHex = json.optString("yoga_public_key_hex"),
                    errorDetail = ""
                )
            } else {
                val err = try { JSONObject(text).optString("detail", text) } catch (_: Exception) { text }
                AuthChallengeResponse(false, code, nodeId, "", "", 0L, "", "", "", err)
            }
        } catch (e: Exception) {
            AuthChallengeResponse(false, -1, nodeId, "", "", 0L, "", "", "", e.message ?: "Network error")
        }
    }

    fun submitProofOfPossession(
        nodeId: String,
        sessionId: String,
        challenge: String,
        timestamp: Long,
        signatureDerHex: String,
        publicKeyPem: String,
        timeoutMs: Int = 3000
    ): AuthVerifyResponse {
        return try {
            val url = URL("$YOGA_HOST/api/v1/auth/verify")
            val conn = (url.openConnection() as HttpURLConnection).apply {
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                requestMethod = "POST"
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
            }
            val reqBody = JSONObject().apply {
                put("node_id", nodeId)
                put("session_id", sessionId)
                put("challenge", challenge)
                put("timestamp", timestamp)
                put("signature_der_hex", signatureDerHex)
                if (publicKeyPem.isNotEmpty()) {
                    put("public_key_pem", publicKeyPem)
                }
            }.toString()
            conn.outputStream.use { it.write(reqBody.toByteArray()) }

            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader()?.use { it.readText() } ?: ""

            if (code in 200..299) {
                val json = JSONObject(text)
                AuthVerifyResponse(
                    success = true,
                    httpCode = code,
                    decision = json.optString("decision", "ALLOW"),
                    sessionId = json.optString("session_id"),
                    proofOfPossession = json.optString("proof_of_possession"),
                    authorizedUntil = json.optLong("authorized_until"),
                    canonicalTicket = json.optString("canonical_ticket"),
                    yogaAuthTicketSignature = json.optString("yoga_auth_ticket_signature"),
                    yogaPublicKeyHex = json.optString("yoga_public_key_hex"),
                    errorDetail = ""
                )
            } else {
                val err = try { JSONObject(text).optString("detail", text) } catch (_: Exception) { text }
                AuthVerifyResponse(false, code, "DENY", sessionId, "", 0L, "", "", "", err)
            }
        } catch (e: Exception) {
            AuthVerifyResponse(false, -1, "DENY", sessionId, "", 0L, "", "", "", e.message ?: "Network error")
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

    /**
     * QETA: Dispatches a StrongBox-signed checkpoint to Yoga 7 witness.
     */
    fun dispatchAuditCheckpoint(
        nodeId: String,
        sequence: Long,
        timestamp: Long,
        headHash: String,
        signatureDerHex: String,
        timeoutMs: Int = 3000
    ): CheckpointDispatchResult {
        return try {
            val url = URL("$YOGA_HOST/api/v1/audit/checkpoint")
            val conn = (url.openConnection() as HttpURLConnection).apply {
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                requestMethod = "POST"
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
            }
            val body = JSONObject().apply {
                put("node_id", nodeId)
                put("sequence", sequence)
                put("timestamp", timestamp)
                put("head_hash", headHash)
                put("signature_der_hex", signatureDerHex)
            }
            conn.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader()?.use { it.readText() } ?: ""

            if (code in 200..299) {
                val json = JSONObject(text)
                CheckpointDispatchResult(
                    success = true,
                    httpCode = code,
                    status = json.optString("status", "ACCEPTED"),
                    decision = json.optString("decision", "ALLOW"),
                    sequence = json.optLong("sequence", sequence),
                    headHash = json.optString("head_hash", headHash),
                    witnessTimestamp = json.optLong("witness_timestamp", 0L),
                    witnessSignatureHex = json.optString("witness_signature_hex", ""),
                    errorDetail = ""
                )
            } else {
                val err = try { JSONObject(text).optString("detail", text) } catch (_: Exception) { text }
                CheckpointDispatchResult(
                    success = false,
                    httpCode = code,
                    status = if (code == 409) "CONFLICT" else "ERROR",
                    decision = "DENY",
                    sequence = sequence,
                    headHash = headHash,
                    witnessTimestamp = 0L,
                    witnessSignatureHex = "",
                    errorDetail = err
                )
            }
        } catch (e: Exception) {
            CheckpointDispatchResult(
                success = false,
                httpCode = -1,
                status = "NETWORK_ERROR",
                decision = "DENY",
                sequence = sequence,
                headHash = headHash,
                witnessTimestamp = 0L,
                witnessSignatureHex = "",
                errorDetail = e.message ?: "Network error"
            )
        }
    }

    /**
     * QETA: Queries Yoga 7 witness to verify local sequence and head hash against witnessed state.
     * Enforces rollback and fork detection.
     */
    fun verifyAuditCheckpointWithWitness(
        nodeId: String,
        sequence: Long,
        headHash: String,
        timeoutMs: Int = 3000
    ): CheckpointVerifyResult {
        return try {
            val url = URL("$YOGA_HOST/api/v1/audit/checkpoint/verify")
            val conn = (url.openConnection() as HttpURLConnection).apply {
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                requestMethod = "POST"
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
            }
            val body = JSONObject().apply {
                put("node_id", nodeId)
                put("sequence", sequence)
                put("head_hash", headHash)
            }
            conn.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader()?.use { it.readText() } ?: ""

            val json = JSONObject(text)
            CheckpointVerifyResult(
                status = json.optString("status", "ERROR"),
                isValid = json.optBoolean("is_valid", false),
                decision = json.optString("decision", "UNKNOWN"),
                reason = json.optString("reason", ""),
                witnessSequence = json.optLong("witness_sequence", 0L),
                witnessHeadHash = json.optString("witness_head_hash", "")
            )
        } catch (e: Exception) {
            CheckpointVerifyResult(
                status = "OFFLINE",
                isValid = false,
                decision = "UNKNOWN",
                reason = "Witness unreachable: ${e.message}",
                witnessSequence = 0L,
                witnessHeadHash = ""
            )
        }
    }
}
