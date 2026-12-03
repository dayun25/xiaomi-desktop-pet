package com.xiaomi.desktoppet

import com.xiaomi.desktoppet.data.PetZipImportResult
import com.xiaomi.desktoppet.data.PetZipImporter
import com.xiaomi.desktoppet.model.ManifestParser
import com.xiaomi.desktoppet.model.PetManifest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.File
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

class PetZipImporterTest {

    private val fakePngBytes = byteArrayOf(
        0x89.toByte(), 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A,
        0x00, 0x00, 0x00, 0x0D, 0x49, 0x48, 0x44, 0x52,
    )

    private fun validManifestJson(petName: String = "奶牛猫", petId: String? = null): String {
        val petIdLine = if (petId != null) "\"pet_id\": \"$petId\"," else ""
        return """
            {
              "version": 1,
              $petIdLine
              "pet_name": "$petName",
              "canvas_size": [256, 256],
              "default_scale": 0.72,
              "icon": "sprites/stand/stand_0.png",
              "states": {
                "stand": {
                  "label": "发呆",
                  "frames": ["sprites/stand/stand_0.png"],
                  "fps": 4.0,
                  "loop": true
                }
              }
            }
        """.trimIndent()
    }

    private fun buildZipBytes(entries: Map<String, ByteArray>): ByteArray {
        val baos = ByteArrayOutputStream()
        ZipOutputStream(baos).use { zos ->
            for ((name, data) in entries) {
                zos.putNextEntry(ZipEntry(name))
                if (!name.endsWith("/")) {
                    zos.write(data)
                }
                zos.closeEntry()
            }
        }
        return baos.toByteArray()
    }

    @Test
    fun importsRootLevelZipAndMergesWithBuiltinDiscoveryAndFileUriResolution() {
        val tempRoot = kotlin.io.path.createTempDirectory("xiaomi_zip_root_test").toFile()
        try {
            val importedRoot = File(tempRoot, "imported_pets")
            val zipBytes = buildZipBytes(
                mapOf(
                    "manifest.json" to validManifestJson(petName = "橘座", petId = "orange_cat").toByteArray(Charsets.UTF_8),
                    "sprites/stand/stand_0.png" to fakePngBytes,
                ),
            )

            val result = PetZipImporter.importFromStream(
                inputStream = ByteArrayInputStream(zipBytes),
                importedPetsRoot = importedRoot,
            )
            assertTrue("Expected Success, got $result", result is PetZipImportResult.Success)
            val success = result as PetZipImportResult.Success
            assertEquals("orange_cat", success.petId)
            assertEquals("橘座", success.petName)
            assertTrue(success.manifest.isImported)
            assertEquals(success.installedDir.absolutePath, success.manifest.localDirPath)

            val resolvedFrame = success.manifest.resolveAssetPath("sprites/stand/stand_0.png")
            assertTrue("Expected file:// prefix, got $resolvedFrame", resolvedFrame.startsWith(PetManifest.FILE_PATH_PREFIX))
            val localFile = File(resolvedFrame.removePrefix(PetManifest.FILE_PATH_PREFIX))
            assertTrue("Resolved local file must exist: ${localFile.absolutePath}", localFile.isFile)

            // Verify merged discovery with built-in repository assets
            val assetsDirPath = System.getProperty("xiaomi.repo.assets.dir")
                ?: File("../assets").absolutePath
            val entries = ManifestParser.discoverEntries(File(assetsDirPath), importedRoot)
            val importedEntry = entries.firstOrNull { it.petId == "orange_cat" }
            assertNotNull("Expected orange_cat in merged entries", importedEntry)
            assertTrue(importedEntry!!.isImported)
            assertEquals(success.installedDir.absolutePath, importedEntry.localDirPath)
            assertTrue(entries.any { it.petId == "xiaomi" && !it.isImported })
            assertTrue(entries.any { it.petId == "xiaohui" && !it.isImported })

            // Verify listImportedPetDirs & deleteImportedPet
            val listed = PetZipImporter.listImportedPetDirs(importedRoot)
            assertEquals(listOf("orange_cat"), listed.map { it.name })
            assertFalse("Traversal delete must fail", PetZipImporter.deleteImportedPet(importedRoot, "../imported_pets"))
            assertTrue(PetZipImporter.deleteImportedPet(importedRoot, "orange_cat"))
            assertTrue(PetZipImporter.listImportedPetDirs(importedRoot).isEmpty())
        } finally {
            tempRoot.deleteRecursively()
        }
    }

    @Test
    fun importsSingleNestedFolderZipIgnoringMacOsMetadataAndResolvesBuiltinIdConflicts() {
        val tempRoot = kotlin.io.path.createTempDirectory("xiaomi_zip_nested_test").toFile()
        try {
            val importedRoot = File(tempRoot, "imported_pets")
            val nestedZip = buildZipBytes(
                mapOf(
                    "__MACOSX/._xiaomi" to byteArrayOf(1, 2, 3),
                    "xiaomi/manifest.json" to validManifestJson(petName = "山寨小咪", petId = "xiaomi").toByteArray(Charsets.UTF_8),
                    "xiaomi/sprites/stand/stand_0.png" to fakePngBytes,
                ),
            )

            // First import conflicts with built-in "xiaomi" -> becomes "custom_xiaomi"
            val first = PetZipImporter.importFromStream(
                inputStream = ByteArrayInputStream(nestedZip),
                importedPetsRoot = importedRoot,
                builtinPetIds = setOf("xiaomi", "xiaohui"),
            )
            assertTrue("Expected Success, got $first", first is PetZipImportResult.Success)
            val firstSuccess = first as PetZipImportResult.Success
            assertEquals("custom_xiaomi", firstSuccess.petId)
            assertEquals("山寨小咪", firstSuccess.petName)
            assertTrue(File(firstSuccess.installedDir, "manifest.json").isFile)

            // Second import of same zip conflicts with both built-in & existing -> "custom_xiaomi_2"
            val second = PetZipImporter.importFromStream(
                inputStream = ByteArrayInputStream(nestedZip),
                importedPetsRoot = importedRoot,
                builtinPetIds = setOf("xiaomi", "xiaohui"),
            )
            assertTrue("Expected Success, got $second", second is PetZipImportResult.Success)
            assertEquals("custom_xiaomi_2", (second as PetZipImportResult.Success).petId)
        } finally {
            tempRoot.deleteRecursively()
        }
    }

    @Test
    fun blocksZipSlipAttacksAndCleansUpTempDirectory() {
        val tempRoot = kotlin.io.path.createTempDirectory("xiaomi_zip_slip_test").toFile()
        try {
            val importedRoot = File(tempRoot, "imported_pets")
            val evilPayloads = listOf(
                "../escaped.txt",
                "folder/../../escaped.txt",
                "/etc/passwd",
                "C:\\Windows\\evil.txt",
            )
            for (evilEntry in evilPayloads) {
                val evilZip = buildZipBytes(
                    mapOf(
                        evilEntry to "evil".toByteArray(),
                        "manifest.json" to validManifestJson().toByteArray(Charsets.UTF_8),
                        "sprites/stand/stand_0.png" to fakePngBytes,
                    ),
                )
                val result = PetZipImporter.importFromStream(
                    inputStream = ByteArrayInputStream(evilZip),
                    importedPetsRoot = importedRoot,
                )
                assertTrue("Expected Zip-Slip Failure for $evilEntry, got $result", result is PetZipImportResult.Failure)
                val msg = (result as PetZipImportResult.Failure).message
                assertTrue("Expected Zip-Slip message, got: $msg", msg.contains("非法路径") || msg.contains("Zip-Slip"))
                assertFalse(File(tempRoot, "escaped.txt").exists())
            }

            // Ensure no stray temp dirs left behind
            val remaining = importedRoot.listFiles().orEmpty()
            assertTrue("Expected no leftover files/temp dirs, found ${remaining.map { it.name }}", remaining.isEmpty())
        } finally {
            tempRoot.deleteRecursively()
        }
    }

    @Test
    fun enforcesSizeLimitFileCountLimitAndMissingStandFrameValidation() {
        val tempRoot = kotlin.io.path.createTempDirectory("xiaomi_zip_limits_test").toFile()
        try {
            val importedRoot = File(tempRoot, "imported_pets")

            // 1. Missing stand frame file in zip
            val missingFrameZip = buildZipBytes(
                mapOf(
                    "manifest.json" to validManifestJson(petName = "缺帧猫").toByteArray(Charsets.UTF_8),
                ),
            )
            val missingResult = PetZipImporter.importFromStream(
                inputStream = ByteArrayInputStream(missingFrameZip),
                importedPetsRoot = importedRoot,
            )
            assertTrue(missingResult is PetZipImportResult.Failure)

            // 2. Exceeds maxExtractedBytes limit
            val bigZip = buildZipBytes(
                mapOf(
                    "manifest.json" to validManifestJson(petName = "胖猫").toByteArray(Charsets.UTF_8),
                    "sprites/stand/stand_0.png" to ByteArray(2048) { 1 },
                ),
            )
            val sizeResult = PetZipImporter.importFromStream(
                inputStream = ByteArrayInputStream(bigZip),
                importedPetsRoot = importedRoot,
                maxExtractedBytes = 1024L,
            )
            assertTrue(sizeResult is PetZipImportResult.Failure)
            assertTrue((sizeResult as PetZipImportResult.Failure).message.contains("大小超过限制"))

            // 3. Exceeds maxFileCount limit
            val manyFiles = LinkedHashMap<String, ByteArray>()
            manyFiles["manifest.json"] = validManifestJson(petName = "多图猫").toByteArray(Charsets.UTF_8)
            for (i in 0 until 5) {
                manyFiles["sprites/stand/stand_$i.png"] = fakePngBytes
            }
            val countResult = PetZipImporter.importFromStream(
                inputStream = ByteArrayInputStream(buildZipBytes(manyFiles)),
                importedPetsRoot = importedRoot,
                maxFileCount = 3,
            )
            assertTrue(countResult is PetZipImportResult.Failure)
            assertTrue((countResult as PetZipImportResult.Failure).message.contains("文件数量超过限制"))

            // Temp directories are always cleaned up on failure
            assertTrue(importedRoot.listFiles().orEmpty().isEmpty())
        } finally {
            tempRoot.deleteRecursively()
        }
    }
}
