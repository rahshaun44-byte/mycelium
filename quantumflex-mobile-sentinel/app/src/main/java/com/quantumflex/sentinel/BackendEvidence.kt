package com.quantumflex.sentinel

/**
 * Truthful backend reporting.
 *
 * LiteRT-LM 0.19.1 exposes only the *requested* backend (EngineConfig); nothing in its
 * API says what actually executed. A backend is therefore reported as confirmed only on
 * positive evidence from the process itself. Requesting an accelerator, loading a model,
 * or getting an answer back is never, by itself, evidence of acceleration.
 *
 * Pure JVM: no Android APIs. [AndroidExecutionEvidence] gathers the inputs on the device.
 */
enum class ActualBackend { CPU_CONFIRMED, GPU_CONFIRMED, NPU_CONFIRMED, FALLBACK, FAILED }

data class BackendVerdict(
    val requested: TargetBackend,
    val actual: ActualBackend,
    val reason: String
)

data class ExecutionEvidence(
    /** The concrete backend that was configured (never AUTO). */
    val requested: TargetBackend,
    val initSucceeded: Boolean,
    val inferenceSucceeded: Boolean,
    /** Basenames of shared objects mapped into this process (/proc/self/maps). */
    val mappedLibraries: Set<String>,
    /** This process's log lines from engine initialisation through first inference. */
    val nativeLog: List<String>,
    val error: String? = null,
    /** LiteRT-LM version actually built in (BuildConfig.LITERT_LM_VERSION). */
    val runtimeVersion: String = ""
)

object BackendClassifier {

    /**
     * LiteRT-LM versions whose NPU evidence markers (dispatch-delegate signature lines and
     * dispatch failure wording) have been validated on-device against independent
     * EdgeTPU-service activity. NPU_CONFIRMED is only possible on these: an unvalidated
     * runtime could keep the success lines but reword its failures, which would turn a
     * failed dispatch into a false confirmation. Adding a version requires repeating that
     * on-device validation.
     *   0.18.1 - legacy dispatch interface (LiteRtDispatchGetApi); NPU runs confirmed.
     *   0.19.1 - LiteRtDispatchQueryInterface; failures confirmed correctly detected.
     */
    val NPU_VALIDATED_RUNTIMES = setOf("0.18.1", "0.19.1")

    const val NPU_DISPATCH_LIB = "libLiteRtDispatch_GoogleTensor.so"
    const val NPU_VENDOR_LIB = "libedgetpu_litert.so"
    /**
     * GPU evidence. The LiteRT GPU accelerator is statically linked into the core (it does
     * not appear as libLiteRtClGlAccelerator.so), so evidence is the OpenCL driver mapped
     * into the process plus the runtime reporting a GPU environment and OpenCL delegate.
     */
    val GPU_DRIVER_LIBS = setOf("libOpenCL.so", "libOpenCL-pixel.so", "libPVROCL.so")
    val GPU_ENV_MARKER = Regex("""Created LiteRT GpuEnvironment|Created OpenCL device""")
    val GPU_DELEGATE_MARKER = Regex("""Initializing OpenCL-based API""")

    /** Any of these means the dispatch path (or part of it) did not come up. */
    val NPU_FAILURE_MARKERS = listOf(
        "No usable Dispatch runtime",
        "Failed to initialize Dispatch API",
        "Failed to create a dispatch delegate kernel",
        "Failed to get hooks from accelerator",
        "Failed to allocate tensors",
        "Could not load symbol LiteRtDispatch",
        // JIT (non-AOT) models need the compiler plugin; without it nothing is delegated.
        "Failed to apply compiler plugins",
        "No compiler plugin found"
    )

    val GPU_FAILURE_MARKERS = listOf(
        "Failed to create GPU",
        "GPU delegate failed",
        "falling back to CPU",
        "Falling back to CPU"
    )

    private val PREFILL_DISPATCH = Regex("""DispatchDelegate::Initialize\s+prefill\w*""")
    // Signature names vary by model: Gemma3 1B uses "decode" / "prefill_128"; Gemma4 E2B
    // uses "decode_cache_640" / "prefill_128_cache_640" (plus "verify_cache_*" for
    // speculative decoding). A trailing \b would reject "decode_cache_*" because '_' is a
    // word character, so match the prefix.
    private val DECODE_DISPATCH = Regex("""DispatchDelegate::Initialize\s+decode\w*""")

    fun classify(e: ExecutionEvidence): BackendVerdict {
        fun v(a: ActualBackend, why: String) = BackendVerdict(e.requested, a, why)

        if (!e.initSucceeded) return v(ActualBackend.FAILED, "engine initialisation failed: ${e.error ?: "unknown"}")
        if (!e.inferenceSucceeded) return v(ActualBackend.FAILED, "inference failed: ${e.error ?: "unknown"}")

        return when (e.requested) {
            TargetBackend.CPU -> v(ActualBackend.CPU_CONFIRMED, "CPU requested; initialised and generated")

            TargetBackend.NPU, TargetBackend.GOOGLE_TENSOR -> {
                e.nativeLog.firstOrNull { line -> NPU_FAILURE_MARKERS.any { line.contains(it) } }?.let {
                    return v(ActualBackend.FALLBACK, "NPU dispatch failure reported: ${it.trim().take(160)}")
                }
                if (NPU_DISPATCH_LIB !in e.mappedLibraries) {
                    return v(ActualBackend.FALLBACK, "$NPU_DISPATCH_LIB not loaded in process")
                }
                if (NPU_VENDOR_LIB !in e.mappedLibraries) {
                    return v(ActualBackend.FALLBACK, "$NPU_VENDOR_LIB (EdgeTPU vendor runtime) not loaded in process")
                }
                // Main graph = prefill and decode signatures. Helper sections such as
                // TF_LITE_AUX / TF_LITE_EMBEDDER may legitimately run on CPU and are
                // neither required here nor treated as a fallback.
                val prefill = e.nativeLog.any { PREFILL_DISPATCH.containsMatchIn(it) }
                val decode = e.nativeLog.any { DECODE_DISPATCH.containsMatchIn(it) }
                if (!prefill || !decode) {
                    return v(ActualBackend.FALLBACK,
                        "main graph not dispatched to NPU (prefill=${prefill}, decode=${decode})")
                }
                if (e.runtimeVersion !in NPU_VALIDATED_RUNTIMES) {
                    return v(ActualBackend.FALLBACK,
                        "NPU evidence markers not validated for LiteRT-LM '${e.runtimeVersion}'; refusing to confirm")
                }
                v(ActualBackend.NPU_CONFIRMED,
                    "dispatch runtime + EdgeTPU runtime loaded; prefill and decode delegated; no dispatch failures (LiteRT-LM ${e.runtimeVersion})")
            }

            TargetBackend.GPU -> {
                e.nativeLog.firstOrNull { line -> GPU_FAILURE_MARKERS.any { line.contains(it) } }?.let {
                    return v(ActualBackend.FALLBACK, "GPU failure reported: ${it.trim().take(160)}")
                }
                if (e.mappedLibraries.none { it in GPU_DRIVER_LIBS }) {
                    return v(ActualBackend.FALLBACK, "no OpenCL GPU driver loaded in process")
                }
                if (e.nativeLog.none { GPU_ENV_MARKER.containsMatchIn(it) }) {
                    return v(ActualBackend.FALLBACK, "runtime did not create a GPU environment")
                }
                if (e.nativeLog.none { GPU_DELEGATE_MARKER.containsMatchIn(it) }) {
                    return v(ActualBackend.FALLBACK, "no OpenCL delegate initialised for the model graph")
                }
                v(ActualBackend.GPU_CONFIRMED, "OpenCL driver loaded; GPU environment created; OpenCL delegate initialised")
            }

            TargetBackend.AUTO -> v(ActualBackend.FAILED, "AUTO is not a concrete backend; classify the configured one")
        }
    }
}
