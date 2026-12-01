package com.xiaomi.desktoppet.model

import org.json.JSONArray
import org.json.JSONObject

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
)

data class PetManifest(
    val version: Int,
    val petName: String,
    val canvasWidth: Int,
    val canvasHeight: Int,
    val defaultScale: Float,
    val icon: String?,
    val states: Map<String, StateSpec>,
) {
    fun hasState(stateName: String): Boolean = states.containsKey(stateName)

    fun availableEasterStates(): List<String> = EASTER_STATE_NAMES.filter { states.containsKey(it) }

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
        const val DEFAULT_PET_NAME = "小咪"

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
        )
    }
}

class ManifestParseException(message: String, cause: Throwable? = null) : RuntimeException(message, cause)

object ManifestParser {
    fun parse(
        jsonText: String,
        assetExists: (String) -> Boolean = { true },
    ): PetManifest {
        val root = try {
            JSONObject(jsonText)
        } catch (exc: Exception) {
            throw ManifestParseException("小咪素材清单 JSON 格式异常: ${exc.message}", exc)
        }

        val version = root.optInt("version", 1).coerceAtLeast(1)
        val petName = root.optString("pet_name", PetManifest.DEFAULT_PET_NAME)
            .trim()
            .ifEmpty { PetManifest.DEFAULT_PET_NAME }

        val (canvasW, canvasH) = parseIntPair(root.optJSONArray("canvas_size"), 256, 256)
        val defaultScale = parsePositiveFloat(root, "default_scale", 0.72f)

        val iconRaw = normalizeAssetPath(root.optString("icon", ""))
        val icon = iconRaw?.takeIf { assetExists(it) }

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
                if (rel != null && assetExists(rel)) {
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
