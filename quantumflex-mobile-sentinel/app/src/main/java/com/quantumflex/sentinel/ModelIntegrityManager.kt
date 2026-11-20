package com.quantumflex.sentinel

import java.io.File
import java.security.MessageDigest

class ModelIntegrityException(val reason: String, message: String) : SecurityException(message)

/**
 * Verifies model files against pinned digests. Pure JVM: no Android APIs, so it is
 * unit-tested directly.
 */
object ModelIntegrityManager {

    private val SHA256_RE = Regex("^[0-9a-f]{64}$")

    sealed class Verdict {
        data class Verified(val file: File, val sha256: String) : Verdict()
        data class Rejected(val reason: String, val detail: String) : Verdict()
    }

    fun isWellFormedSha256(s: String?): Boolean = s != null && SHA256_RE.matches(s)

    fun sha256(file: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        file.inputStream().buffered(1 shl 20).use { input ->
            val buf = ByteArray(1 shl 20)
            while (true) {
                val n = input.read(buf)
                if (n < 0) break
                md.update(buf, 0, n)
            }
        }
        return md.digest().joinToString("") { "%02x".format(it) }
    }

    /**
     * Rejects, in order: missing or malformed expected digest, missing file, size
     * mismatch (cheap pre-check, when a size is pinned), then digest mismatch.
     */
    fun verify(file: File, expectedSha256: String?, expectedSize: Long? = null): Verdict {
        if (expectedSha256 == null) return Verdict.Rejected("missing_hash", "No pinned digest for ${file.name}")
        if (!isWellFormedSha256(expectedSha256)) return Verdict.Rejected("malformed_hash", "Pinned digest is not 64 lowercase hex")
        if (!file.isFile) return Verdict.Rejected("missing_file", "Not a regular file: ${file.path}")
        if (expectedSize != null && file.length() != expectedSize) {
            return Verdict.Rejected("size_mismatch", "${file.length()} bytes, expected $expectedSize")
        }
        val actual = try { sha256(file) } catch (e: Exception) {
            return Verdict.Rejected("unreadable", e.message ?: "read failed")
        }
        return if (actual == expectedSha256) Verdict.Verified(file, actual)
        else Verdict.Rejected("mismatch", "sha256 $actual != pinned $expectedSha256")
    }

    /** Returns [file] only if it verifies; otherwise throws [ModelIntegrityException]. */
    fun requireVerified(file: File, spec: ModelSpec): File =
        when (val v = verify(file, spec.sha256, spec.sizeBytes)) {
            is Verdict.Verified -> file
            is Verdict.Rejected -> throw ModelIntegrityException(v.reason, "Model ${spec.id} rejected (${v.reason}): ${v.detail}")
        }
}
