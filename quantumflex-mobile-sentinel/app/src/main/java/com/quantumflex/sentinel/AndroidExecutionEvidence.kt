package com.quantumflex.sentinel

import android.os.Process
import android.util.Log
import java.io.File

/** Collects [ExecutionEvidence] inputs from this process on the device. */
object AndroidExecutionEvidence {

    private const val TAG = "QFBackendEvidence"

    fun mappedLibraries(): Set<String> = try {
        File("/proc/self/maps").readLines()
            .mapNotNull { line -> line.substringAfterLast(' ', "").takeIf { it.endsWith(".so") } }
            .map { it.substringAfterLast('/') }
            .toSet()
    } catch (e: Exception) {
        Log.w(TAG, "Could not read /proc/self/maps: ${e.message}")
        emptySet()
    }

    /**
     * This process's own log lines since [sinceEpochMs]. An app may read its own logs
     * without READ_LOGS. Returns an empty list on failure, which can only make the
     * classifier more conservative (no positive evidence), never less.
     */
    fun nativeLogSince(sinceEpochMs: Long): List<String> = try {
        val since = "%d.%03d".format(sinceEpochMs / 1000, sinceEpochMs % 1000)
        val p = ProcessBuilder(
            "logcat", "-d", "-v", "epoch", "--pid=${Process.myPid()}", "-T", since
        ).redirectErrorStream(true).start()
        val lines = p.inputStream.bufferedReader().readLines()
        p.waitFor()
        lines
    } catch (e: Exception) {
        Log.w(TAG, "Could not read own log: ${e.message}")
        emptyList()
    }
}
