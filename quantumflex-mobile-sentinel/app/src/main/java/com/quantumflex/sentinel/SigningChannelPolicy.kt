package com.quantumflex.sentinel

/**
 * Decides whether a message arriving on the operator-key channel may be served.
 *
 * The channel is registered with androidx.webkit addWebMessageListener for exactly
 * [TRUSTED_ORIGIN], so the browser engine itself reports each message's real source
 * origin and frame. This policy re-checks both (defence in depth), and only allows the
 * key to sign the one message shape the cockpit produces: a QF1 request digest. The key
 * is not a general-purpose signing oracle for whatever script reaches the channel.
 *
 * Wire format (page -> app):  "QFK1 <id> <op>\n<payload>"
 *   op = "status" (no payload) | "sign" (payload = QF1 message)
 *      | "settle" (payload = settlement fields, see [parseSettlement]); the app computes the
 *        EIP-712 digest itself and signs only after the operator approves a native dialog
 * Pure JVM: no Android APIs.
 */
object SigningChannelPolicy {

    const val CHANNEL_NAME = "QFSentinelKeyChannel"
    const val TRUSTED_ORIGIN = "https://localhost"
    const val MAX_REQUEST_CHARS = 4096

    private val ID_RE = Regex("^[A-Za-z0-9_-]{1,64}$")
    private val METHODS = setOf("GET", "POST", "PUT", "PATCH", "DELETE")
    private val TS_RE = Regex("^[0-9]{9,12}$")
    private val NONCE_RE = Regex("^[0-9a-f]{32}$")
    private val SHA256_RE = Regex("^[0-9a-f]{64}$")

    sealed class Request {
        abstract val id: String
        data class Status(override val id: String) : Request()
        data class Sign(override val id: String, val message: String) : Request()
        data class Settle(override val id: String, val settlement: SettlementDigest.Settlement) : Request()
    }

    sealed class Decision {
        data class Accept(val request: Request) : Decision()
        /** [id] is echoed back when it was readable, so the page can settle its promise. */
        data class Reject(val reason: String, val id: String?) : Decision()
    }

    fun evaluate(raw: String?, sourceOrigin: String?, isMainFrame: Boolean): Decision {
        // Origin and frame first: nothing from an untrusted source is even parsed.
        if (sourceOrigin != TRUSTED_ORIGIN) return Decision.Reject("origin", null)
        if (!isMainFrame) return Decision.Reject("subframe", null)
        if (raw == null || raw.length > MAX_REQUEST_CHARS) return Decision.Reject("malformed", null)

        val nl = raw.indexOf('\n')
        val header = if (nl < 0) raw else raw.substring(0, nl)
        val payload = if (nl < 0) "" else raw.substring(nl + 1)
        val parts = header.split(' ')
        if (parts.size != 3 || parts[0] != "QFK1") return Decision.Reject("malformed", null)
        val id = parts[1]
        if (!ID_RE.matches(id)) return Decision.Reject("malformed", null)

        return when (parts[2]) {
            "status" -> if (payload.isEmpty()) Decision.Accept(Request.Status(id))
                        else Decision.Reject("malformed", id)
            "sign" -> if (isQf1Message(payload)) Decision.Accept(Request.Sign(id, payload))
                      else Decision.Reject("not_qf1", id)
            "settle" -> parseSettlement(payload)?.let { Decision.Accept(Request.Settle(id, it)) }
                        ?: Decision.Reject("not_settlement", id)
            else -> Decision.Reject("unknown_op", id)
        }
    }

    /** QF1\nMETHOD\n/path?query\nunix_ts\nnonce(32 hex)\nbody_sha256(64 hex) */
    fun isQf1Message(m: String): Boolean {
        val l = m.split('\n')
        return l.size == 6 &&
            l[0] == "QF1" &&
            l[1] in METHODS &&
            l[2].startsWith("/") && l[2].length <= 512 && l[2].none { it.isWhitespace() } &&
            TS_RE.matches(l[3]) &&
            NONCE_RE.matches(l[4]) &&
            SHA256_RE.matches(l[5])
    }

    val SETTLEMENT_KEYS = listOf(
        "chainId", "settler", "blockHash", "jobId", "recipient",
        "amountUSDC", "correlationBps", "witnessUcbBps", "deadline",
    )
    private val DEC_RE = Regex("^-?[0-9]{1,78}$")

    /**
     * Exactly the nine [SETTLEMENT_KEYS] as "key=value" lines, in that order, nothing else.
     * Shape only; semantic checks (allowed chain, deadline window) are SettlementDigest.problems.
     */
    fun parseSettlement(payload: String): SettlementDigest.Settlement? {
        val lines = payload.split('\n')
        if (lines.size != SETTLEMENT_KEYS.size) return null
        val v = HashMap<String, String>()
        for ((i, line) in lines.withIndex()) {
            val eq = line.indexOf('=')
            if (eq < 0 || line.substring(0, eq) != SETTLEMENT_KEYS[i]) return null
            v[SETTLEMENT_KEYS[i]] = line.substring(eq + 1)
        }
        for (k in listOf("chainId", "amountUSDC", "correlationBps", "witnessUcbBps", "deadline")) {
            if (!DEC_RE.matches(v.getValue(k))) return null
        }
        return try {
            SettlementDigest.Settlement(
                chainId = v.getValue("chainId").toLong(),
                settler = v.getValue("settler"),
                blockHash = v.getValue("blockHash"),
                jobId = v.getValue("jobId"),
                recipient = v.getValue("recipient"),
                amountUsdc6 = java.math.BigInteger(v.getValue("amountUSDC")),
                correlationBps = java.math.BigInteger(v.getValue("correlationBps")),
                witnessUcbBps = java.math.BigInteger(v.getValue("witnessUcbBps")),
                deadline = v.getValue("deadline").toLong(),
            )
        } catch (e: NumberFormatException) {
            null
        }
    }
}
