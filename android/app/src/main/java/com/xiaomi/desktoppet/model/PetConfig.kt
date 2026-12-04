package com.xiaomi.desktoppet.model

import com.xiaomi.desktoppet.engine.CompanionStats
import com.xiaomi.desktoppet.engine.CompanionStatsEngine
import com.xiaomi.desktoppet.engine.DualChaseMode
import kotlin.math.roundToInt

enum class HideAnchor {
    LEFT_EDGE,
    RIGHT_EDGE,
    TOP_EDGE,
    BOTTOM_LEFT_CORNER,
    BOTTOM_RIGHT_CORNER;

    val isLeftSide: Boolean
        get() = this == LEFT_EDGE || this == BOTTOM_LEFT_CORNER

    val isRightSide: Boolean
        get() = this == RIGHT_EDGE || this == BOTTOM_RIGHT_CORNER

    val isTopEdge: Boolean
        get() = this == TOP_EDGE

    val isCorner: Boolean
        get() = this == BOTTOM_LEFT_CORNER || this == BOTTOM_RIGHT_CORNER

    companion object {
        fun fromName(raw: String?): HideAnchor? {
            if (raw.isNullOrBlank()) return null
            return entries.firstOrNull { it.name.equals(raw.trim(), ignoreCase = true) }
        }
    }
}

data class PetInstanceConfig(
    val petId: String,
    val visible: Boolean = true,
    val scalePercent: Int = DEFAULT_SCALE_PERCENT,
    val lastPosX: Int? = null,
    val lastPosY: Int? = null,
    val hideAnchor: HideAnchor? = null,
    val accessoryId: String = DEFAULT_ACCESSORY_ID,
) {
    val scaleFactor: Float
        get() = scalePercent.coerceIn(MIN_SCALE_PERCENT, MAX_SCALE_PERCENT) / 100f

    val isEffectivelyVisible: Boolean
        get() = visible && scalePercent > 0

    fun clamped(): PetInstanceConfig = copy(
        petId = petId.trim().ifEmpty { PetManifest.DEFAULT_PET_ID },
        scalePercent = scalePercent.coerceIn(MIN_SCALE_PERCENT, MAX_SCALE_PERCENT),
        accessoryId = normalizeAccessoryId(accessoryId),
    )

    companion object {
        const val MIN_SCALE_PERCENT = 0
        const val MAX_SCALE_PERCENT = 200
        const val DEFAULT_SCALE_PERCENT = 72
        const val DEFAULT_ACCESSORY_ID = "none"

        fun normalizeAccessoryId(raw: String?): String =
            CompanionStatsEngine.getAccessorySpec(raw).id

        fun legacyScaleToPercent(legacyScale: Float): Int {
            if (!legacyScale.isFinite()) return DEFAULT_SCALE_PERCENT
            return (legacyScale * 100f).roundToInt().coerceIn(MIN_SCALE_PERCENT, MAX_SCALE_PERCENT)
        }
    }
}

data class AppPetConfig(
    val lowDisturbanceMode: Boolean = false,
    val avoidKeyboard: Boolean = true,
    val touchInteractive: Boolean = true,
    val bubbleEnabled: Boolean = false,
    val soundFxEnabled: Boolean = false,
    val interactionFx: String = CompanionStatsEngine.DEFAULT_INTERACTION_FX,
    val dualChaseMode: String = DEFAULT_DUAL_CHASE_MODE,
    val companionStatsJson: String = "",
    val waterIntervalMin: Int = 45,
    val pomodoroWorkMin: Int = 25,
    val pomodoroBreakMin: Int = 5,
    val waterReminderEnabled: Boolean = false,
    val autoCheckUpdates: Boolean = true,
    val ignoredUpdateVersion: String = "",
    val lastUpdateCheckMs: Long = 0L,
    val pets: Map<String, PetInstanceConfig> = linkedMapOf(
        PetManifest.DEFAULT_PET_ID to PetInstanceConfig(petId = PetManifest.DEFAULT_PET_ID),
    ),
) {
    fun clamped(): AppPetConfig {
        val cleaned = LinkedHashMap<String, PetInstanceConfig>()
        for ((k, v) in pets) {
            val id = k.trim().ifEmpty { v.petId.trim().ifEmpty { PetManifest.DEFAULT_PET_ID } }
            cleaned[id] = v.copy(petId = id).clamped()
        }
        if (cleaned.isEmpty()) {
            cleaned[PetManifest.DEFAULT_PET_ID] = PetInstanceConfig(petId = PetManifest.DEFAULT_PET_ID)
        }
        return copy(
            interactionFx = CompanionStatsEngine.normalizeInteractionFx(interactionFx),
            dualChaseMode = normalizeDualChaseMode(dualChaseMode),
            companionStatsJson = companionStatsJson.trim(),
            waterIntervalMin = waterIntervalMin.coerceIn(1, 480),
            pomodoroWorkMin = pomodoroWorkMin.coerceIn(1, 180),
            pomodoroBreakMin = pomodoroBreakMin.coerceIn(1, 60),
            ignoredUpdateVersion = ignoredUpdateVersion.trim(),
            lastUpdateCheckMs = lastUpdateCheckMs.coerceAtLeast(0L),
            pets = cleaned,
        )
    }

    fun resolvedDualChaseMode(): DualChaseMode =
        if (normalizeDualChaseMode(dualChaseMode) == DUAL_CHASE_MODE_SPECTATOR) {
            DualChaseMode.SPECTATOR
        } else {
            DualChaseMode.CO_POUNCE
        }

    fun resolvedCompanionStats(today: String? = null): CompanionStats =
        CompanionStats.fromJson(companionStatsJson).withDateRollover(today)

    fun petConfig(
        petId: String,
        defaultScalePercent: Int = PetInstanceConfig.DEFAULT_SCALE_PERCENT,
    ): PetInstanceConfig {
        return pets[petId]?.clamped()
            ?: PetInstanceConfig(
                petId = petId,
                scalePercent = defaultScalePercent.coerceIn(
                    PetInstanceConfig.MIN_SCALE_PERCENT,
                    PetInstanceConfig.MAX_SCALE_PERCENT,
                ),
            )
    }

    fun withPet(petConfig: PetInstanceConfig): AppPetConfig {
        val updated = LinkedHashMap(pets)
        updated[petConfig.petId] = petConfig.clamped()
        return copy(pets = updated).clamped()
    }

    fun withoutPet(petId: String): AppPetConfig {
        val updated = LinkedHashMap(pets)
        updated.remove(petId.trim())
        return copy(pets = updated).clamped()
    }

    fun toLegacyPetConfig(petId: String = PetManifest.DEFAULT_PET_ID): PetConfig {
        val pet = petConfig(petId)
        return PetConfig(
            scale = pet.scaleFactor,
            scalePercent = pet.scalePercent,
            bubbleEnabled = bubbleEnabled,
            lastPosX = pet.lastPosX,
            lastPosY = pet.lastPosY,
            waterIntervalMin = waterIntervalMin,
            pomodoroWorkMin = pomodoroWorkMin,
            pomodoroBreakMin = pomodoroBreakMin,
            waterReminderEnabled = waterReminderEnabled,
            lowDisturbanceMode = lowDisturbanceMode,
            soundFxEnabled = soundFxEnabled,
            dualChaseMode = dualChaseMode,
            companionStatsJson = companionStatsJson,
        ).clamped()
    }

    companion object {
        const val DEFAULT_DUAL_CHASE_MODE = "CO_POUNCE"
        const val DUAL_CHASE_MODE_SPECTATOR = "SPECTATOR"

        fun normalizeDualChaseMode(raw: String?): String {
            val cleaned = raw?.trim()?.uppercase()
            return if (cleaned == DUAL_CHASE_MODE_SPECTATOR) {
                DUAL_CHASE_MODE_SPECTATOR
            } else {
                DEFAULT_DUAL_CHASE_MODE
            }
        }
    }
}

/**
 * Single-cat compatibility adapter kept so legacy callers compile cleanly.
 */
data class PetConfig(
    val scale: Float = 0.72f,
    val scalePercent: Int = PetInstanceConfig.legacyScaleToPercent(scale),
    val bubbleEnabled: Boolean = false,
    val lastPosX: Int? = null,
    val lastPosY: Int? = null,
    val waterIntervalMin: Int = 45,
    val pomodoroWorkMin: Int = 25,
    val pomodoroBreakMin: Int = 5,
    val waterReminderEnabled: Boolean = false,
    val lowDisturbanceMode: Boolean = false,
    val soundFxEnabled: Boolean = false,
    val dualChaseMode: String = AppPetConfig.DEFAULT_DUAL_CHASE_MODE,
    val companionStatsJson: String = "",
) {
    fun clamped(): PetConfig {
        val safePercent = scalePercent.coerceIn(
            PetInstanceConfig.MIN_SCALE_PERCENT,
            PetInstanceConfig.MAX_SCALE_PERCENT,
        )
        return copy(
            scale = safePercent / 100f,
            scalePercent = safePercent,
            waterIntervalMin = waterIntervalMin.coerceIn(1, 480),
            pomodoroWorkMin = pomodoroWorkMin.coerceIn(1, 180),
            pomodoroBreakMin = pomodoroBreakMin.coerceIn(1, 60),
            dualChaseMode = AppPetConfig.normalizeDualChaseMode(dualChaseMode),
            companionStatsJson = companionStatsJson.trim(),
        )
    }

    companion object {
        val SUPPORTED_SCALES: List<Float> = listOf(0.5f, 0.72f, 0.9f, 1.1f)
    }
}
