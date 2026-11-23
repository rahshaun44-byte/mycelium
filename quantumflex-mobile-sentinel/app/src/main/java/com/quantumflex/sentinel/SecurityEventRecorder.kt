package com.quantumflex.sentinel

import android.content.Context
import android.util.Log
import java.security.MessageDigest

/**
 * The only writer of the production audit ledger.
 *
 * Every event recorded here is a genuine runtime security decision or state change
 * on this device, never a self-test, benchmark, heartbeat or synthetic padding.
 * Self-tests use [DurableAuditLedger.getDiagnosticInstance].
 *
 * Successful checkpoint dispatch is deliberately NOT recorded: logging it would
 * move the head, so every checkpoint would generate the next one.
 *
 * Event type format: `NAME` or `NAME:key=value`, where values are restricted to
 * `[A-Za-z0-9._-]` and capped, because some of them come from untrusted input.
 */
object SecurityEventRecorder {

    private const val TAG = "QuantumFlexSecurity"
    private const val PREFS = "qf_security_state"
    private const val PREF_LAST_SPKI = "last_operator_key_spki_sha256"
    private const val NO_KEY = "NONE"

    // Operator key (StrongBox) use via the cockpit bridge
    const val OPERATOR_KEY_SIGN = "OPERATOR_KEY_SIGN"
    const val OPERATOR_KEY_SIGN_UNTRUSTED_ORIGIN = "OPERATOR_KEY_SIGN_UNTRUSTED_ORIGIN"
    const val OPERATOR_KEY_SIGN_NOT_ENROLLED = "OPERATOR_KEY_SIGN_NOT_ENROLLED"
    const val OPERATOR_KEY_SIGN_FAILED = "OPERATOR_KEY_SIGN_FAILED"
    /** A request on the origin-bound key channel failed policy (wrong origin/frame, not QF1, malformed). */
    const val OPERATOR_KEY_REQUEST_REJECTED = "OPERATOR_KEY_REQUEST_REJECTED"
    /** Settlement approval: operator approved and the key signed / operator declined / failed checks. */
    const val OPERATOR_KEY_SETTLEMENT_SIGN = "OPERATOR_KEY_SETTLEMENT_SIGN"
    const val OPERATOR_KEY_SETTLEMENT_DECLINED = "OPERATOR_KEY_SETTLEMENT_DECLINED"
    const val OPERATOR_KEY_SETTLEMENT_REFUSED = "OPERATOR_KEY_SETTLEMENT_REFUSED"

    // Operator key lifecycle
    const val STRONGBOX_KEY_ENROLLED = "STRONGBOX_KEY_ENROLLED"
    const val STRONGBOX_KEY_ENROLL_FAILED = "STRONGBOX_KEY_ENROLL_FAILED"
    const val STRONGBOX_KEY_BASELINE = "STRONGBOX_KEY_BASELINE"
    const val STRONGBOX_KEY_CHANGED = "STRONGBOX_KEY_CHANGED"
    const val STRONGBOX_KEY_MISSING = "STRONGBOX_KEY_MISSING"
    const val STRONGBOX_ENROLL_INTENT_REJECTED = "STRONGBOX_ENROLL_INTENT_REJECTED"
    const val STRONGBOX_ENROLL_REQUEST_REJECTED = "STRONGBOX_ENROLL_REQUEST_REJECTED"
    const val STRONGBOX_KEY_ROTATION_DECLINED = "STRONGBOX_KEY_ROTATION_DECLINED"

    // WebView trust boundary
    const val WEBVIEW_NAVIGATION_BLOCKED = "WEBVIEW_NAVIGATION_BLOCKED"
    const val WEBVIEW_PERMISSION_DENIED = "WEBVIEW_PERMISSION_DENIED"
    const val WEBVIEW_MIC_GRANTED = "WEBVIEW_MIC_GRANTED"
    const val WEBVIEW_MIC_DENIED = "WEBVIEW_MIC_DENIED"

    // Witness verdicts against this node (rejections only)
    const val WITNESS_CHECKPOINT_REJECTED = "WITNESS_CHECKPOINT_REJECTED"
    const val WITNESS_VERIFY_FAILED = "WITNESS_VERIFY_FAILED"

    /** HTTP statuses that are a witness verdict, not a transport failure. */
    private val WITNESS_VERDICT_CODES = setOf(401, 403, 409)

    /** Witness /verify statuses that assert this node's history is inconsistent. */
    private val WITNESS_TAMPER_VERDICTS = setOf("ROLLBACK_DETECTED", "FORK_DETECTED")

    /**
     * Appends one event to the production ledger. Returns false (never throws) if
     * the write failed, so callers that must fail closed can refuse to proceed.
     */
    fun record(
        context: Context,
        name: String,
        decision: InvariantDecision,
        vararg attrs: Pair<String, String>
    ): Boolean {
        val eventType = buildString {
            append(name)
            attrs.forEach { (k, v) -> append(':').append(clean(k)).append('=').append(clean(v)) }
        }
        return try {
            val rec = DurableAuditLedger.getInstance(context)
                .appendEvent(System.currentTimeMillis() / 1000L, eventType, decision)
            Log.i(TAG, "Production event seq=${rec.sequence}: $eventType -> $decision")
            true
        } catch (e: Exception) {
            Log.e(TAG, "FAILED to record production event $eventType -> $decision", e)
            false
        }
    }

    private const val UNTRUSTED_LIMIT_PER_WINDOW = 10
    private const val UNTRUSTED_WINDOW_MS = 60_000L
    private val untrustedLimiter = EventRateLimiter(UNTRUSTED_LIMIT_PER_WINDOW, UNTRUSTED_WINDOW_MS) {
        android.os.SystemClock.elapsedRealtime()
    }

    /**
     * For events a hostile page can trigger at will (blocked navigation, rejected key-channel
     * requests). Caps each name at [UNTRUSTED_LIMIT_PER_WINDOW] per minute so a loop cannot
     * flood the ledger. Suppression is bounded to one window, the first drop in a window is
     * recorded as <NAME>_RATE_LIMITED, and the exact number dropped is recorded as
     * <NAME>_SUPPRESSED:dropped=N before the next event of that name (see [EventRateLimiter]).
     * Security-critical events (key use, key changes, enrollment, model integrity, witness
     * verdicts) use [record] and are never rate-limited.
     */
    fun recordUntrusted(
        context: Context,
        name: String,
        decision: InvariantDecision,
        vararg attrs: Pair<String, String>
    ): Boolean {
        val v = untrustedLimiter.check(name)
        if (v.droppedInPreviousWindow > 0) {
            record(context, "${name}_SUPPRESSED", InvariantDecision.DENY,
                "dropped" to "${v.droppedInPreviousWindow}", "window_s" to "${UNTRUSTED_WINDOW_MS / 1000}")
        }
        return when (v.action) {
            EventRateLimiter.Action.RECORD -> record(context, name, decision, *attrs)
            EventRateLimiter.Action.MARK ->
                record(context, "${name}_RATE_LIMITED", InvariantDecision.DENY,
                    "limit" to "$UNTRUSTED_LIMIT_PER_WINDOW", "window_s" to "${UNTRUSTED_WINDOW_MS / 1000}")
            EventRateLimiter.Action.DROP -> { Log.w(TAG, "Rate-limited production event dropped: $name"); false }
        }
    }

    /** First 16 hex chars of SHA-256, for binding an event to what it acted on. */
    fun digest16(data: String): String =
        MessageDigest.getInstance("SHA-256").digest(data.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }.take(16)

    /**
     * Records an operator-key change since the last observation. Silent when the key
     * is unchanged, so routine starts never add events.
     */
    fun observeOperatorKey(context: Context) {
        val current = currentSpki()
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val last = prefs.getString(PREF_LAST_SPKI, null)
        if (last == current) return

        val recorded = when {
            last == null && current == NO_KEY ->
                record(context, STRONGBOX_KEY_MISSING, InvariantDecision.DENY)
            last == null ->
                record(context, STRONGBOX_KEY_BASELINE, InvariantDecision.ALLOW, "spki" to current)
            current == NO_KEY ->
                record(context, STRONGBOX_KEY_MISSING, InvariantDecision.DENY, "previous" to last)
            else ->
                record(context, STRONGBOX_KEY_CHANGED, InvariantDecision.UNKNOWN,
                    "previous" to last, "spki" to current)
        }
        // Advance the baseline only once the change is on the ledger.
        if (recorded) prefs.edit().putString(PREF_LAST_SPKI, current).apply()
    }

    /** Records an enrollment (which deletes and regenerates the key) and rebaselines. */
    fun recordEnrollment(context: Context, error: String) {
        if (error.isNotEmpty()) {
            record(context, STRONGBOX_KEY_ENROLL_FAILED, InvariantDecision.DENY)
            return
        }
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val previous = prefs.getString(PREF_LAST_SPKI, null) ?: NO_KEY
        val current = currentSpki()
        if (record(context, STRONGBOX_KEY_ENROLLED, InvariantDecision.ALLOW,
                "previous" to previous, "spki" to current)) {
            prefs.edit().putString(PREF_LAST_SPKI, current).apply()
        }
    }

    /** Records a witness verdict against a checkpoint; transport failures are not events. */
    fun recordWitnessDispatch(context: Context, res: CheckpointDispatchResult) {
        if (res.httpCode in WITNESS_VERDICT_CODES) {
            record(context, WITNESS_CHECKPOINT_REJECTED, InvariantDecision.DENY,
                "http" to res.httpCode.toString(), "seq" to res.sequence.toString())
        }
    }

    fun recordWitnessVerify(context: Context, res: CheckpointVerifyResult, sequence: Long) {
        // Allowlist of definitive tamper verdicts from the witness. OFFLINE, ERROR and
        // UNANCHORED (checkpoint never recorded) are not evidence about this ledger.
        if (res.status in WITNESS_TAMPER_VERDICTS) {
            record(context, WITNESS_VERIFY_FAILED, InvariantDecision.DENY,
                "status" to res.status, "seq" to sequence.toString())
        }
    }

    private fun currentSpki(): String =
        HardwareAdapter.getPublicKeyFingerprintSha256().take(16).ifEmpty { NO_KEY }

    private fun clean(v: String): String =
        v.replace(Regex("[^A-Za-z0-9._-]"), "_").take(64).ifEmpty { "_" }
}
