package com.xiaomi.desktoppet.model

import android.content.res.AssetManager
import org.json.JSONArray
import org.json.JSONObject

data class DuoSceneSpec(
    val name: String,
    val label: String,
    val frames: List<String>,
    val fps: Float = 5f,
    val loop: Boolean = true,
    val displayScale: Float = 1f,
)

data class DuoManifest(
    val version: Int,
    val canvasWidth: Int,
    val canvasHeight: Int,
    val minScaleRatio: Float = DEFAULT_MIN_SCALE_RATIO,
    val maxScaleRatio: Float = DEFAULT_MAX_SCALE_RATIO,
    val scenes: Map<String, DuoSceneSpec>,
    val sharedBowlPath: String? = null,
) {
    val availableSceneKeys: Set<String> get() = scenes.keys

    fun hasScene(sceneKey: String): Boolean = scenes.containsKey(sceneKey)

    fun scene(sceneKey: String): DuoSceneSpec? = scenes[sceneKey]

    companion object {
        const val DEFAULT_MANIFEST_PATH = "duo/manifest.json"
        const val DEFAULT_CANVAS_WIDTH = 384
        const val DEFAULT_CANVAS_HEIGHT = 256
        const val DEFAULT_MIN_SCALE_RATIO = 0.65f
        const val DEFAULT_MAX_SCALE_RATIO = 1.55f
    }
}

object DuoManifestParser {

    fun loadFromAssets(assets: AssetManager): DuoManifest? {
        val json = try {
            assets.open(DuoManifest.DEFAULT_MANIFEST_PATH).bufferedReader(Charsets.UTF_8).use { it.readText() }
        } catch (_: Exception) {
            return null
        }
        return parse(json) { assetPath ->
            try {
                assets.open(assetPath).use { true }
            } catch (_: Exception) {
                false
            }
        }
    }

    fun parse(
        jsonText: String,
        assetExists: (String) -> Boolean = { true },
    ): DuoManifest? {
        if (jsonText.isBlank()) return null
        val root = try {
            JSONObject(jsonText)
        } catch (_: Exception) {
            return null
        }

        val version = root.optInt("version", 1).coerceAtLeast(1)
        val (canvasW, canvasH) = parseCanvasSize(root)

        val rawMinRatio = parsePositiveFloat(root, "min_scale_ratio", DuoManifest.DEFAULT_MIN_SCALE_RATIO)
        val rawMaxRatio = parsePositiveFloat(root, "max_scale_ratio", DuoManifest.DEFAULT_MAX_SCALE_RATIO)
        val minRatio = minOf(rawMinRatio, rawMaxRatio)
        val maxRatio = maxOf(rawMinRatio, rawMaxRatio)

        val scenesObj = root.optJSONObject("scenes") ?: root.optJSONObject("states") ?: return null
        val parsedScenes = LinkedHashMap<String, DuoSceneSpec>()
        val keys = scenesObj.keys()
        while (keys.hasNext()) {
            val sceneName = keys.next().trim()
            if (sceneName.isEmpty()) continue
            val entry = scenesObj.optJSONObject(sceneName) ?: continue
            val framesArr = entry.optJSONArray("frames") ?: continue

            val resolvedFrames = ArrayList<String>(framesArr.length())
            for (i in 0 until framesArr.length()) {
                val resolved = resolveDuoAssetPath(framesArr.optString(i, ""))
                if (resolved != null && assetExists(resolved)) {
                    resolvedFrames.add(resolved)
                }
            }
            if (resolvedFrames.isEmpty()) continue

            val label = entry.optString("label", sceneName).trim().ifEmpty { sceneName }
            val fps = parsePositiveFloat(entry, "fps", 5f)
            val loop = if (entry.has("loop") && !entry.isNull("loop")) entry.optBoolean("loop", true) else true
            val displayScale = parsePositiveFloat(entry, "display_scale", 1f)

            parsedScenes[sceneName] = DuoSceneSpec(
                name = sceneName,
                label = label,
                frames = resolvedFrames,
                fps = fps,
                loop = loop,
                displayScale = displayScale,
            )
        }

        if (parsedScenes.isEmpty()) return null

        val rawBowl = resolveDuoAssetPath(root.optString("shared_bowl", ""))
        val sharedBowlPath = if (rawBowl != null && assetExists(rawBowl)) rawBowl else null

        return DuoManifest(
            version = version,
            canvasWidth = canvasW.coerceAtLeast(32),
            canvasHeight = canvasH.coerceAtLeast(32),
            minScaleRatio = minRatio,
            maxScaleRatio = maxRatio,
            scenes = parsedScenes,
            sharedBowlPath = sharedBowlPath,
        )
    }

    private fun resolveDuoAssetPath(raw: String?): String? {
        if (raw.isNullOrBlank()) return null
        val clean = raw.trim().replace('\\', '/').trimStart('/')
        if (clean.isEmpty()) return null
        return if (clean.startsWith("duo/")) clean else "duo/$clean"
    }

    private fun parseCanvasSize(root: JSONObject): Pair<Int, Int> {
        val arr: JSONArray? = root.optJSONArray("canvas_size")
        if (arr != null && arr.length() == 2) {
            val w = arr.optDouble(0, Double.NaN)
            val h = arr.optDouble(1, Double.NaN)
            if (w.isFinite() && h.isFinite() && w > 0.0 && h > 0.0) {
                return w.toInt() to h.toInt()
            }
        }
        val w = root.optInt("canvas_width", DuoManifest.DEFAULT_CANVAS_WIDTH)
        val h = root.optInt("canvas_height", DuoManifest.DEFAULT_CANVAS_HEIGHT)
        return (if (w > 0) w else DuoManifest.DEFAULT_CANVAS_WIDTH) to
            (if (h > 0) h else DuoManifest.DEFAULT_CANVAS_HEIGHT)
    }

    private fun parsePositiveFloat(obj: JSONObject, key: String, default: Float): Float {
        if (!obj.has(key) || obj.isNull(key)) return default
        val v = obj.optDouble(key, Double.NaN)
        return if (v.isFinite() && v > 0.0) v.toFloat() else default
    }
}
