package com.xiaomi.desktoppet.data

import android.content.Context
import android.content.SharedPreferences
import com.xiaomi.desktoppet.engine.CompanionStats
import com.xiaomi.desktoppet.engine.CompanionStatsEngine
import com.xiaomi.desktoppet.engine.DualChaseMode
import com.xiaomi.desktoppet.engine.InteractionKind
import com.xiaomi.desktoppet.model.AppPetConfig
import com.xiaomi.desktoppet.model.HideAnchor
import com.xiaomi.desktoppet.model.PetConfig
import com.xiaomi.desktoppet.model.PetInstanceConfig
import com.xiaomi.desktoppet.model.PetManifest
import com.xiaomi.desktoppet.model.PetState
import org.json.JSONObject

interface PetKeyValueStore {
    fun contains(key: String): Boolean
    fun getString(key: String, default: String? = null): String?
    fun getBoolean(key: String, default: Boolean = false): Boolean
    fun getInt(key: String, default: Int = 0): Int
    fun getLong(key: String, default: Long = 0L): Long
    fun getFloat(key: String, default: Float = 0f): Float
    fun edit(block: Editor.() -> Unit)

    interface Editor {
        fun putString(key: String, value: String?): Editor
        fun putBoolean(key: String, value: Boolean): Editor
        fun putInt(key: String, value: Int): Editor
        fun putLong(key: String, value: Long): Editor
        fun putFloat(key: String, value: Float): Editor
        fun remove(key: String): Editor
    }
}

class InMemoryPetKeyValueStore(
    initial: Map<String, Any?> = emptyMap(),
) : PetKeyValueStore {
    private val map = LinkedHashMap<String, Any?>(initial)

    override fun contains(key: String): Boolean = map.containsKey(key)
    override fun getString(key: String, default: String?): String? = map[key] as? String ?: default
    override fun getBoolean(key: String, default: Boolean): Boolean = map[key] as? Boolean ?: default
    override fun getInt(key: String, default: Int): Int = (map[key] as? Number)?.toInt() ?: default
    override fun getLong(key: String, default: Long): Long = (map[key] as? Number)?.toLong() ?: default
    override fun getFloat(key: String, default: Float): Float = (map[key] as? Number)?.toFloat() ?: default

    override fun edit(block: PetKeyValueStore.Editor.() -> Unit) {
        val editor = object : PetKeyValueStore.Editor {
            override fun putString(key: String, value: String?): PetKeyValueStore.Editor {
                if (value == null) map.remove(key) else map[key] = value
                return this
            }

            override fun putBoolean(key: String, value: Boolean): PetKeyValueStore.Editor {
                map[key] = value
                return this
            }

            override fun putInt(key: String, value: Int): PetKeyValueStore.Editor {
                map[key] = value
                return this
            }

            override fun putLong(key: String, value: Long): PetKeyValueStore.Editor {
                map[key] = value
                return this
            }

            override fun putFloat(key: String, value: Float): PetKeyValueStore.Editor {
                map[key] = value
                return this
            }

            override fun remove(key: String): PetKeyValueStore.Editor {
                map.remove(key)
                return this
            }
        }
        editor.block()
    }
}

private class SharedPreferencesPetStore(
    private val prefs: SharedPreferences,
) : PetKeyValueStore {
    override fun contains(key: String): Boolean = prefs.contains(key)
    override fun getString(key: String, default: String?): String? = prefs.getString(key, default)
    override fun getBoolean(key: String, default: Boolean): Boolean = prefs.getBoolean(key, default)
    override fun getInt(key: String, default: Int): Int = prefs.getInt(key, default)
    override fun getLong(key: String, default: Long): Long = prefs.getLong(key, default)
    override fun getFloat(key: String, default: Float): Float = prefs.getFloat(key, default)

    override fun edit(block: PetKeyValueStore.Editor.() -> Unit) {
        val spEditor = prefs.edit()
        val adapter = object : PetKeyValueStore.Editor {
            override fun putString(key: String, value: String?): PetKeyValueStore.Editor {
                spEditor.putString(key, value)
                return this
            }

            override fun putBoolean(key: String, value: Boolean): PetKeyValueStore.Editor {
                spEditor.putBoolean(key, value)
                return this
            }

            override fun putInt(key: String, value: Int): PetKeyValueStore.Editor {
                spEditor.putInt(key, value)
                return this
            }

            override fun putLong(key: String, value: Long): PetKeyValueStore.Editor {
                spEditor.putLong(key, value)
                return this
            }

            override fun putFloat(key: String, value: Float): PetKeyValueStore.Editor {
                spEditor.putFloat(key, value)
                return this
            }

            override fun remove(key: String): PetKeyValueStore.Editor {
                spEditor.remove(key)
                return this
            }
        }
        adapter.block()
        spEditor.apply()
    }
}

class PetPreferencesRepository(
    private val store: PetKeyValueStore,
) {
    constructor(context: Context) : this(
        SharedPreferencesPetStore(
            context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE),
        ),
    )

    fun loadState(petId: String = PetManifest.DEFAULT_PET_ID): PetState {
        val cleanId = petId.trim().ifEmpty { PetManifest.DEFAULT_PET_ID }
        val perPetKey = stateKeyFor(cleanId)
        val perPetJson = store.getString(perPetKey, null)
        if (!perPetJson.isNullOrBlank()) {
            return PetState.fromJson(perPetJson)
        }
        // Migrate legacy single-cat state ONLY to xiaomi; other pets start fresh.
        if (cleanId == PetManifest.DEFAULT_PET_ID) {
            val legacyJson = store.getString(KEY_STATE_JSON, null)
            if (!legacyJson.isNullOrBlank()) {
                val migrated = PetState.fromJson(legacyJson)
                saveState(cleanId, migrated)
                return migrated
            }
        }
        return PetState()
    }

    fun saveState(petId: String, state: PetState) {
        val cleanId = petId.trim().ifEmpty { PetManifest.DEFAULT_PET_ID }
        val json = state.clamped().toJson()
        store.edit {
            putString(stateKeyFor(cleanId), json)
            if (cleanId == PetManifest.DEFAULT_PET_ID) {
                putString(KEY_STATE_JSON, json)
            }
        }
    }

    fun saveState(state: PetState) = saveState(PetManifest.DEFAULT_PET_ID, state)

    fun loadAppConfig(
        knownPetIds: Collection<String> = listOf(PetManifest.DEFAULT_PET_ID),
        defaultScalePercents: Map<String, Int> = emptyMap(),
    ): AppPetConfig {
        val petsMap = LinkedHashMap<String, PetInstanceConfig>()
        val rawPetsJson = store.getString(KEY_PETS_CONFIG_JSON, null)
        var migratedFromLegacy = false

        if (!rawPetsJson.isNullOrBlank()) {
            parsePetsJson(rawPetsJson, petsMap)
            if (defaultScalePercents.isNotEmpty() && !safeGetBoolean(KEY_SCALE_DEFAULTS_MIGRATED_V142, false)) {
                var migratedDefaults = false
                for ((id, petCfg) in petsMap.toList()) {
                    val targetDefault = defaultScalePercents[id] ?: continue
                    if (petCfg.scalePercent == PetInstanceConfig.DEFAULT_SCALE_PERCENT && targetDefault != petCfg.scalePercent) {
                        petsMap[id] = petCfg.copy(scalePercent = targetDefault).clamped()
                        migratedDefaults = true
                    }
                }
                store.edit { putBoolean(KEY_SCALE_DEFAULTS_MIGRATED_V142, true) }
                if (migratedDefaults) {
                    migratedFromLegacy = true
                }
            }
        } else {
            // Migrate legacy single-cat keys into xiaomi only.
            val hasLegacyScale = store.contains(KEY_SCALE)
            val hasLegacyPos = store.getBoolean(KEY_HAS_LAST_POS, false)
            if (hasLegacyScale || hasLegacyPos) {
                val legacyPercent = if (hasLegacyScale) {
                    PetInstanceConfig.legacyScaleToPercent(store.getFloat(KEY_SCALE, 0.72f))
                } else {
                    defaultScalePercents[PetManifest.DEFAULT_PET_ID] ?: PetInstanceConfig.DEFAULT_SCALE_PERCENT
                }
                val posX = if (hasLegacyPos) store.getInt(KEY_LAST_POS_X, 0) else null
                val posY = if (hasLegacyPos) store.getInt(KEY_LAST_POS_Y, 0) else null
                petsMap[PetManifest.DEFAULT_PET_ID] = PetInstanceConfig(
                    petId = PetManifest.DEFAULT_PET_ID,
                    visible = true,
                    scalePercent = legacyPercent,
                    lastPosX = posX,
                    lastPosY = posY,
                    hideAnchor = null,
                ).clamped()
                migratedFromLegacy = true
            }
        }

        for (rawId in knownPetIds) {
            val id = rawId.trim()
            if (id.isEmpty()) continue
            if (!petsMap.containsKey(id)) {
                val defaultPct = defaultScalePercents[id] ?: PetInstanceConfig.DEFAULT_SCALE_PERCENT
                petsMap[id] = PetInstanceConfig(
                    petId = id,
                    visible = true,
                    scalePercent = defaultPct,
                ).clamped()
            }
        }

        if (petsMap.isEmpty()) {
            petsMap[PetManifest.DEFAULT_PET_ID] = PetInstanceConfig(
                petId = PetManifest.DEFAULT_PET_ID,
                scalePercent = defaultScalePercents[PetManifest.DEFAULT_PET_ID]
                    ?: PetInstanceConfig.DEFAULT_SCALE_PERCENT,
            ).clamped()
        }

        val config = AppPetConfig(
            lowDisturbanceMode = safeGetBoolean(KEY_LOW_DISTURBANCE, false),
            avoidKeyboard = safeGetBoolean(KEY_AVOID_KEYBOARD, true),
            touchInteractive = safeGetBoolean(KEY_TOUCH_INTERACTIVE, true),
            bubbleEnabled = safeGetBoolean(KEY_BUBBLE_ENABLED, false),
            soundFxEnabled = safeGetBoolean(KEY_SOUND_FX_ENABLED, false),
            interactionFx = CompanionStatsEngine.normalizeInteractionFx(
                safeGetString(KEY_INTERACTION_FX, CompanionStatsEngine.DEFAULT_INTERACTION_FX),
            ),
            dualChaseMode = AppPetConfig.normalizeDualChaseMode(
                safeGetString(KEY_DUAL_CHASE_MODE, AppPetConfig.DEFAULT_DUAL_CHASE_MODE),
            ),
            companionStatsJson = safeGetString(KEY_COMPANION_STATS_JSON, "") ?: "",
            waterIntervalMin = safeGetInt(KEY_WATER_INTERVAL_MIN, 45),
            pomodoroWorkMin = safeGetInt(KEY_POMODORO_WORK_MIN, 25),
            pomodoroBreakMin = safeGetInt(KEY_POMODORO_BREAK_MIN, 5),
            waterReminderEnabled = safeGetBoolean(KEY_WATER_ENABLED, false),
            autoCheckUpdates = safeGetBoolean(KEY_AUTO_CHECK_UPDATES, true),
            ignoredUpdateVersion = safeGetString(KEY_IGNORED_UPDATE_VERSION, "") ?: "",
            lastUpdateCheckMs = safeGetLong(KEY_LAST_UPDATE_CHECK_MS, 0L),
            pets = petsMap,
        ).clamped()

        if (migratedFromLegacy) {
            saveAppConfig(config)
        }
        return config
    }

    fun saveAppConfig(config: AppPetConfig) {
        val safe = config.clamped()
        val petsObj = JSONObject()
        for ((petId, pet) in safe.pets) {
            val item = JSONObject()
                .put("visible", pet.visible)
                .put("scale_percent", pet.scalePercent)
                .put("accessory_id", pet.accessoryId)
            if (pet.lastPosX != null && pet.lastPosY != null) {
                item.put("last_pos_x", pet.lastPosX)
                item.put("last_pos_y", pet.lastPosY)
            }
            if (pet.hideAnchor != null) {
                item.put("hide_anchor", pet.hideAnchor.name)
            }
            petsObj.put(petId, item)
        }

        val xiaomi = safe.petConfig(PetManifest.DEFAULT_PET_ID)
        store.edit {
            putString(KEY_PETS_CONFIG_JSON, petsObj.toString())
            putBoolean(KEY_LOW_DISTURBANCE, safe.lowDisturbanceMode)
            putBoolean(KEY_AVOID_KEYBOARD, safe.avoidKeyboard)
            putBoolean(KEY_TOUCH_INTERACTIVE, safe.touchInteractive)
            putBoolean(KEY_BUBBLE_ENABLED, safe.bubbleEnabled)
            putBoolean(KEY_SOUND_FX_ENABLED, safe.soundFxEnabled)
            putString(KEY_INTERACTION_FX, safe.interactionFx)
            putString(KEY_DUAL_CHASE_MODE, safe.dualChaseMode)
            if (safe.companionStatsJson.isNotEmpty()) {
                putString(KEY_COMPANION_STATS_JSON, safe.companionStatsJson)
            }
            putInt(KEY_WATER_INTERVAL_MIN, safe.waterIntervalMin)
            putInt(KEY_POMODORO_WORK_MIN, safe.pomodoroWorkMin)
            putInt(KEY_POMODORO_BREAK_MIN, safe.pomodoroBreakMin)
            putBoolean(KEY_WATER_ENABLED, safe.waterReminderEnabled)
            putBoolean(KEY_AUTO_CHECK_UPDATES, safe.autoCheckUpdates)
            putString(KEY_IGNORED_UPDATE_VERSION, safe.ignoredUpdateVersion)
            putLong(KEY_LAST_UPDATE_CHECK_MS, safe.lastUpdateCheckMs)
            // Keep legacy mirror for xiaomi updated.
            putFloat(KEY_SCALE, xiaomi.scaleFactor)
            if (xiaomi.lastPosX != null && xiaomi.lastPosY != null) {
                putBoolean(KEY_HAS_LAST_POS, true)
                putInt(KEY_LAST_POS_X, xiaomi.lastPosX)
                putInt(KEY_LAST_POS_Y, xiaomi.lastPosY)
            } else {
                putBoolean(KEY_HAS_LAST_POS, false)
            }
        }
    }

    fun saveUpdateSettings(
        autoCheckUpdates: Boolean? = null,
        ignoredUpdateVersion: String? = null,
        lastUpdateCheckMs: Long? = null,
    ) {
        store.edit {
            if (autoCheckUpdates != null) {
                putBoolean(KEY_AUTO_CHECK_UPDATES, autoCheckUpdates)
            }
            if (ignoredUpdateVersion != null) {
                putString(KEY_IGNORED_UPDATE_VERSION, ignoredUpdateVersion.trim())
            }
            if (lastUpdateCheckMs != null) {
                putLong(KEY_LAST_UPDATE_CHECK_MS, lastUpdateCheckMs.coerceAtLeast(0L))
            }
        }
    }

    fun loadCompanionStats(today: String? = null): CompanionStats {
        val raw = safeGetString(KEY_COMPANION_STATS_JSON, null)
        val parsed = CompanionStats.fromJson(raw)
        val rolled = parsed.withDateRollover(today)
        if (raw.isNullOrBlank() || rolled != parsed) {
            saveCompanionStats(rolled)
        }
        return rolled
    }

    fun saveCompanionStats(stats: CompanionStats) {
        val json = stats.clamped().toJson()
        store.edit {
            putString(KEY_COMPANION_STATS_JSON, json)
        }
    }

    fun recordInteraction(kind: InteractionKind, today: String? = null): CompanionStats {
        val current = loadCompanionStats(today)
        val updated = current.recordInteraction(kind, today)
        saveCompanionStats(updated)
        return updated
    }

    fun recordInteraction(kind: String, today: String? = null): CompanionStats {
        val resolved = InteractionKind.fromKey(kind)
            ?: throw IllegalArgumentException("Unsupported interaction kind: $kind")
        return recordInteraction(resolved, today = today)
    }

    fun saveDualChaseMode(mode: DualChaseMode) {
        store.edit {
            putString(KEY_DUAL_CHASE_MODE, AppPetConfig.normalizeDualChaseMode(mode.name))
        }
    }

    fun removePetData(petId: String) {
        val cleanId = petId.trim()
        if (cleanId.isEmpty() || cleanId == PetManifest.DEFAULT_PET_ID) return
        val current = loadAppConfig()
        val updated = current.withoutPet(cleanId)
        saveAppConfig(updated)
        store.edit {
            remove(stateKeyFor(cleanId))
        }
    }

    fun loadConfig(): PetConfig = loadAppConfig().toLegacyPetConfig()

    fun saveConfig(config: PetConfig) {
        val safe = config.clamped()
        val current = loadAppConfig()
        val xiaomi = current.petConfig(PetManifest.DEFAULT_PET_ID).copy(
            scalePercent = safe.scalePercent,
            lastPosX = safe.lastPosX,
            lastPosY = safe.lastPosY,
        )
        saveAppConfig(
            current.copy(
                lowDisturbanceMode = safe.lowDisturbanceMode,
                bubbleEnabled = safe.bubbleEnabled,
                soundFxEnabled = safe.soundFxEnabled,
                dualChaseMode = safe.dualChaseMode,
                companionStatsJson = safe.companionStatsJson.ifEmpty { current.companionStatsJson },
                waterIntervalMin = safe.waterIntervalMin,
                pomodoroWorkMin = safe.pomodoroWorkMin,
                pomodoroBreakMin = safe.pomodoroBreakMin,
                waterReminderEnabled = safe.waterReminderEnabled,
            ).withPet(xiaomi),
        )
    }

    private fun safeGetBoolean(key: String, default: Boolean): Boolean = try {
        store.getBoolean(key, default)
    } catch (_: Exception) {
        default
    }

    private fun safeGetInt(key: String, default: Int): Int = try {
        store.getInt(key, default)
    } catch (_: Exception) {
        default
    }

    private fun safeGetLong(key: String, default: Long): Long = try {
        store.getLong(key, default)
    } catch (_: Exception) {
        default
    }

    private fun safeGetString(key: String, default: String?): String? = try {
        store.getString(key, default)
    } catch (_: Exception) {
        default
    }

    private fun parsePetsJson(raw: String, out: MutableMap<String, PetInstanceConfig>) {
        try {
            val root = JSONObject(raw)
            val keys = root.keys()
            while (keys.hasNext()) {
                val id = keys.next().trim()
                if (id.isEmpty()) continue
                val item = root.optJSONObject(id) ?: continue
                val visible = item.optBoolean("visible", true)
                val scalePercent = if (item.has("scale_percent") && !item.isNull("scale_percent")) {
                    item.optInt("scale_percent", PetInstanceConfig.DEFAULT_SCALE_PERCENT)
                } else if (item.has("scale") && !item.isNull("scale")) {
                    PetInstanceConfig.legacyScaleToPercent(item.optDouble("scale", 0.72).toFloat())
                } else {
                    PetInstanceConfig.DEFAULT_SCALE_PERCENT
                }
                val hasPos = item.has("last_pos_x") && item.has("last_pos_y") &&
                    !item.isNull("last_pos_x") && !item.isNull("last_pos_y")
                val posX = if (hasPos) item.optInt("last_pos_x") else null
                val posY = if (hasPos) item.optInt("last_pos_y") else null
                val anchor = HideAnchor.fromName(item.optString("hide_anchor", ""))
                val accessoryId = PetInstanceConfig.normalizeAccessoryId(
                    item.optString("accessory_id", PetInstanceConfig.DEFAULT_ACCESSORY_ID),
                )
                out[id] = PetInstanceConfig(
                    petId = id,
                    visible = visible,
                    scalePercent = scalePercent,
                    lastPosX = posX,
                    lastPosY = posY,
                    hideAnchor = anchor,
                    accessoryId = accessoryId,
                ).clamped()
            }
        } catch (_: Exception) {
        }
    }

    companion object {
        const val PREFS_NAME = "xiaomi_pet_prefs"
        const val KEY_STATE_JSON = "pet_state_json"
        const val KEY_PETS_CONFIG_JSON = "pets_config_json"
        const val KEY_LOW_DISTURBANCE = "low_disturbance_mode"
        const val KEY_AVOID_KEYBOARD = "avoid_keyboard"
        const val KEY_TOUCH_INTERACTIVE = "touch_interactive"
        const val KEY_SCALE = "scale"
        const val KEY_BUBBLE_ENABLED = "bubble_enabled"
        const val KEY_SOUND_FX_ENABLED = "sound_fx_enabled"
        const val KEY_INTERACTION_FX = "interaction_fx"
        const val KEY_DUAL_CHASE_MODE = "dual_chase_mode"
        const val KEY_COMPANION_STATS_JSON = "companion_stats_json"
        const val KEY_HAS_LAST_POS = "has_last_pos"
        const val KEY_LAST_POS_X = "last_pos_x"
        const val KEY_LAST_POS_Y = "last_pos_y"
        const val KEY_WATER_INTERVAL_MIN = "water_interval_min"
        const val KEY_POMODORO_WORK_MIN = "pomodoro_work_min"
        const val KEY_POMODORO_BREAK_MIN = "pomodoro_break_min"
        const val KEY_WATER_ENABLED = "water_enabled"
        const val KEY_AUTO_CHECK_UPDATES = "auto_check_updates"
        const val KEY_IGNORED_UPDATE_VERSION = "ignored_update_version"
        const val KEY_LAST_UPDATE_CHECK_MS = "last_update_check_ms"
        const val KEY_SCALE_DEFAULTS_MIGRATED_V142 = "scale_defaults_migrated_v142"

        fun stateKeyFor(petId: String): String = "pet_state_json_$petId"
    }
}
