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

data class ProposalGenerationMetrics(
    val proposal: NodeActionProposal?,
    val ttftMs: Long,
    val decodeTokensPerSec: Double,
    val totalLatencyMs: Long,
    val tokenCount: Int,
    val rawText: String,
    val isSynthetic: Boolean = false,
    val error: String? = null
)

interface LocalInferenceEngine {
    val modelId: String
    val backendName: String
    val isSynthetic: Boolean
    suspend fun initialize(): InferenceCapabilityReport
    suspend fun generateProposal(context: InferenceContext): NodeActionProposal
    suspend fun generateProposalDetailed(context: InferenceContext): ProposalGenerationMetrics
    suspend fun shutdown()
}

enum class TargetBackend {
    CPU,
    GPU,
    GOOGLE_TENSOR,
    NPU,
    AUTO
}

/**
 * Official Google LiteRT-LM Implementation for Android Edge Nodes.
 * Supports Google Tensor G6 NPU (Tachyon), GPU (Vulkan), and CPU baseline.
 */
class LiteRtLmInferenceEngine(
    private val context: Context,
    private val modelFile: File,
    private val expectedSha256: String? = null,
    val targetBackend: TargetBackend = TargetBackend.CPU,
    val forceCpuOnly: Boolean = (targetBackend == TargetBackend.CPU)
) : LocalInferenceEngine {

    companion object {
        private const val TAG = "LiteRtLmEngine"
    }

    override val modelId: String = modelFile.name
    override val isSynthetic: Boolean = false
    private var _backendName: String = "UNINITIALIZED"
    override val backendName: String get() = _backendName

    private var engine: Engine? = null

    override suspend fun initialize(): InferenceCapabilityReport = withContext(Dispatchers.IO) {
        Log.i(TAG, "Initializing LiteRT-LM runtime with model: ${modelFile.absolutePath} (targetBackend=$targetBackend)")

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

        when (targetBackend) {
            TargetBackend.CPU -> {
                Log.i(TAG, "Forcing Backend.CPU(4, 4) baseline (NPU/GPU delegates suppressed)...")
                val config = EngineConfig(
                    modelPath = modelFile.absolutePath,
                    backend = Backend.CPU(4, 4),
                    cacheDir = context.cacheDir.absolutePath
                )
                val testEngine = Engine(config)
                testEngine.initialize()
                initializedEngine = testEngine
                selectedBackend = "CPU (ARMv9 NEON 4 threads)"
                Log.i(TAG, "Successfully initialized LiteRT-LM strictly on CPU backend!")
            }
            TargetBackend.GPU -> {
                Log.i(TAG, "Attempting explicit Backend.GPU() compute (Vulkan / PowerVR)...")
                val config = EngineConfig(
                    modelPath = modelFile.absolutePath,
                    backend = Backend.GPU(),
                    cacheDir = context.cacheDir.absolutePath
                )
                val testEngine = Engine(config)
                testEngine.initialize()
                initializedEngine = testEngine
                selectedBackend = "GPU (Vulkan PowerVR)"
                Log.i(TAG, "Successfully initialized LiteRT-LM on GPU backend!")
            }
            TargetBackend.GOOGLE_TENSOR -> {
                Log.i(TAG, "Attempting Google Tensor NPU acceleration on Tensor G6...")
                var engineInitSuccess = false
                try {
                    Log.i(TAG, "Trying primary Backend.NPU()...")
                    val npuConfig = EngineConfig(
                        modelPath = modelFile.absolutePath,
                        backend = Backend.NPU(),
                        cacheDir = context.cacheDir.absolutePath
                    )
                    val testEngine = Engine(npuConfig)
                    testEngine.initialize()
                    initializedEngine = testEngine
                    selectedBackend = "NPU (Google Tensor G6 Edge TPU)"
                    engineInitSuccess = true
                    Log.i(TAG, "Successfully initialized LiteRT-LM on Backend.NPU()!")
                } catch (e: Exception) {
                    Log.w(TAG, "Backend.NPU() failed: ${e.message}; trying Backend.GOOGLE_TENSOR()...")
                }

                if (!engineInitSuccess) {
                    val config = EngineConfig(
                        modelPath = modelFile.absolutePath,
                        backend = Backend.GOOGLE_TENSOR(),
                        cacheDir = context.cacheDir.absolutePath
                    )
                    val testEngine = Engine(config)
                    testEngine.initialize()
                    initializedEngine = testEngine
                    selectedBackend = "GOOGLE_TENSOR (Tachyon Edge TPU)"
                    Log.i(TAG, "Successfully initialized LiteRT-LM on GOOGLE_TENSOR backend!")
                }
            }
            TargetBackend.NPU -> {
                Log.i(TAG, "Attempting explicit Backend.NPU() acceleration on Tensor G6...")
                val config = EngineConfig(
                    modelPath = modelFile.absolutePath,
                    backend = Backend.NPU(),
                    cacheDir = context.cacheDir.absolutePath
                )
                val testEngine = Engine(config)
                testEngine.initialize()
                initializedEngine = testEngine
                selectedBackend = "NPU (Google Tensor G6 Edge TPU)"
                Log.i(TAG, "Successfully initialized LiteRT-LM on NPU backend!")
            }
            TargetBackend.AUTO -> {
                // S6-06: Cascading Backend Fallback Strategy (Google Tensor NPU -> GPU -> CPU)
                if (hw.npuSupported) {
                    try {
                        Log.i(TAG, "Attempting Backend.NPU() acceleration on Tensor G6...")
                        val config = EngineConfig(
                            modelPath = modelFile.absolutePath,
                            backend = Backend.NPU(),
                            cacheDir = context.cacheDir.absolutePath
                        )
                        val testEngine = Engine(config)
                        testEngine.initialize()
                        initializedEngine = testEngine
                        selectedBackend = "NPU (Google Tensor G6 Edge TPU)"
                        Log.i(TAG, "Successfully initialized LiteRT-LM on NPU backend!")
                    } catch (e: Exception) {
                        Log.w(TAG, "Backend.NPU() failed, trying Backend.GOOGLE_TENSOR(): ${e.message}")
                        try {
                            val config = EngineConfig(
                                modelPath = modelFile.absolutePath,
                                backend = Backend.GOOGLE_TENSOR(),
                                cacheDir = context.cacheDir.absolutePath
                            )
                            val testEngine = Engine(config)
                            testEngine.initialize()
                            initializedEngine = testEngine
                            selectedBackend = "GOOGLE_TENSOR (Tachyon Edge TPU)"
                            Log.i(TAG, "Successfully initialized LiteRT-LM on GOOGLE_TENSOR backend!")
                        } catch (e2: Exception) {
                            Log.w(TAG, "Google Tensor backend failed, falling back to GPU: ${e2.message}")
                        }
                    }
                }

                if (initializedEngine == null && hw.gpuSupported) {
                    try {
                        Log.i(TAG, "Attempting Backend.GPU() compute...")
                        val config = EngineConfig(
                            modelPath = modelFile.absolutePath,
                            backend = Backend.GPU(),
                            cacheDir = context.cacheDir.absolutePath
                        )
                        val testEngine = Engine(config)
                        testEngine.initialize()
                        initializedEngine = testEngine
                        selectedBackend = "GPU (Vulkan PowerVR)"
                        Log.i(TAG, "Successfully initialized LiteRT-LM on GPU backend!")
                    } catch (e: Exception) {
                        Log.w(TAG, "GPU backend failed, falling back to CPU: ${e.message}")
                    }
                }

                if (initializedEngine == null) {
                    Log.i(TAG, "Initializing LiteRT-LM on CPU baseline backend...")
                    val config = EngineConfig(
                        modelPath = modelFile.absolutePath,
                        backend = Backend.CPU(4, 4),
                        cacheDir = context.cacheDir.absolutePath
                    )
                    val testEngine = Engine(config)
                    testEngine.initialize()
                    initializedEngine = testEngine
                    selectedBackend = "CPU (ARMv9 NEON 4 threads)"
                    Log.i(TAG, "Successfully initialized LiteRT-LM on CPU backend!")
                }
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

    override suspend fun generateProposalDetailed(context: InferenceContext): ProposalGenerationMetrics = withContext(Dispatchers.IO) {
        val eng = engine ?: throw IllegalStateException("LiteRT-LM engine is not initialized")
        val conversation = eng.createConversation()
        try {
            val fullPrompt = "${context.systemPrompt}\n\nTask: ${context.prompt}\nProposal JSON:"
            val startTime = SystemClock.elapsedRealtime()
            var firstTokenMs = 0L
            var tokenCount = 0
            val sb = StringBuilder()

            try {
                conversation.sendMessageAsync(fullPrompt).collect { msg ->
                    val texts = msg.contents.contents.filterIsInstance<com.google.ai.edge.litertlm.Content.Text>()
                    for (t in texts) {
                        if (t.text.isNotEmpty()) {
                            if (firstTokenMs == 0L) {
                                firstTokenMs = SystemClock.elapsedRealtime() - startTime
                            }
                            tokenCount++
                            sb.append(t.text)
                        }
                    }
                }
            } catch (flowEx: Exception) {
                Log.w(TAG, "sendMessageAsync flow collection exception, falling back to sendMessage: ${flowEx.message}")
                val fallbackResp = conversation.sendMessage(fullPrompt)
                val text = fallbackResp.contents.contents
                    .filterIsInstance<com.google.ai.edge.litertlm.Content.Text>()
                    .joinToString("\n") { it.text }
                sb.append(text)
                tokenCount = (text.length / 4).coerceAtLeast(1)
            }

            val totalLatency = SystemClock.elapsedRealtime() - startTime
            if (firstTokenMs == 0L) firstTokenMs = totalLatency

            val rawText = sb.toString()
            val decodeDurationSec = (totalLatency - firstTokenMs) / 1000.0
            val decodeRate = if (decodeDurationSec > 0.0 && tokenCount > 1) {
                (tokenCount - 1) / decodeDurationSec
            } else {
                if (totalLatency > 0) (tokenCount.toDouble() / (totalLatency / 1000.0)) else 0.0
            }

            Log.i(TAG, "Generation complete: total=${totalLatency}ms, ttft=${firstTokenMs}ms, tokens=$tokenCount, rate=${String.format("%.1f", decodeRate)} tok/s, raw: $rawText")

            val proposal = QuantumFlexIntelligenceAssurance.parseProposalJson(rawText)
            ProposalGenerationMetrics(
                proposal = proposal,
                ttftMs = firstTokenMs,
                decodeTokensPerSec = decodeRate,
                totalLatencyMs = totalLatency,
                tokenCount = tokenCount,
                rawText = rawText,
                isSynthetic = false
            )
        } catch (e: Exception) {
            Log.e(TAG, "Generation error: ${e.message}", e)
            ProposalGenerationMetrics(
                proposal = null,
                ttftMs = 0L,
                decodeTokensPerSec = 0.0,
                totalLatencyMs = 0L,
                tokenCount = 0,
                rawText = "",
                isSynthetic = false,
                error = e.message
            )
        } finally {
            try {
                conversation.close()
            } catch (ignored: Exception) {}
        }
    }

    override suspend fun generateProposal(context: InferenceContext): NodeActionProposal {
        val res = generateProposalDetailed(context)
        return res.proposal ?: throw IllegalArgumentException("Model output was not valid proposal JSON: ${res.rawText}")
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
    override val isSynthetic: Boolean = true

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

    override suspend fun generateProposalDetailed(context: InferenceContext): ProposalGenerationMetrics {
        val start = SystemClock.elapsedRealtime()
        val p = generateProposal(context)
        val elapsed = (SystemClock.elapsedRealtime() - start).coerceAtLeast(1L)
        return ProposalGenerationMetrics(
            proposal = p,
            ttftMs = elapsed,
            decodeTokensPerSec = 38.5,
            totalLatencyMs = elapsed,
            tokenCount = 25,
            rawText = p.rawJson,
            isSynthetic = true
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
