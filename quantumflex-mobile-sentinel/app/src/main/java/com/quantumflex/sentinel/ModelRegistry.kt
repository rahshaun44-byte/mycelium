package com.quantumflex.sentinel

/**
 * A model the app is allowed to load.
 *
 * [sha256] is the trust anchor: it is compiled into the signed APK, never read from
 * storage, and never taken from the model file or anything stored next to it.
 */
data class ModelSpec(
    val id: String,
    /** Filename under the staging directory (where models are pushed over USB). */
    val stagingFileName: String,
    val sha256: String,
    val sizeBytes: Long
) {
    init {
        require(ModelIntegrityManager.isWellFormedSha256(sha256)) { "Malformed pinned SHA-256 for model $id" }
        require(ID_RE.matches(id)) { "Malformed model id: $id" }
        require(sizeBytes > 0) { "Non-positive pinned size for model $id" }
    }

    private companion object {
        val ID_RE = Regex("^[a-z0-9][a-z0-9-]{0,63}$")
    }
}

/** The complete set of loadable models. A model absent from here cannot be loaded. */
object ModelRegistry {

    val MOBILE_ACTIONS = ModelSpec(
        id = "mobile-actions",
        stagingFileName = "mobile-actions_q8_ekv1024.litertlm",
        sha256 = "510c8257d1f9d12b5be630b5d6a593732e10896e9ee0b3f3d20b2eebff8e1b13",
        sizeBytes = 284_426_240L
    )

    /** Gemma 3 1B IT, int8, AOT-compiled for the Tensor G6 NPU. */
    val GEMMA3_1B_G6 = ModelSpec(
        id = "gemma3-1b-g6",
        stagingFileName = "Gemma3-1B-IT_int8_aot_ekv4096_G6.litertlm",
        sha256 = "de1caa5ed962eb99b8a3da63423085bfe39f2db09f66e226db523cf3a7126f55",
        sizeBytes = 2_110_160_272L
    )

    val ALL: List<ModelSpec> = listOf(MOBILE_ACTIONS, GEMMA3_1B_G6)

    fun byId(id: String): ModelSpec? = ALL.firstOrNull { it.id == id }
}
