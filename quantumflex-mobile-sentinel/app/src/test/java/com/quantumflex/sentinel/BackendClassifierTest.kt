package com.quantumflex.sentinel

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class BackendClassifierTest {

    private val npuLibs = setOf(
        "libLiteRt.so", "liblitertlm_jni.so",
        BackendClassifier.NPU_DISPATCH_LIB, BackendClassifier.NPU_VENDOR_LIB
    )
    private val cpuOnlyLibs = setOf("libLiteRt.so", "liblitertlm_jni.so", "libqflex_edge.so")

    // Lines as emitted on the Pixel 11 Pro (Tensor G6) by LiteRT 2.3.2 / LiteRT-LM 0.19.1.
    private val dispatchPrefill = "1795196298.004 17028 17169 I litert  : [dispatch_delegate.cc:129] DispatchDelegate::Initialize prefill_128"
    private val dispatchDecode = "1795196298.005 17028 17169 I litert  : [dispatch_delegate.cc:129] DispatchDelegate::Initialize decode"
    private val noRuntime = "1795196298.006 17028 17169 E litert  : [dispatch_delegate.cc:147] Failed to create a dispatch delegate kernel: No usable Dispatch runtime found"
    private val noHooks = "1795196298.007 17028 17169 E litert  : [compiled_model.cc:1224] Failed to get hooks from accelerator: 3"
    private val auxOnCpu = "1795196298.003 17028 17169 I native  : Section TF_LITE_AUX executed on CPU"
    private val embedderOnCpu = "1795196298.003 17028 17169 I native  : Section TF_LITE_EMBEDDER executed on CPU"

    private fun ev(
        requested: TargetBackend,
        libs: Set<String> = npuLibs,
        log: List<String> = listOf(dispatchPrefill, dispatchDecode),
        init: Boolean = true,
        inference: Boolean = true,
        error: String? = null,
        runtime: String = "0.19.1"
    ) = ExecutionEvidence(requested, init, inference, libs, log, error, runtime)

    private fun classify(e: ExecutionEvidence) = BackendClassifier.classify(e)

    // ---- the one positive NPU case ----

    @Test fun confirmedNpuExecution() {
        val v = classify(ev(TargetBackend.NPU))
        assertEquals(ActualBackend.NPU_CONFIRMED, v.actual)
        assertEquals(TargetBackend.NPU, v.requested)
    }

    @Test fun gemma4CacheSuffixedSignaturesAreMainGraph() {
        // Exact signature names logged by gemma-4-E2B-it_Google_Tensor_G6 on the Pixel 11 Pro,
        // which the tachyon service independently confirmed ran on the NPU.
        val log = listOf("decode_cache_640", "decode_cache_4096", "prefill_128_cache_640", "verify_cache_640")
            .map { "I litert  : [dispatch_delegate.cc:128] DispatchDelegate::Initialize $it" }
        assertEquals(ActualBackend.NPU_CONFIRMED, classify(ev(TargetBackend.NPU, log = log)).actual)
    }

    @Test fun verifySignatureAloneIsNotDecode() {
        val log = listOf("prefill_128_cache_640", "verify_cache_640")
            .map { "I litert  : [dispatch_delegate.cc:128] DispatchDelegate::Initialize $it" }
        assertEquals(ActualBackend.FALLBACK, classify(ev(TargetBackend.NPU, log = log)).actual)
    }

    // ---- version-aware evidence ----

    @Test fun legacyDispatchRuntimeIsValidated() {
        assertEquals(ActualBackend.NPU_CONFIRMED, classify(ev(TargetBackend.NPU, runtime = "0.18.1")).actual)
    }

    @Test fun unvalidatedRuntimeCannotConfirmNpu() {
        val v = classify(ev(TargetBackend.NPU, runtime = "0.20.0"))
        assertEquals(ActualBackend.FALLBACK, v.actual)
        assertTrue(v.reason, v.reason.contains("not validated"))
    }

    @Test fun unvalidatedRuntimeWithRewordedFailureIsNotConfirmed() {
        // A future runtime keeps the success lines but words its failure differently,
        // so no known failure marker fires. Without the version gate this would be a
        // false NPU_CONFIRMED.
        val log = listOf(dispatchPrefill, dispatchDecode, "E litert  : dispatch backend unavailable (code 7)")
        assertEquals(ActualBackend.FALLBACK, classify(ev(TargetBackend.NPU, log = log, runtime = "0.20.0")).actual)
    }

    @Test fun missingRuntimeVersionCannotConfirmNpu() {
        assertEquals(ActualBackend.FALLBACK, classify(ev(TargetBackend.NPU, runtime = "")).actual)
    }

    @Test fun versionGateDoesNotAffectCpuOrGpu() {
        assertEquals(ActualBackend.CPU_CONFIRMED, classify(ev(TargetBackend.CPU, runtime = "0.20.0")).actual)
    }

    @Test fun helperSectionsOnCpuDoNotDemoteMainGraphNpu() {
        val v = classify(ev(TargetBackend.NPU, log = listOf(auxOnCpu, embedderOnCpu, dispatchPrefill, dispatchDecode)))
        assertEquals(ActualBackend.NPU_CONFIRMED, v.actual)
    }

    // ---- requested / loaded / answered is never enough ----

    @Test fun silentCpuFallbackIsNotReportedAsNpu() {
        // Inference succeeded, NPU requested, but no dispatch evidence at all.
        val v = classify(ev(TargetBackend.NPU, libs = cpuOnlyLibs, log = emptyList()))
        assertEquals(ActualBackend.FALLBACK, v.actual)
    }

    @Test fun missingDispatchLibrary() {
        val v = classify(ev(TargetBackend.NPU, libs = npuLibs - BackendClassifier.NPU_DISPATCH_LIB))
        assertEquals(ActualBackend.FALLBACK, v.actual)
        assertTrue(v.reason, v.reason.contains(BackendClassifier.NPU_DISPATCH_LIB))
    }

    @Test fun invalidDispatchLibraryReportedByRuntime() {
        // Library present but unusable: the runtime says so even though it is mapped.
        val v = classify(ev(TargetBackend.NPU, log = listOf(dispatchPrefill, dispatchDecode, noRuntime)))
        assertEquals(ActualBackend.FALLBACK, v.actual)
        assertTrue(v.reason, v.reason.contains("No usable Dispatch runtime"))
    }

    @Test fun acceleratorHooksUnavailable() {
        val v = classify(ev(TargetBackend.NPU, log = listOf(dispatchPrefill, dispatchDecode, noHooks)))
        assertEquals(ActualBackend.FALLBACK, v.actual)
    }

    @Test fun npuUnavailableVendorRuntimeNotLoaded() {
        val v = classify(ev(TargetBackend.NPU, libs = npuLibs - BackendClassifier.NPU_VENDOR_LIB))
        assertEquals(ActualBackend.FALLBACK, v.actual)
        assertTrue(v.reason, v.reason.contains(BackendClassifier.NPU_VENDOR_LIB))
    }

    @Test fun onlyPrefillDispatchedIsNotMainGraphNpu() {
        val v = classify(ev(TargetBackend.NPU, log = listOf(dispatchPrefill)))
        assertEquals(ActualBackend.FALLBACK, v.actual)
        assertTrue(v.reason, v.reason.contains("decode=false"))
    }

    @Test fun googleTensorRequestFollowsTheSameRules() {
        assertEquals(ActualBackend.FALLBACK, classify(ev(TargetBackend.GOOGLE_TENSOR, libs = cpuOnlyLibs, log = emptyList())).actual)
        assertEquals(ActualBackend.NPU_CONFIRMED, classify(ev(TargetBackend.GOOGLE_TENSOR)).actual)
    }

    // ---- failures ----

    @Test fun runtimeInitialisationFailure() {
        val v = classify(ev(TargetBackend.NPU, init = false, inference = false, error = "Failed to create engine"))
        assertEquals(ActualBackend.FAILED, v.actual)
    }

    @Test fun unsupportedAotModelFailsInitialisation() {
        val v = classify(ev(TargetBackend.NPU, init = false, inference = false,
            error = "UNKNOWN: ERROR: llm_litert_npu_compiled_model_executor.cc:3458 Failed to allocate tensors"))
        assertEquals(ActualBackend.FAILED, v.actual)
    }

    @Test fun modelHashMismatchFailsInitialisation() {
        val v = classify(ev(TargetBackend.NPU, init = false, inference = false,
            error = "Model gemma3-1b-g6 rejected (mismatch)"))
        assertEquals(ActualBackend.FAILED, v.actual)
    }

    @Test fun inferenceFailureAfterNpuInit() {
        assertEquals(ActualBackend.FAILED, classify(ev(TargetBackend.NPU, inference = false, error = "timeout")).actual)
    }

    // ---- CPU and GPU ----

    @Test fun cpuIsConfirmedWithoutAcceleratorEvidence() {
        assertEquals(ActualBackend.CPU_CONFIRMED, classify(ev(TargetBackend.CPU, libs = cpuOnlyLibs, log = emptyList())).actual)
    }

    @Test fun cpuSuccessIsNeverReportedAsAnAccelerator() {
        val v = classify(ev(TargetBackend.CPU))   // even with NPU libs mapped
        assertEquals(ActualBackend.CPU_CONFIRMED, v.actual)
    }

    // Lines logged on the Pixel 11 Pro by a real OpenCL GPU run (2026-11-20).
    private val gpuDevice = "1795199082.003 16138 16138 I litert  : [gpu_environment.cc:257] Created OpenCL device from provided device id and platform id."
    private val gpuEnv = "1795199082.004 16138 16138 I litert  : [gpu_environment.h:155] Created LiteRT GpuEnvironment."
    private val gpuDelegate = "1795199082.458 16138 16138 I native  : I0000 delegate_kernel.cc:1015] Initializing OpenCL-based API from serialized data."
    private val gpuLibs = cpuOnlyLibs + "libOpenCL.so" + "libPVROCL.so"

    @Test fun gpuConfirmedOnRealOpenClEvidence() {
        val v = classify(ev(TargetBackend.GPU, libs = gpuLibs, log = listOf(gpuDevice, gpuEnv, gpuDelegate)))
        assertEquals(ActualBackend.GPU_CONFIRMED, v.actual)
    }

    @Test fun gpuWithoutDriverIsFallback() {
        assertEquals(ActualBackend.FALLBACK, classify(ev(TargetBackend.GPU, libs = cpuOnlyLibs, log = listOf(gpuEnv, gpuDelegate))).actual)
    }

    @Test fun gpuDriverLoadedButNoEnvironmentIsFallback() {
        assertEquals(ActualBackend.FALLBACK, classify(ev(TargetBackend.GPU, libs = gpuLibs, log = emptyList())).actual)
    }

    @Test fun gpuEnvironmentWithoutDelegateIsFallback() {
        val v = classify(ev(TargetBackend.GPU, libs = gpuLibs, log = listOf(gpuEnv)))
        assertEquals(ActualBackend.FALLBACK, v.actual)
    }

    @Test fun gpuReportedFallbackIsFallback() {
        val v = classify(ev(TargetBackend.GPU, libs = gpuLibs,
            log = listOf(gpuEnv, gpuDelegate, "W litert : GPU delegate failed to apply; falling back to CPU")))
        assertEquals(ActualBackend.FALLBACK, v.actual)
    }

    // ---- real NPU failures observed with LiteRT-LM 0.19.1 + npu-runtime 2.3.2 ----

    @Test fun dispatchAbiMismatchIsFallbackNotNpu() {
        // Library found and loaded, both signatures "initialised", but the core cannot
        // bind the dispatch interface: this must never read as NPU execution.
        val log = listOf(
            "I litert  : [litert_dispatch.cc:208] Loading shared library: /data/app/x/lib/arm64/libLiteRtDispatch_GoogleTensor.so",
            dispatchPrefill,
            "E litert  : └ Could not load symbol LiteRtDispatchQueryInterface: undefined symbol: LiteRtDispatchQueryInterface.",
            noRuntime,
            dispatchDecode
        )
        val v = classify(ev(TargetBackend.NPU, log = log))
        assertEquals(ActualBackend.FALLBACK, v.actual)
        assertTrue(v.reason, v.reason.contains("LiteRtDispatchQueryInterface"))
    }

    @Test fun jitModelWithoutCompilerPluginIsFallback() {
        val log = listOf(
            "W litert  : [compiler_plugin.cc:192] Vendor library exports legacy symbol 'LiteRtCreateCompilerPlugin'",
            "W litert  : [compiled_model.cc:1628] Failed to apply compiler plugins: No compiler plugin found"
        )
        val v = classify(ev(TargetBackend.NPU, libs = cpuOnlyLibs, log = log))
        assertEquals(ActualBackend.FALLBACK, v.actual)
        assertTrue(v.reason, v.reason.contains("compiler plugin"))
    }

    @Test fun autoIsNeverClassifiedDirectly() {
        assertNotEquals(ActualBackend.NPU_CONFIRMED, classify(ev(TargetBackend.AUTO)).actual)
    }
}
