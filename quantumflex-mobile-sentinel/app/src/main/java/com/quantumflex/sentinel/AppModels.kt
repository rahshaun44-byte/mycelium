package com.quantumflex.sentinel

import android.content.Context
import java.io.File

/** Android wiring for [ModelStorageManager]: private storage, USB staging dir, production ledger. */
object AppModels {

    /** Where `adb push` stages models. Read-only source for installation, never loaded from. */
    private const val STAGING_DIR = "/data/local/tmp"

    @Volatile
    private var instance: ModelStorageManager? = null

    fun storage(context: Context): ModelStorageManager {
        instance?.let { return it }
        synchronized(this) {
            instance?.let { return it }
            val app = context.applicationContext
            return ModelStorageManager(
                modelsRoot = File(app.filesDir, "models"),
                stagingDir = File(STAGING_DIR),
                onEvent = { name, allowed, attrs ->
                    SecurityEventRecorder.record(
                        app, name,
                        if (allowed) InvariantDecision.ALLOW else InvariantDecision.DENY,
                        *attrs.toTypedArray()
                    )
                }
            ).also { instance = it }
        }
    }
}
