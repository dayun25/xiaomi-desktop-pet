package com.xiaomi.desktoppet.model

import android.content.res.AssetManager
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

data class StateSpec(
    val name: String,
    val label: String,
    val frames: List<String>,
    val fps: Float = 4.0f,
    val loop: Boolean = true,
    val repeat: Int = 1,
    val anchorOffsetX: Int = 0,
    val anchorOffsetY: Int = 0,
    val moveVx: Float = 0.0f,
    val displayScale: Float = 1.0f,
)

data class PetCatalogEntry(
    val petId: String,
    val manifestPath: String,
    val assetPrefix: String,
    val isImported: Boolean = false,
    val localDirPath: String? = null,
)

data class PetManifest(
    val version: Int,
    val petName: String,
    val canvasWidth: Int,
    val canvasHeight: Int,
    val defaultScale: Float,
    val icon: String?,
    val states: Map<String, StateSpec>,
    val petId: String = DEFAULT_PET_ID,
    val assetPrefix: String = "",
    val isImported: Boolean = false,
    val localDirPath: String? = null,
) {
    val defaultScalePercent: Int
        get() = PetInstanceConfig.legacyScaleToPercent(defaultScale)

    fun hasState(stateName: String): Boolean = states.containsKey(stateName)

    fun availableEasterStates(): List<String> = EASTER_STATE_NAMES.filter { states.containsKey(it) }

    fun resolveAssetPath(relPath: String): String {
        val clean = relPath.trim().replace('\\', '/').trimStart('/')
        val localDir = localDirPath?.trim()?.replace('\\', '/')?.trimEnd('/')
        if (!localDir.isNullOrEmpty()) {
            return "$FILE_PATH_PREFIX$localDir/$clean"
        }
        val prefix = assetPrefix.trim().replace('\\', '/').trim('/')
        return if (prefix.isEmpty()) clean else "$prefix/$clean"
    }

    fun resolveIconAssetPath(): String? = icon?.let { resolveAssetPath(it) }

    fun resolveState(stateName: String): StateSpec {
        states[stateName]?.let { return it }
        val chain = STATE_FALLBACK_CHAINS[stateName] ?: listOf(stateName, "stand", "sleep")
        for (candidate in chain) {
            states[candidate]?.let { return it }
        }
        states["stand"]?.let { return it }
        states["sleep"]?.let { return it }
        return states.values.first()
    }

    companion object {
        const val DEFAULT_PET_ID = "xiaomi"
        const val DEFAULT_PET_NAME = "小咪"
        const val FILE_PATH_PREFIX = "file://"

        val EASTER_STATE_NAMES: List<String> = listOf(
            "easter_sploot",
            "easter_belly",
            "easter_pillow",
        )

        val STATE_FALLBACK_CHAINS: Map<String, List<String>> = mapOf(
            "stand" to listOf("stand", "sleep"),
            "walk_left" to listOf("walk_left", "walk_right", "stand", "sleep"),
            "walk_right" to listOf("walk_right", "walk_left", "stand", "sleep"),
            "patpat" to listOf("patpat", "stand", "sleep"),
            "sleep" to listOf("sleep", "stand"),
            "drag" to listOf("drag", "fall", "stand", "sleep"),
            "fall" to listOf("fall", "drag", "stand", "sleep"),
            "feed" to listOf("feed", "patpat", "stand", "sleep"),
            "sulk" to listOf("sulk", "stand", "sleep"),
            "easter_sploot" to listOf("easter_sploot", "sleep", "stand"),
            "easter_belly" to listOf("easter_belly", "sleep", "stand"),
            "easter_pillow" to listOf("easter_pillow", "sleep", "stand"),
            "edge_peek_right" to listOf("edge_peek_right", "edge_peek_left", "stand", "sleep"),
            "edge_peek_left" to listOf("edge_peek_left", "edge_peek_right", "stand", "sleep"),
            "beg" to listOf("beg", "stand", "sleep"),
            "groom" to listOf("groom", "patpat", "stand", "sleep"),
            "play_fight" to listOf("play_fight", "patpat", "stand", "sleep"),
            "pounce_leap_right" to listOf("pounce_leap_right", "pounce_leap_left", "play_fight", "fall", "stand"),
            "pounce_leap_left" to listOf("pounce_leap_left", "pounce_leap_right", "play_fight", "fall", "stand"),
            "pounce_reach_right" to listOf("pounce_reach_right", "pounce_reach_left", "play_fight", "fall", "stand"),
            "pounce_reach_left" to listOf("pounce_reach_left", "pounce_reach_right", "play_fight", "fall", "stand"),
        )
    }
}

class ManifestParseException(message: String, cause: Throwable? = null) : RuntimeException(message, cause)

object ManifestParser {

    fun discoverEntries(listFiles: (String) -> List<String>): List<PetCatalogEntry> {
        val entries = mutableListOf<PetCatalogEntry>()
        val rootFiles = listFiles("")
        if ("manifest.json" in rootFiles) {
            entries.add(
                PetCatalogEntry(
                    petId = PetManifest.DEFAULT_PET_ID,
                    manifestPath = "manifest.json",
                    assetPrefix = "",
                ),
            )
        }
        val petDirs = listFiles("pets").sorted()
        for (dir in petDirs) {
            val id = dir.trim().trim('/')
            if (id.isEmpty() || id == PetManifest.DEFAULT_PET_ID) continue
            val prefix = "pets/$id"
            val subFiles = listFiles(prefix)
            if ("manifest.json" in subFiles) {
                entries.add(
                    PetCatalogEntry(
                        petId = id,
                        manifestPath = "$prefix/manifest.json",
                        assetPrefix = prefix,
                    ),
                )
            }
        }
        return entries
    }

    fun discoverImportedEntries(
        importedPetsRoot: File?,
        reservedIds: Set<String> = emptySet(),
    ): List<PetCatalogEntry> {
        if (importedPetsRoot == null || !importedPetsRoot.isDirectory) return emptyList()
        val reservedLower = reservedIds.map { it.lowercase() }.toSet()
        val dirs = importedPetsRoot.listFiles()
            ?.filter { it.isDirectory && !it.name.startsWith(".") }
            ?.sortedBy { it.name }
            .orEmpty()
        val entries = mutableListOf<PetCatalogEntry>()
        for (dir in dirs) {
            val id = dir.name.trim()
            if (id.isEmpty() || id.lowercase() in reservedLower) continue
            val manifestFile = File(dir, "manifest.json")
            if (manifestFile.isFile) {
                entries.add(
                    PetCatalogEntry(
                        petId = id,
                        manifestPath = manifestFile.absolutePath,
                        assetPrefix = "",
                        isImported = true,
                        localDirPath = dir.absolutePath,
                    ),
                )
            }
        }
        return entries
    }

    @JvmOverloads
    fun discoverEntries(
        assets: AssetManager,
        importedPetsRoot: File? = null,
    ): List<PetCatalogEntry> {
        val builtIn = discoverEntries { dir ->
            try {
                assets.list(dir)?.toList().orEmpty()
            } catch (_: Exception) {
                emptyList()
            }
        }
        val imported = discoverImportedEntries(
            importedPetsRoot = importedPetsRoot,
            reservedIds = builtIn.map { it.petId }.toSet(),
        )
        return builtIn + imported
    }

    @JvmOverloads
    fun discoverEntries(
        assetsDir: File,
        importedPetsRoot: File? = null,
    ): List<PetCatalogEntry> {
        val builtIn = discoverEntries { dir ->
            val target = if (dir.isEmpty()) assetsDir else File(assetsDir, dir)
            target.list()?.toList().orEmpty()
        }
        val imported = discoverImportedEntries(
            importedPetsRoot = importedPetsRoot,
            reservedIds = builtIn.map { it.petId }.toSet(),
        )
        return builtIn + imported
    }

    fun loadFromLocalDir(
        petDir: File,
        petId: String = petDir.name,
        isImported: Boolean = true,
    ): PetManifest {
        val manifestFile = File(petDir, "manifest.json")
        if (!manifestFile.isFile) {
            throw ManifestParseException("本地宠物包缺少 manifest.json")
        }
        val rootCanonical = petDir.canonicalFile
        val rootPrefix = rootCanonical.path + File.separator
        val json = manifestFile.readText(Charsets.UTF_8)
        return parse(
            jsonText = json,
            petId = petId,
            assetPrefix = "",
            isImported = isImported,
            localDirPath = petDir.absolutePath,
        ) { relPath ->
            try {
                val candidate = File(petDir, relPath).canonicalFile
                candidate.path.startsWith(rootPrefix) && candidate.isFile
            } catch (_: Exception) {
                false
            }
        }
    }

    fun loadFromEntry(assets: AssetManager, entry: PetCatalogEntry): PetManifest {
        if (entry.isImported && !entry.localDirPath.isNullOrBlank()) {
            return loadFromLocalDir(
                petDir = File(entry.localDirPath),
                petId = entry.petId,
                isImported = true,
            )
        }
        val json = assets.open(entry.manifestPath).bufferedReader(Charsets.UTF_8).use { it.readText() }
        return parse(
            jsonText = json,
            petId = entry.petId,
            assetPrefix = entry.assetPrefix,
            isImported = false,
            localDirPath = null,
        ) { fullAssetPath ->
            try {
                assets.open(fullAssetPath).use { true }
            } catch (_: Exception) {
                false
            }
        }
    }

    @JvmOverloads
    fun loadAllFromAssets(
        assets: AssetManager,
        importedPetsRoot: File? = null,
    ): List<PetManifest> {
        val entries = discoverEntries(assets, importedPetsRoot)
        val result = mutableListOf<PetManifest>()
        for (entry in entries) {
            try {
                result.add(loadFromEntry(assets, entry))
            } catch (_: Exception) {
                // Skip invalid optional pet packs so valid pets still launch cleanly.
            }
        }
        return result
    }

    fun parse(
        jsonText: String,
        petId: String = PetManifest.DEFAULT_PET_ID,
        assetPrefix: String = "",
        isImported: Boolean = false,
        localDirPath: String? = null,
        assetExists: (String) -> Boolean = { true },
    ): PetManifest {
        val root = try {
            JSONObject(jsonText)
        } catch (exc: Exception) {
            throw ManifestParseException("小咪素材清单 JSON 格式异常: ${exc.message}", exc)
        }

        val cleanPetId = petId.trim().ifEmpty { PetManifest.DEFAULT_PET_ID }
        val cleanPrefix = assetPrefix.trim().replace('\\', '/').trim('/')
        fun fullPath(rel: String): String = if (cleanPrefix.isEmpty()) rel else "$cleanPrefix/$rel"

        val version = root.optInt("version", 1).coerceAtLeast(1)
        val petName = root.optString("pet_name", PetManifest.DEFAULT_PET_NAME)
            .trim()
            .ifEmpty { PetManifest.DEFAULT_PET_NAME }

        val (canvasW, canvasH) = parseIntPair(root.optJSONArray("canvas_size"), 256, 256)
        val defaultScale = parsePositiveFloat(root, "default_scale", 0.72f)

        val iconRaw = normalizeAssetPath(root.optString("icon", ""))
        val icon = iconRaw?.takeIf { assetExists(fullPath(it)) }

        val statesObj = root.optJSONObject("states")
            ?: throw ManifestParseException("小咪素材清单缺少有效的 states 定义")

        val parsedStates = LinkedHashMap<String, StateSpec>()
        val keys = statesObj.keys()
        while (keys.hasNext()) {
            val stateName = keys.next()
            val entry = statesObj.optJSONObject(stateName) ?: continue
            val framesArr = entry.optJSONArray("frames") ?: continue

            val frames = ArrayList<String>(framesArr.length())
            for (i in 0 until framesArr.length()) {
                val rel = normalizeAssetPath(framesArr.optString(i, ""))
                if (rel != null && assetExists(fullPath(rel))) {
                    frames.add(rel)
                }
            }
            if (frames.isEmpty()) continue

            val label = entry.optString("label", stateName).trim().ifEmpty { stateName }
            val fps = parsePositiveFloat(entry, "fps", 4.0f)
            val loop = if (entry.has("loop") && !entry.isNull("loop")) entry.optBoolean("loop", true) else true
            val repeat = entry.optInt("repeat", 1).coerceAtLeast(1)
            val (anchorX, anchorY) = parseIntPair(entry.optJSONArray("anchor_offset"), 0, 0)
            val moveVx = parseFiniteFloat(entry, "move_vx", 0.0f)
            val displayScale = parsePositiveFloat(entry, "display_scale", 1.0f)

            parsedStates[stateName] = StateSpec(
                name = stateName,
                label = label,
                frames = frames,
                fps = fps,
                loop = loop,
                repeat = repeat,
                anchorOffsetX = anchorX,
                anchorOffsetY = anchorY,
                moveVx = moveVx,
                displayScale = displayScale,
            )
        }

        if (parsedStates.isEmpty()) {
            throw ManifestParseException("素材清单中没有任何可用的 PNG 序列帧")
        }

        return PetManifest(
            version = version,
            petName = petName,
            canvasWidth = canvasW.coerceAtLeast(32),
            canvasHeight = canvasH.coerceAtLeast(32),
            defaultScale = defaultScale,
            icon = icon,
            states = parsedStates,
            petId = cleanPetId,
            assetPrefix = cleanPrefix,
            isImported = isImported,
            localDirPath = localDirPath,
        )
    }

    private fun normalizeAssetPath(raw: String?): String? {
        if (raw.isNullOrBlank()) return null
        return raw.trim().replace('\\', '/').trimStart('/')
    }

    private fun parseIntPair(arr: JSONArray?, defaultA: Int, defaultB: Int): Pair<Int, Int> {
        if (arr == null || arr.length() != 2) return defaultA to defaultB
        val a = arr.optDouble(0, Double.NaN)
        val b = arr.optDouble(1, Double.NaN)
        if (!a.isFinite() || !b.isFinite()) return defaultA to defaultB
        return a.toInt() to b.toInt()
    }

    private fun parsePositiveFloat(obj: JSONObject, key: String, default: Float): Float {
        if (!obj.has(key) || obj.isNull(key)) return default
        val v = obj.optDouble(key, Double.NaN)
        return if (v.isFinite() && v > 0.0) v.toFloat() else default
    }

    private fun parseFiniteFloat(obj: JSONObject, key: String, default: Float): Float {
        if (!obj.has(key) || obj.isNull(key)) return default
        val v = obj.optDouble(key, Double.NaN)
        return if (v.isFinite()) v.toFloat() else default
    }
}
