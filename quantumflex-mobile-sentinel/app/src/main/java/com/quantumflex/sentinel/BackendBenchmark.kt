package com.quantumflex.sentinel

import android.content.Context
import android.os.BatteryManager
import android.util.Log
import com.google.ai.edge.litertlm.Backend
import com.google.ai.edge.litertlm.Contents
import com.google.ai.edge.litertlm.ExperimentalApi
import com.google.ai.edge.litertlm.benchmark
import org.json.JSONObject
import java.io.File

/**
 * Controlled CPU / GPU / NPU comparison using LiteRT-LM's own benchmark API, so token
 * counts and rates come from the runtime rather than from counting streamed chunks.
 *
 * Results go to the diagnostic ledger and files/diagnostics/backend_benchmarks.jsonl.
 * Performance numbers are never production security events. The model is verified
 * against its pinned digest immediately before every run.
 */
object BackendBenchmark {

    private const val TAG = "QFBenchmark"
    /** Build-time dependency versions (app/build.gradle). */
    val LITERT_LM_VERSION = "litertlm-android ${BuildConfig.LITERT_LM_VERSION}"
    const val LITERT_VERSION = "litert 2.3.2 + litert-npu-runtime-google-tensor 2.3.2"
    const val REQUEST_FILE = "qf_benchmark_request"

    private const val PROMPT =
        "Summarise the operational state of an edge security node in two sentences."

    fun runSuite(context: Context, prefillTokens: Int = 128, decodeTokens: Int = 64) {
        Log.i(TAG, "BEGIN backend benchmark suite (prefill=$prefillTokens decode=$decodeTokens)")
        for (spec in ModelRegistry.ALL) {
            for (backend in listOf(TargetBackend.CPU, TargetBackend.GPU, TargetBackend.NPU)) {
                run(context, spec, backend, prefillTokens, decodeTokens)
                Thread.sleep(15_000) // let thermals settle between runs
            }
        }
        Log.i(TAG, "END backend benchmark suite")
    }

    // benchmark() is LiteRT-LM's own measurement API, marked experimental in 0.19.1.
    @OptIn(ExperimentalApi::class)
    fun run(context: Context, spec: ModelSpec, requested: TargetBackend, prefillTokens: Int, decodeTokens: Int): JSONObject {
        val out = JSONObject()
            .put("model", spec.id).put("model_sha256", spec.sha256)
            .put("requested", requested.name)
            .put("runtime", LITERT_LM_VERSION).put("litert", LITERT_VERSION)
            .put("prefill_tokens_requested", prefillTokens).put("decode_tokens_requested", decodeTokens)

        val file = AppModels.storage(context).installedOrNull(spec)
        val verdict: BackendVerdict
        if (file == null) {
            verdict = BackendVerdict(requested, ActualBackend.FAILED, "model not installed")
        } else {
            try {
                ModelIntegrityManager.requireVerified(file, spec)
            } catch (e: ModelIntegrityException) {
                SecurityEventRecorder.record(context, ModelStorageManager.EVENT_REJECTED, InvariantDecision.DENY,
                    "model" to spec.id, "where" to "benchmark", "reason" to e.reason)
                return finish(context, out, BackendVerdict(requested, ActualBackend.FAILED, "integrity: ${e.reason}"))
            }

            resetPeakRss()
            val startMs = System.currentTimeMillis()
            out.put("thermal_before", HardwareAdapter.getThermalStatus(context))
                .put("battery_temp_c_before", HardwareAdapter.getBatteryTemperatureC(context).toDouble())
            val chargeBefore = HardwareAdapter.getBatteryChargeCounterUah(context)
            val charging = isCharging(context)

            var initOk = false
            var error: String? = null
            try {
                val info = benchmark(
                    file.absolutePath,
                    litertBackend(context, requested),
                    null, null,
                    prefillTokens, decodeTokens,
                    context.cacheDir.absolutePath,
                    Contents.of(PROMPT),
                    null, null, null
                )
                initOk = true
                out.put("init_s", info.initTimeInSecond)
                    .put("ttft_s", info.timeToFirstTokenInSecond)
                    .put("prefill_tokens", info.lastPrefillTokenCount)
                    .put("decode_tokens", info.lastDecodeTokenCount)
                    .put("prefill_tps", info.lastPrefillTokensPerSecond)
                    .put("decode_tps", info.lastDecodeTokensPerSecond)
            } catch (e: Throwable) {
                error = e.message ?: e.javaClass.simpleName
            }

            val durationMs = System.currentTimeMillis() - startMs
            out.put("duration_ms", durationMs)
                .put("peak_rss_kb", peakRssKb())
                .put("thermal_after", HardwareAdapter.getThermalStatus(context))
                .put("battery_temp_c_after", HardwareAdapter.getBatteryTemperatureC(context).toDouble())
                .put("charging", charging)
                .put("charge_delta_uah", chargeBefore - HardwareAdapter.getBatteryChargeCounterUah(context))
            if (error != null) out.put("error", error.take(400))

            verdict = BackendClassifier.classify(
                ExecutionEvidence(
                    requested = requested,
                    initSucceeded = initOk,
                    inferenceSucceeded = initOk && out.optInt("decode_tokens", 0) > 0,
                    mappedLibraries = AndroidExecutionEvidence.mappedLibraries(),
                    nativeLog = AndroidExecutionEvidence.nativeLogSince(startMs),
                    error = error,
                    runtimeVersion = BuildConfig.LITERT_LM_VERSION
                )
            )
        }
        return finish(context, out, verdict)
    }

    private fun finish(context: Context, out: JSONObject, v: BackendVerdict): JSONObject {
        out.put("actual", v.actual.name).put("reason", v.reason)
        Log.i(TAG, "[BENCH] $out")
        try {
            val dir = File(context.filesDir, "diagnostics").apply { mkdirs() }
            File(dir, "backend_benchmarks.jsonl").appendText(out.toString() + "\n")
        } catch (e: Exception) {
            Log.w(TAG, "Could not write benchmark JSONL: ${e.message}")
        }
        DurableAuditLedger.getDiagnosticInstance(context).appendEvent(
            System.currentTimeMillis() / 1000L,
            "BENCH:model=${out.getString("model")}:req=${out.getString("requested")}:actual=${v.actual}" +
                ":dec_tps=${"%.1f".format(out.optDouble("decode_tps", 0.0))}",
            if (v.actual == ActualBackend.FAILED) InvariantDecision.DENY else InvariantDecision.ALLOW
        )
        return out
    }

    private fun litertBackend(context: Context, b: TargetBackend): Backend = when (b) {
        TargetBackend.CPU -> Backend.CPU(4, 4)
        TargetBackend.GPU -> Backend.GPU()
        TargetBackend.NPU, TargetBackend.GOOGLE_TENSOR -> Backend.NPU(context.applicationInfo.nativeLibraryDir)
        TargetBackend.AUTO -> throw IllegalArgumentException("AUTO is not benchmarkable")
    }

    /** Linux: writing 5 to clear_refs resets the process peak-RSS (VmHWM) counter. */
    private fun resetPeakRss() {
        try { File("/proc/self/clear_refs").writeText("5") } catch (_: Exception) { }
    }

    private fun peakRssKb(): Long = try {
        File("/proc/self/status").readLines().first { it.startsWith("VmHWM:") }
            .split(Regex("\\s+"))[1].toLong()
    } catch (_: Exception) { -1L }

    private fun isCharging(context: Context): Boolean = try {
        (context.getSystemService(Context.BATTERY_SERVICE) as BatteryManager).isCharging
    } catch (_: Exception) { false }
}
