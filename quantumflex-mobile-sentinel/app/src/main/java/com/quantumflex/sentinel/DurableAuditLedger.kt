package com.quantumflex.sentinel

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import android.util.Log

data class AuditRecord(
    val sequence: Long,
    val timestamp: Long,
    val eventType: String,
    val decision: InvariantDecision,
    val prevHash: String,
    val currentHash: String
)

data class AuditIntegrityReport(
    val valid: Boolean,
    val count: Long,
    val genesisHash: String,
    val headHash: String,
    val failureReason: String?
)

data class CheckpointPayload(
    val nodeId: String,
    val sequence: Long,
    val timestamp: Long,
    val headHash: String,
    val canonicalCheckpoint: String,
    val signatureDerHex: String
)

/**
 * Two physically separate hash-chained ledgers share this implementation:
 *
 *  - Production ([getInstance], `sentinel_audit.db`): real security events only.
 *    The only ledger that may be checkpointed and sent to the Yoga witness.
 *  - Diagnostic ([getDiagnosticInstance], `sentinel_diagnostics.db`): self-tests,
 *    benchmarks and assurance-suite events. Never checkpointed or signed.
 */
class DurableAuditLedger private constructor(
    context: Context,
    val dbName: String,
    val isDiagnostic: Boolean
) {

    companion object {
        const val TAG = "QuantumFlexAudit"
        const val DB_NAME = "sentinel_audit.db"
        const val DIAGNOSTIC_DB_NAME = "sentinel_diagnostics.db"
        const val DB_VERSION = 1
        const val TABLE_AUDIT = "audit_log"
        const val GENESIS_HASH = "0000000000000000000000000000000000000000000000000000000000000000"

        @Volatile
        private var INSTANCE: DurableAuditLedger? = null

        @Volatile
        private var DIAGNOSTIC_INSTANCE: DurableAuditLedger? = null

        /** Production audit ledger: real security events only. */
        fun getInstance(context: Context): DurableAuditLedger {
            return INSTANCE ?: synchronized(this) {
                INSTANCE ?: DurableAuditLedger(context.applicationContext, DB_NAME, isDiagnostic = false)
                    .also { INSTANCE = it }
            }
        }

        /** Diagnostic ledger for self-tests and benchmarks. Cannot produce checkpoints. */
        fun getDiagnosticInstance(context: Context): DurableAuditLedger {
            return DIAGNOSTIC_INSTANCE ?: synchronized(this) {
                DIAGNOSTIC_INSTANCE ?: DurableAuditLedger(context.applicationContext, DIAGNOSTIC_DB_NAME, isDiagnostic = true)
                    .also { DIAGNOSTIC_INSTANCE = it }
            }
        }
    }

    private val dbHelper = object : SQLiteOpenHelper(context, dbName, null, DB_VERSION) {
        override fun onConfigure(db: SQLiteDatabase) {
            super.onConfigure(db)
            db.enableWriteAheadLogging()
        }

        override fun onCreate(db: SQLiteDatabase) {
            db.execSQL(
                """
                CREATE TABLE IF NOT EXISTS $TABLE_AUDIT (
                    sequence INTEGER PRIMARY KEY,
                    timestamp INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    decision INTEGER NOT NULL,
                    prev_hash TEXT NOT NULL,
                    current_hash TEXT NOT NULL
                )
                """.trimIndent()
            )
        }

        override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
            // Immutable ledger - no destructive migration allowed
        }
    }

    private val writeLock = Any()

    /**
     * Appends an audit event atomically into SQLite WAL ledger.
     * Computes the SHA-256 hash chain via the native Rust core.
     */
    fun appendEvent(
        timestamp: Long,
        eventType: String,
        decision: InvariantDecision
    ): AuditRecord {
        synchronized(writeLock) {
            val db = dbHelper.writableDatabase
            db.beginTransaction()
            try {
                var prevHash = GENESIS_HASH
                var nextSeq = 1L

                db.rawQuery(
                    "SELECT sequence, current_hash FROM $TABLE_AUDIT ORDER BY sequence DESC LIMIT 1",
                    null
                ).use { cursor ->
                    if (cursor.moveToFirst()) {
                        nextSeq = cursor.getLong(0) + 1L
                        prevHash = cursor.getString(1)
                    }
                }

                // Compute cryptographic hash via native Rust policy/audit engine
                val currentHash = NativeBridge.computeAuditHash(
                    prevHash = prevHash,
                    sequence = nextSeq,
                    timestamp = timestamp,
                    eventType = eventType,
                    decisionCode = decision.code
                )

                val values = ContentValues().apply {
                    put("sequence", nextSeq)
                    put("timestamp", timestamp)
                    put("event_type", eventType)
                    put("decision", decision.code)
                    put("prev_hash", prevHash)
                    put("current_hash", currentHash)
                }

                val rowId = db.insertOrThrow(TABLE_AUDIT, null, values)
                if (rowId == -1L) {
                    throw IllegalStateException("Failed to insert audit record at seq $nextSeq")
                }

                db.setTransactionSuccessful()
                return AuditRecord(nextSeq, timestamp, eventType, decision, prevHash, currentHash)
            } finally {
                db.endTransaction()
            }
        }
    }

    /**
     * Verifies cryptographic hash chain continuity across all records in SQLite WAL.
     */
    fun verifyIntegrity(): AuditIntegrityReport {
        synchronized(writeLock) {
            val db = dbHelper.readableDatabase
            var expectedSeq = 1L
            var prevHash = GENESIS_HASH
            var headHash = GENESIS_HASH
            var count = 0L

            db.rawQuery(
                "SELECT sequence, timestamp, event_type, decision, prev_hash, current_hash FROM $TABLE_AUDIT ORDER BY sequence ASC",
                null
            ).use { cursor ->
                while (cursor.moveToNext()) {
                    val seq = cursor.getLong(0)
                    val ts = cursor.getLong(1)
                    val ev = cursor.getString(2)
                    val decCode = cursor.getInt(3)
                    val pHash = cursor.getString(4)
                    val cHash = cursor.getString(5)

                    if (seq != expectedSeq) {
                        return AuditIntegrityReport(
                            valid = false,
                            count = count,
                            genesisHash = GENESIS_HASH,
                            headHash = headHash,
                            failureReason = "Sequence mismatch: expected $expectedSeq, found $seq"
                        )
                    }

                    if (pHash != prevHash) {
                        return AuditIntegrityReport(
                            valid = false,
                            count = count,
                            genesisHash = GENESIS_HASH,
                            headHash = headHash,
                            failureReason = "Hash chain broken at seq $seq: prev_hash mismatch"
                        )
                    }

                    val validEntry = NativeBridge.verifyAuditEntry(
                        prevHash = pHash,
                        sequence = seq,
                        timestamp = ts,
                        eventType = ev,
                        decisionCode = decCode,
                        currentHash = cHash
                    )

                    if (!validEntry) {
                        return AuditIntegrityReport(
                            valid = false,
                            count = count,
                            genesisHash = GENESIS_HASH,
                            headHash = headHash,
                            failureReason = "Cryptographic hash verification failed at seq $seq"
                        )
                    }

                    prevHash = cHash
                    headHash = cHash
                    expectedSeq++
                    count++
                }
            }

            return AuditIntegrityReport(
                valid = true,
                count = count,
                genesisHash = GENESIS_HASH,
                headHash = headHash,
                failureReason = null
            )
        }
    }

    fun getHeadSummary(): String {
        val report = verifyIntegrity()
        return "count=${report.count};valid=${report.valid};head=${report.headHash.take(16)}..."
    }

    /**
     * Retrieves the latest audit record directly from SQLite WAL.
     */
    fun getLatestRecord(): AuditRecord? {
        synchronized(writeLock) {
            val db = dbHelper.readableDatabase
            db.rawQuery(
                "SELECT sequence, timestamp, event_type, decision, prev_hash, current_hash FROM $TABLE_AUDIT ORDER BY sequence DESC LIMIT 1",
                null
            ).use { cursor ->
                if (cursor.moveToFirst()) {
                    val seq = cursor.getLong(0)
                    val ts = cursor.getLong(1)
                    val ev = cursor.getString(2)
                    val decCode = cursor.getInt(3)
                    val pHash = cursor.getString(4)
                    val cHash = cursor.getString(5)
                    val dec = InvariantDecision.entries.find { it.code == decCode } ?: InvariantDecision.UNKNOWN
                    return AuditRecord(seq, ts, ev, dec, pHash, cHash)
                }
            }
            return null
        }
    }

    /**
     * Generates a canonical checkpoint string and signs it with the StrongBox hardware key.
     * Production ledger only: a diagnostic ledger must never be signed or sent to the witness.
     */
    fun createSignedCheckpoint(nodeId: String = "pixel-11-pro"): CheckpointPayload? {
        if (isDiagnostic) {
            Log.e(TAG, "Refusing to checkpoint diagnostic ledger $dbName: only the production audit ledger may be signed")
            return null
        }
        val latest = getLatestRecord() ?: return null
        val canonicalCheckpoint = "QF-CHECKPOINT-v1\nNODE_ID:$nodeId\nSEQUENCE:${latest.sequence}\nTIMESTAMP:${latest.timestamp}\nHEAD_HASH:${latest.currentHash}"
        val sigBytes = HardwareAdapter.signChallenge(canonicalCheckpoint.toByteArray(Charsets.UTF_8))
        val sigHex = sigBytes.joinToString("") { "%02x".format(it) }
        return CheckpointPayload(
            nodeId = nodeId,
            sequence = latest.sequence,
            timestamp = latest.timestamp,
            headHash = latest.currentHash,
            canonicalCheckpoint = canonicalCheckpoint,
            signatureDerHex = sigHex
        )
    }
}

