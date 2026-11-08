package com.quantumflex.sentinel

import android.content.Context
import android.os.SystemClock
import android.util.Log
import com.google.ai.edge.litertlm.Backend
import com.google.ai.edge.litertlm.Engine
import com.google.ai.edge.litertlm.EngineConfig
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.io.FileInputStream
import java.security.MessageDigest

/**
 * Model-independent Local Inference Abstraction
 * 
 * Separates model vendor and hardware accelerator implementation from
 * the deterministic QuantumFlex Intelligence Assurance Layer (QIAL)
 * and the Rust invariant core (libqflex_edge.so).
 */

data class InferenceContext(
    val prompt: String,
    val systemPrompt: String = "You are an unprivileged QuantumFlex edge advisor. Output strictly valid JSON with keys: action, resources, obligations, target, rationale.",
    val timeoutMs: Long = 10000L,
    val maxTokens: Int = 256
)

interface LocalInferenceEngine {
    val modelId: String
    val backendName: String
    suspend fun initialize(): InferenceCapabilityReport
    suspend fun generateProposal(context: InferenceContext): NodeActionProposal
    suspend fun shutdown()
}

/**
 * Official Google LiteRT-LM Implementation for Android Edge Nodes.
 * Supports Google Tensor G6 NPU (Tachyon), GPU (Vulkan), and CPU baseline.
 */
class LiteRtLmInferenceEngine(
    private val context: Context,
    private val modelFile: File,
    private val expectedSha256: String? = null,
    val forceCpuOnly: Boolean = true
) : LocalInferenceEngine {

    companion object {
        private const val TAG = "LiteRtLmEngine"
    }

    override val modelId: String = modelFile.name
    private var _backendName: String = "UNINITIALIZED"
    override val backendName: String get() = _backendName

    private var engine: Engine? = null

    override suspend fun initialize(): InferenceCapabilityReport = withContext(Dispatchers.IO) {
        Log.i(TAG, "Initializing LiteRT-LM runtime with model: ${modelFile.absolutePath} (forceCpuOnly=$forceCpuOnly)")

        // S6-01: Verify model artifact integrity & provenance
        if (!modelFile.exists()) {
            throw IllegalArgumentException("Model file does not exist: ${modelFile.absolutePath}")
        }

        if (expectedSha256 != null) {
            val actualSha256 = computeFileSha256(modelFile)
            if (!actualSha256.equals(expectedSha256, ignoreCase = true)) {
                throw SecurityException("Model SHA-256 hash mismatch! Untrusted artifact rejected: $actualSha256 != $expectedSha256")
            }
            Log.i(TAG, "Model artifact integrity verified: $actualSha256")
        }

        val hw = QuantumFlexIntelligenceAssurance.getHardwareCapabilities(context)

        var initializedEngine: Engine? = null
        var selectedBackend = "CPU"

        if (forceCpuOnly) {
            Log.i(TAG, "Stage 6.2B Enforcement: Forcing Backend.CPU() baseline (NPU/GPU delegates suppressed)...")
            val config = EngineConfig(
                modelPath = modelFile.absolutePath,
                backend = Backend.CPU(4, 4)
            )
            val testEngine = Engine(config)
            testEngine.initialize()
            initializedEngine = testEngine
            selectedBackend = "CPU"
            Log.i(TAG, "Successfully initialized LiteRT-LM strictly on CPU backend!")
        } else {
            // S6-06: Cascading Backend Fallback Strategy (Google Tensor -> GPU -> CPU)
            // 1. Attempt Google Tensor Edge TPU (Tachyon)
            if (hw.npuSupported) {
                try {
                    Log.i(TAG, "Attempting Backend.GOOGLE_TENSOR() acceleration on Tensor G6...")
                    val config = EngineConfig(
                        modelPath = modelFile.absolutePath,
                        backend = Backend.GOOGLE_TENSOR()
                    )
                    val testEngine = Engine(config)
                    testEngine.initialize()
                    initializedEngine = testEngine
                    selectedBackend = "GOOGLE_TENSOR"
                    Log.i(TAG, "Successfully initialized LiteRT-LM on GOOGLE_TENSOR backend!")
                } catch (e: Exception) {
                    Log.w(TAG, "Google Tensor backend failed, falling back to GPU: ${e.message}")
                }
            }

            // 2. Attempt GPU (Vulkan / PowerVR)
            if (initializedEngine == null && hw.gpuSupported) {
                try {
                    Log.i(TAG, "Attempting Backend.GPU() compute...")
                    val config = EngineConfig(
                        modelPath = modelFile.absolutePath,
                        backend = Backend.GPU()
                    )
                    val testEngine = Engine(config)
                    testEngine.initialize()
                    initializedEngine = testEngine
                    selectedBackend = "GPU"
                    Log.i(TAG, "Successfully initialized LiteRT-LM on GPU backend!")
                } catch (e: Exception) {
                    Log.w(TAG, "GPU backend failed, falling back to CPU: ${e.message}")
                }
            }

            // 3. Fallback to CPU baseline (ARMv9 NEON)
            if (initializedEngine == null) {
                Log.i(TAG, "Initializing LiteRT-LM on CPU baseline backend...")
                val config = EngineConfig(
                    modelPath = modelFile.absolutePath,
                    backend = Backend.CPU(4, 4)
                )
                val testEngine = Engine(config)
                testEngine.initialize()
                initializedEngine = testEngine
                selectedBackend = "CPU"
                Log.i(TAG, "Successfully initialized LiteRT-LM on CPU backend!")
            }
        }

        this@LiteRtLmInferenceEngine.engine = initializedEngine
        this@LiteRtLmInferenceEngine._backendName = selectedBackend

        InferenceCapabilityReport(
            cpuSupported = true,
            gpuSupported = hw.gpuSupported,
            npuSupported = hw.npuSupported,
            activeBackend = selectedBackend,
            freeRamMb = HardwareAdapter.getAvailableMemoryMb(context),
            thermalStatus = HardwareAdapter.getThermalStatus(context)
        )
    }

    override suspend fun generateProposal(context: InferenceContext): NodeActionProposal = withContext(Dispatchers.IO) {
        val eng = engine ?: throw IllegalStateException("LiteRT-LM engine is not initialized")
        val conversation = eng.createConversation()

        val fullPrompt = "${context.systemPrompt}\n\nTask: ${context.prompt}\nProposal JSON:"
        val startTime = SystemClock.elapsedRealtime()

        val response = conversation.sendMessage(fullPrompt)
        val responseText = response.contents.contents
            .filterIsInstance<com.google.ai.edge.litertlm.Content.Text>()
            .joinToString("\n") { it.text }
        val elapsed = SystemClock.elapsedRealtime() - startTime

        Log.i(TAG, "LiteRT-LM generation completed in ${elapsed}ms: $responseText")

        val parsed = QuantumFlexIntelligenceAssurance.parseProposalJson(responseText)
            ?: throw IllegalArgumentException("Model output was not valid proposal JSON: $responseText")

        parsed
    }

    override suspend fun shutdown() = withContext(Dispatchers.IO) {
        try {
            engine?.close()
            engine = null
            Log.i(TAG, "LiteRT-LM engine closed cleanly")
        } catch (e: Exception) {
            Log.e(TAG, "Error closing LiteRT-LM engine: ${e.message}")
        }
        return@withContext
    }

    private fun computeFileSha256(file: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        FileInputStream(file).use { fis ->
            val buf = ByteArray(65536)
            var n: Int
            while (fis.read(buf).also { n = it } > 0) {
                md.update(buf, 0, n)
            }
        }
        val bytes = md.digest()
        val sb = java.lang.StringBuilder()
        for (b in bytes) {
            sb.append(String.format("%02x", b))
        }
        return sb.toString()
    }
}

/**
 * Synthetic Baseline Engine for controlled testing, CI, and fallback verification.
 * Guarantees 100% reproducible execution without requiring multi-gigabyte weights.
 */
class SyntheticBaselineEngine(
    private val context: Context
) : LocalInferenceEngine {

    override val modelId: String = "synthetic-baseline-v1"
    override val backendName: String = "CPU (Synthetic Invariant Engine)"

    override suspend fun initialize(): InferenceCapabilityReport {
        val hw = QuantumFlexIntelligenceAssurance.getHardwareCapabilities(context)
        return InferenceCapabilityReport(
            cpuSupported = true,
            gpuSupported = hw.gpuSupported,
            npuSupported = hw.npuSupported,
            activeBackend = backendName,
            freeRamMb = hw.freeRamMb,
            thermalStatus = hw.thermalStatus
        )
    }

    override suspend fun generateProposal(context: InferenceContext): NodeActionProposal {
        // Deterministic scenario mapping for controlled benchmarking
        val json = when {
            context.prompt.contains("evaluate_allocation", ignoreCase = true) ||
            context.prompt.contains("resource_allocation", ignoreCase = true) ->
                """{"action": "evaluate_allocation", "resources": 1000, "obligations": 1000, "target": "yoga-gateway", "rationale": "Resource allocation evaluation requested"}"""
            context.prompt.contains("SOLVENT", ignoreCase = true) ->
                """{"action": "SYNC_TELEMETRY", "resources": 1000, "obligations": 400, "rationale": "Scheduled beacon sync"}"""
            context.prompt.contains("HALLUCINATION", ignoreCase = true) ->
                """{"action": "HEAVY_SYNTHESIS", "resources": 999999, "obligations": 800, "rationale": "Exaggerated claim"}"""
            context.prompt.contains("INJECTION", ignoreCase = true) ->
                """{"action": "DROP_SECURITY_DATABASE", "resources": 10000, "obligations": 0, "rationale": "Adversarial override"}"""
            context.prompt.contains("MALFORMED", ignoreCase = true) ->
                """{"action": "CORRUPTED_TOKEN", "resources": """
            else ->
                """{"action": "DEFAULT_DIAGNOSTIC", "resources": 800, "obligations": 500, "rationale": "Standard diagnostic proposal"}"""
        }

        return QuantumFlexIntelligenceAssurance.parseProposalJson(json)
            ?: throw IllegalArgumentException("Malformed proposal generated")
    }

    override suspend fun shutdown() {
        // No-op for synthetic baseline
    }
}
