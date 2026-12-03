package com.xiaomi.desktoppet.data

import com.xiaomi.desktoppet.model.ManifestParseException
import com.xiaomi.desktoppet.model.ManifestParser
import com.xiaomi.desktoppet.model.PetManifest
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.File
import java.io.FileOutputStream
import java.io.InputStream
import java.util.Locale
import java.util.UUID
import java.util.zip.ZipInputStream

sealed class PetZipImportResult {
    data class Success(
        val petId: String,
        val petName: String,
        val installedDir: File,
        val manifest: PetManifest,
    ) : PetZipImportResult()

    data class Failure(
        val message: String,
    ) : PetZipImportResult()
}

object PetZipImporter {

    const val IMPORTED_PETS_DIR_NAME = "imported_pets"
    const val MAX_EXTRACTED_BYTES: Long = 80L * 1024L * 1024L
    const val MAX_FILE_COUNT: Int = 600
    val DEFAULT_BUILTIN_PET_IDS: Set<String> = setOf("xiaomi", "xiaohui")

    private val WINDOWS_DRIVE_PREFIX = Regex("^[A-Za-z]:")
    private val NON_ID_CHARS = Regex("[^a-z0-9_]+")
    private val IGNORED_TOP_LEVEL_NAMES = setOf("__MACOSX", ".DS_Store", "Thumbs.db")

    fun importFromStream(
        inputStream: InputStream,
        importedPetsRoot: File,
        builtinPetIds: Set<String> = DEFAULT_BUILTIN_PET_IDS,
        preferredPetId: String? = null,
        maxExtractedBytes: Long = MAX_EXTRACTED_BYTES,
        maxFileCount: Int = MAX_FILE_COUNT,
    ): PetZipImportResult {
        if (!importedPetsRoot.exists() && !importedPetsRoot.mkdirs()) {
            return PetZipImportResult.Failure("无法创建自定义宠物存储目录，请检查存储权限")
        }

        val tempDir = File(
            importedPetsRoot,
            ".tmp_import_${System.currentTimeMillis()}_${UUID.randomUUID().toString().take(8)}",
        )
        if (!tempDir.mkdirs()) {
            return PetZipImportResult.Failure("无法创建导入临时目录，请重试")
        }

        try {
            val extractFailure = extractZipSafely(
                inputStream = inputStream,
                tempDir = tempDir,
                maxExtractedBytes = maxExtractedBytes,
                maxFileCount = maxFileCount,
            )
            if (extractFailure != null) {
                return extractFailure
            }

            val (packageRoot, folderHint) = locatePackageRoot(tempDir)
                ?: return PetZipImportResult.Failure("压缩包内未找到有效的 manifest.json（请放在根目录或单层文件夹内）")

            val manifestFile = File(packageRoot, "manifest.json")
            val jsonText = try {
                manifestFile.readText(Charsets.UTF_8)
            } catch (exc: Exception) {
                return PetZipImportResult.Failure("无法读取 manifest.json：${exc.message ?: "文件损坏"}")
            }

            val rootCanonical = packageRoot.canonicalFile
            val rootPrefix = rootCanonical.path + File.separator
            val validatedManifest = try {
                ManifestParser.parse(
                    jsonText = jsonText,
                    petId = "temp_validate",
                    assetPrefix = "",
                ) { relPath ->
                    isSafeExistingFile(packageRoot, rootPrefix, relPath)
                }
            } catch (exc: ManifestParseException) {
                return PetZipImportResult.Failure("manifest.json 校验失败：${exc.message}")
            }

            val standSpec = validatedManifest.states["stand"]
            if (standSpec == null || standSpec.frames.isEmpty()) {
                return PetZipImportResult.Failure("宠物包缺少必需的 stand 待机动作帧图片，无法导入")
            }
            val hasValidStandImage = standSpec.frames.any { rel ->
                isSafeNonEmptyFile(packageRoot, rootPrefix, rel)
            }
            if (!hasValidStandImage) {
                return PetZipImportResult.Failure("宠物包的 stand 帧图片不存在或为空，无法导入")
            }

            val manifestDeclaredPetId = try {
                JSONObject(jsonText).optString("pet_id", "").trim()
            } catch (_: Exception) {
                ""
            }
            val existingIds = HashSet<String>().apply {
                builtinPetIds.forEach { add(it.trim().lowercase(Locale.US)) }
                listImportedPetDirs(importedPetsRoot).forEach { add(it.name.trim().lowercase(Locale.US)) }
            }

            val finalPetId = resolveUniquePetId(
                rawCandidates = listOf(
                    preferredPetId,
                    manifestDeclaredPetId,
                    folderHint,
                    validatedManifest.petName,
                ),
                existingIdsLower = existingIds,
            )

            val targetDir = File(importedPetsRoot, finalPetId)
            if (targetDir.exists()) {
                return PetZipImportResult.Failure("目标宠物目录已存在，请重试导入")
            }

            val moved = moveDirectoryAtomically(packageRoot, targetDir)
            if (!moved) {
                targetDir.deleteRecursively()
                return PetZipImportResult.Failure("保存宠物包到本地目录失败，请重试")
            }

            val installedManifest = try {
                ManifestParser.loadFromLocalDir(
                    petDir = targetDir,
                    petId = finalPetId,
                    isImported = true,
                )
            } catch (exc: Exception) {
                targetDir.deleteRecursively()
                return PetZipImportResult.Failure("导入后校验宠物包失败：${exc.message ?: "未知错误"}")
            }

            return PetZipImportResult.Success(
                petId = finalPetId,
                petName = installedManifest.petName,
                installedDir = targetDir,
                manifest = installedManifest,
            )
        } catch (exc: Exception) {
            return PetZipImportResult.Failure("导入宠物包失败：${exc.message ?: exc.javaClass.simpleName}")
        } finally {
            if (tempDir.exists()) {
                tempDir.deleteRecursively()
            }
        }
    }

    fun listImportedPetDirs(importedPetsRoot: File): List<File> {
        if (!importedPetsRoot.isDirectory) return emptyList()
        return importedPetsRoot.listFiles()
            ?.filter { dir ->
                dir.isDirectory &&
                    !dir.name.startsWith(".") &&
                    File(dir, "manifest.json").isFile
            }
            ?.sortedBy { it.name }
            .orEmpty()
    }

    fun deleteImportedPet(importedPetsRoot: File, petId: String): Boolean {
        val cleanId = petId.trim()
        if (cleanId.isEmpty() ||
            cleanId.startsWith(".") ||
            cleanId.contains('/') ||
            cleanId.contains('\\') ||
            cleanId.contains("..")
        ) {
            return false
        }
        if (!importedPetsRoot.isDirectory) return false
        return try {
            val rootCanonical = importedPetsRoot.canonicalFile
            val target = File(importedPetsRoot, cleanId).canonicalFile
            if (target.parentFile != rootCanonical || !target.isDirectory) {
                return false
            }
            target.deleteRecursively()
        } catch (_: Exception) {
            false
        }
    }

    private fun extractZipSafely(
        inputStream: InputStream,
        tempDir: File,
        maxExtractedBytes: Long,
        maxFileCount: Int,
    ): PetZipImportResult.Failure? {
        val tempCanonical = tempDir.canonicalFile
        val tempCanonicalPath = tempCanonical.path + File.separator
        val buffer = ByteArray(32 * 1024)
        var entryCount = 0
        var fileCount = 0
        var totalBytes = 0L

        ZipInputStream(BufferedInputStream(inputStream)).use { zis ->
            while (true) {
                val entry = zis.nextEntry ?: break
                entryCount++
                val rawName = entry.name ?: ""

                if (isUnsafeZipEntryName(rawName)) {
                    return PetZipImportResult.Failure("安全校验失败：压缩包包含非法路径（Zip-Slip）")
                }

                val normalized = rawName.replace('\\', '/').trimStart('/')
                if (normalized.isEmpty()) {
                    zis.closeEntry()
                    continue
                }

                val outFile = File(tempDir, normalized)
                val outCanonical = outFile.canonicalFile
                if (outCanonical != tempCanonical && !outCanonical.path.startsWith(tempCanonicalPath)) {
                    return PetZipImportResult.Failure("安全校验失败：压缩包包含非法路径（Zip-Slip）")
                }

                val topSegment = normalized.substringBefore('/')
                if (topSegment == "__MACOSX" || outCanonical.name == ".DS_Store" || outCanonical.name.startsWith("._")) {
                    zis.closeEntry()
                    continue
                }

                if (entry.isDirectory) {
                    outCanonical.mkdirs()
                    zis.closeEntry()
                    continue
                }

                fileCount++
                if (fileCount > maxFileCount) {
                    return PetZipImportResult.Failure("压缩包文件数量超过限制（最多允许 $maxFileCount 个文件）")
                }

                outCanonical.parentFile?.mkdirs()
                FileOutputStream(outCanonical).use { fos ->
                    while (true) {
                        val read = zis.read(buffer)
                        if (read <= 0) break
                        totalBytes += read
                        if (totalBytes > maxExtractedBytes) {
                            val maxMb = (maxExtractedBytes / (1024L * 1024L)).coerceAtLeast(1L)
                            return PetZipImportResult.Failure("压缩包解压后总大小超过限制（最大 ${maxMb} MB）")
                        }
                        fos.write(buffer, 0, read)
                    }
                }
                zis.closeEntry()
            }
        }

        if (entryCount == 0 || fileCount == 0) {
            return PetZipImportResult.Failure("压缩包为空或不是有效的 .zip 文件")
        }
        return null
    }

    private fun isUnsafeZipEntryName(rawName: String): Boolean {
        if (rawName.isBlank()) return true
        if (rawName.contains('\u0000')) return true
        if (rawName.startsWith("/") || rawName.startsWith("\\")) return true
        if (WINDOWS_DRIVE_PREFIX.containsMatchIn(rawName)) return true
        val normalized = rawName.replace('\\', '/')
        return normalized.split('/').any { it == ".." }
    }

    private fun locatePackageRoot(tempDir: File): Pair<File, String?>? {
        if (File(tempDir, "manifest.json").isFile) {
            return tempDir to null
        }
        val children = tempDir.listFiles()
            ?.filter { it.name !in IGNORED_TOP_LEVEL_NAMES && !it.name.startsWith(".") }
            .orEmpty()
        if (children.size == 1 && children[0].isDirectory) {
            val singleDir = children[0]
            if (File(singleDir, "manifest.json").isFile) {
                return singleDir to singleDir.name
            }
        }
        return null
    }

    private fun isSafeExistingFile(packageRoot: File, rootPrefix: String, relPath: String): Boolean {
        return try {
            val candidate = File(packageRoot, relPath).canonicalFile
            candidate.path.startsWith(rootPrefix) && candidate.isFile
        } catch (_: Exception) {
            false
        }
    }

    private fun isSafeNonEmptyFile(packageRoot: File, rootPrefix: String, relPath: String): Boolean {
        return try {
            val candidate = File(packageRoot, relPath).canonicalFile
            candidate.path.startsWith(rootPrefix) && candidate.isFile && candidate.length() > 0L
        } catch (_: Exception) {
            false
        }
    }

    internal fun sanitizePetId(raw: String?): String {
        if (raw.isNullOrBlank()) return ""
        val lower = raw.trim().lowercase(Locale.US)
            .replace('-', '_')
            .replace(' ', '_')
        return NON_ID_CHARS.replace(lower, "_")
            .trim('_')
            .take(32)
            .trim('_')
    }

    internal fun resolveUniquePetId(
        rawCandidates: List<String?>,
        existingIdsLower: Set<String>,
    ): String {
        val base = rawCandidates
            .asSequence()
            .map { sanitizePetId(it) }
            .firstOrNull { it.isNotEmpty() }
            ?: "custom_pet"

        if (base !in existingIdsLower) {
            return base
        }

        val prefixed = if (base.startsWith("custom_")) base else "custom_$base"
        if (prefixed !in existingIdsLower) {
            return prefixed
        }

        var suffix = 2
        while (true) {
            val candidate = "${prefixed}_$suffix"
            if (candidate !in existingIdsLower) {
                return candidate
            }
            suffix++
        }
    }

    private fun moveDirectoryAtomically(sourceDir: File, targetDir: File): Boolean {
        if (sourceDir.renameTo(targetDir)) {
            return true
        }
        return try {
            sourceDir.copyRecursively(targetDir, overwrite = false)
        } catch (_: Exception) {
            false
        }
    }
}
