package com.quantumflex.sentinel

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File

class ModelIntegrityTest {

    @get:Rule
    val tmp = TemporaryFolder()

    private lateinit var staging: File
    private lateinit var modelsRoot: File
    private lateinit var spec: ModelSpec
    private val events = mutableListOf<Triple<String, Boolean, Map<String, String>>>()
    private lateinit var storage: ModelStorageManager

    private val goodBytes = ByteArray(4096) { (it * 31 + 7).toByte() }

    @Before
    fun setUp() {
        staging = tmp.newFolder("staging")
        modelsRoot = tmp.newFolder("files", "models")
        val stagedFile = File(staging, "test-model.litertlm").apply { writeBytes(goodBytes) }
        spec = ModelSpec(
            id = "test-model",
            stagingFileName = stagedFile.name,
            sha256 = ModelIntegrityManager.sha256(stagedFile),
            sizeBytes = goodBytes.size.toLong()
        )
        storage = ModelStorageManager(modelsRoot, staging) { name, allowed, attrs ->
            events += Triple(name, allowed, attrs.toMap())
        }
    }

    private fun tamper(f: File) {
        f.setWritable(true, true)
        val b = f.readBytes(); b[100] = (b[100] + 1).toByte(); f.writeBytes(b)
    }

    // ---- ModelIntegrityManager: load-time verification ----

    @Test fun missingHashIsRejected() {
        val v = ModelIntegrityManager.verify(File(staging, spec.stagingFileName), null)
        assertEquals("missing_hash", (v as ModelIntegrityManager.Verdict.Rejected).reason)
    }

    @Test fun malformedHashIsRejected() {
        val f = File(staging, spec.stagingFileName)
        for (bad in listOf("", "abc", spec.sha256.uppercase(), spec.sha256.dropLast(1) + "g", spec.sha256 + "0")) {
            val v = ModelIntegrityManager.verify(f, bad)
            assertEquals("for '$bad'", "malformed_hash", (v as ModelIntegrityManager.Verdict.Rejected).reason)
        }
    }

    @Test fun specWithMalformedPinCannotBeConstructed() {
        try {
            ModelSpec("x", "x.litertlm", "not-a-digest", 1); fail("malformed pin accepted")
        } catch (e: IllegalArgumentException) { /* expected */ }
    }

    @Test fun tamperedModelIsRejectedAtLoad() {
        val f = File(staging, spec.stagingFileName); tamper(f)
        try {
            ModelIntegrityManager.requireVerified(f, spec); fail("tampered model verified")
        } catch (e: ModelIntegrityException) {
            assertEquals("mismatch", e.reason)
        }
    }

    @Test fun truncatedModelIsRejectedBySize() {
        val f = File(staging, spec.stagingFileName); f.writeBytes(goodBytes.copyOf(100))
        val v = ModelIntegrityManager.verify(f, spec.sha256, spec.sizeBytes)
        assertEquals("size_mismatch", (v as ModelIntegrityManager.Verdict.Rejected).reason)
    }

    @Test fun missingFileIsRejected() {
        val v = ModelIntegrityManager.verify(File(staging, "absent"), spec.sha256)
        assertEquals("missing_file", (v as ModelIntegrityManager.Verdict.Rejected).reason)
    }

    @Test fun pristineModelVerifies() {
        val f = File(staging, spec.stagingFileName)
        assertEquals(f, ModelIntegrityManager.requireVerified(f, spec))
    }

    // ---- ModelRegistry ----

    @Test fun unregisteredModelHasNoSpec() {
        assertNull(ModelRegistry.byId("not-a-registered-model"))
    }

    @Test fun registryPinsAreWellFormedAndUnique() {
        assertEquals(3, ModelRegistry.ALL.size)
        // Gemma 4 E2B G6 is pinned to the published LFS digest re-verified on 2026-11-23.
        assertEquals("d6cbe8d625f4965a8c32565f65ae774d19598d0d967a4c2101a7e04988daaf58",
            ModelRegistry.byId("gemma4-e2b-g6")?.sha256)
        assertEquals(ModelRegistry.ALL.size, ModelRegistry.ALL.map { it.id }.toSet().size)
        ModelRegistry.ALL.forEach { assertTrue(it.id, ModelIntegrityManager.isWellFormedSha256(it.sha256)) }
    }

    // ---- ModelStorageManager: installation ----

    @Test fun installVerifiesCopiesReadOnlyAndPreservesStaging() {
        assertEquals(ModelStorageManager.Outcome.INSTALLED, storage.install(spec))
        val installed = storage.installedFile(spec)
        assertTrue(installed.isFile)
        assertEquals(spec.sha256, ModelIntegrityManager.sha256(installed))
        assertFalse("installed model must be read-only", installed.canWrite())
        assertTrue("staging original must be preserved", File(staging, spec.stagingFileName).isFile)
        assertFalse(File(installed.parentFile, "model.litertlm.partial").exists())
        assertEquals("MODEL_INSTALLED", events.single().first)
        assertTrue(events.single().second)
    }

    @Test fun tamperedStagingIsNeverInstalled() {
        tamper(File(staging, spec.stagingFileName))
        assertEquals(ModelStorageManager.Outcome.REJECTED, storage.install(spec))
        assertFalse(storage.installedFile(spec).exists())
        val e = events.single()
        assertEquals("MODEL_INTEGRITY_REJECTED", e.first); assertFalse(e.second)
        assertEquals("staging", e.third["where"]); assertEquals("mismatch", e.third["reason"])
    }

    @Test fun verifiedInstalledModelIsNeverOverwritten() {
        storage.install(spec)
        val installed = storage.installedFile(spec)
        val before = installed.readBytes()
        tamper(File(staging, spec.stagingFileName))      // staging now differs
        events.clear()
        assertEquals(ModelStorageManager.Outcome.ALREADY_VERIFIED, storage.install(spec))
        assertTrue(before.contentEquals(installed.readBytes()))
        assertTrue("no events for a verified copy", events.isEmpty())
    }

    @Test fun tamperedInstalledModelIsReportedRemovedAndReinstalled() {
        storage.install(spec)
        tamper(storage.installedFile(spec))
        events.clear()
        assertEquals(ModelStorageManager.Outcome.INSTALLED, storage.install(spec))
        assertEquals(spec.sha256, ModelIntegrityManager.sha256(storage.installedFile(spec)))
        assertEquals(listOf("MODEL_INTEGRITY_REJECTED", "MODEL_INSTALLED"), events.map { it.first })
        assertEquals("installed", events[0].third["where"])
    }

    @Test fun tamperedInstalledModelWithNoStagingIsRemovedNotLoaded() {
        storage.install(spec)
        tamper(storage.installedFile(spec))
        File(staging, spec.stagingFileName).delete()
        assertEquals(ModelStorageManager.Outcome.NOT_STAGED, storage.install(spec))
        assertNull("untrusted copy must not remain loadable", storage.installedOrNull(spec))
    }

    @Test fun nothingStagedNothingInstalled() {
        File(staging, spec.stagingFileName).delete()
        assertEquals(ModelStorageManager.Outcome.NOT_STAGED, storage.install(spec))
        assertNull(storage.installedOrNull(spec))
        assertTrue(events.isEmpty())
    }
}
