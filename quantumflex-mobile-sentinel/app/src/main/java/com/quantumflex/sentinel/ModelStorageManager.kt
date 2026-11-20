package com.quantumflex.sentinel

import java.io.File
import java.nio.file.Files

/**
 * Installs registered models into app-private storage and resolves them for loading.
 * Pure JVM (paths injected) so it is unit-tested directly; [AppModels] wires it to the app.
 *
 * Layout: <modelsRoot>/<model id>/model.litertlm  (read-only once installed)
 *
 * Rules:
 *  - Only models in [ModelRegistry] are installed or resolved.
 *  - Staging copies are verified before copying, the private copy is verified after,
 *    and the staging original is never deleted.
 *  - A verified installed copy is never overwritten. A copy that fails verification is
 *    reported, removed and reinstalled from a verified staging copy.
 *  - Nothing is ever resolved from the staging directory.
 */
class ModelStorageManager(
    private val modelsRoot: File,
    private val stagingDir: File,
    /** Security-event sink: (eventName, allowed, attributes). */
    private val onEvent: (String, Boolean, List<Pair<String, String>>) -> Unit
) {
    companion object {
        const val MODEL_FILE = "model.litertlm"
        const val EVENT_INSTALLED = "MODEL_INSTALLED"
        const val EVENT_REJECTED = "MODEL_INTEGRITY_REJECTED"
    }

    enum class Outcome { INSTALLED, ALREADY_VERIFIED, NOT_STAGED, REJECTED }

    fun installedFile(spec: ModelSpec): File = File(File(modelsRoot, spec.id), MODEL_FILE)

    /** The installed copy if one exists; it is verified by the engine right before loading. */
    fun installedOrNull(spec: ModelSpec): File? = installedFile(spec).takeIf { it.isFile }

    fun installAll(): Map<String, Outcome> = ModelRegistry.ALL.associate { it.id to install(it) }

    fun install(spec: ModelSpec): Outcome {
        val target = installedFile(spec)

        if (target.exists()) {
            when (val v = ModelIntegrityManager.verify(target, spec.sha256, spec.sizeBytes)) {
                is ModelIntegrityManager.Verdict.Verified -> return Outcome.ALREADY_VERIFIED
                is ModelIntegrityManager.Verdict.Rejected -> {
                    // Untrusted bytes in the trusted location: report, then remove.
                    onEvent(EVENT_REJECTED, false, listOf("model" to spec.id, "where" to "installed", "reason" to v.reason))
                    target.setWritable(true, true)
                    if (!target.delete()) return Outcome.REJECTED
                }
            }
        }

        val staged = File(stagingDir, spec.stagingFileName)
        if (!staged.isFile) return Outcome.NOT_STAGED

        // 1. Verify before copying.
        val before = ModelIntegrityManager.verify(staged, spec.sha256, spec.sizeBytes)
        if (before is ModelIntegrityManager.Verdict.Rejected) {
            onEvent(EVENT_REJECTED, false, listOf("model" to spec.id, "where" to "staging", "reason" to before.reason))
            return Outcome.REJECTED
        }

        val dir = target.parentFile!!
        if (!dir.isDirectory && !dir.mkdirs()) return Outcome.REJECTED
        val partial = File(dir, "$MODEL_FILE.partial")
        partial.delete()
        try {
            staged.inputStream().use { input -> partial.outputStream().use { input.copyTo(it, 1 shl 20) } }

            // 2. Verify after copying: the bytes that will be loaded are the pinned bytes.
            val after = ModelIntegrityManager.verify(partial, spec.sha256, spec.sizeBytes)
            if (after is ModelIntegrityManager.Verdict.Rejected) {
                onEvent(EVENT_REJECTED, false, listOf("model" to spec.id, "where" to "copy", "reason" to after.reason))
                return Outcome.REJECTED
            }

            // 3. Read-only, then move into place. Deliberately no ATOMIC_MOVE (on Linux
            // that is rename(2), which silently replaces an existing target) and no
            // REPLACE_EXISTING: Files.move throws if anything is already there. Same
            // directory, same filesystem, so this is still a single rename.
            partial.setWritable(false, false)
            partial.setReadable(false, false)
            partial.setReadable(true, true)
            Files.move(partial.toPath(), target.toPath())
        } catch (e: Exception) {
            onEvent(EVENT_REJECTED, false, listOf("model" to spec.id, "where" to "install", "reason" to "io_error"))
            return Outcome.REJECTED
        } finally {
            if (partial.exists()) { partial.setWritable(true, true); partial.delete() }
        }

        onEvent(EVENT_INSTALLED, true, listOf("model" to spec.id, "sha" to spec.sha256.take(16)))
        return Outcome.INSTALLED
    }
}
