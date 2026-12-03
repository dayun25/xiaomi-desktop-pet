package com.xiaomi.desktoppet.engine

import java.util.Calendar
import kotlin.random.Random

enum class DayPeriod(val key: String) {
    LATE_NIGHT("late_night"), // 23:30 - 06:00
    MORNING("morning"),       // 06:30 - 09:30
    DAYTIME("daytime"),       // 09:30 - 18:00 (and 06:00 - 06:30 quiet dawn transition)
    EVENING("evening"),       // 18:00 - 23:30
}

object ContextAwarenessEngine {
    private const val LATE_NIGHT_START_MIN = 23 * 60 + 30
    private const val LATE_NIGHT_END_MIN = 6 * 60
    private const val MORNING_START_MIN = 6 * 60 + 30
    private const val MORNING_END_MIN = 9 * 60 + 30
    private const val EVENING_START_MIN = 18 * 60

    private val WALK_OR_BEG_KEYS = setOf("walk", "walk_left", "walk_right", "beg")

    private val CONTEXT_BUBBLE_LINES: Map<DayPeriod, List<String>> = mapOf(
        DayPeriod.LATE_NIGHT to listOf(
            "夜深啦，小咪轻手轻脚陪着你，记得早点休息呀~",
            "嘘…这么晚了，小咪先窝在角落打个小盹等你",
            "熬夜辛苦啦，歇一歇眼睛再继续吧~",
        ),
        DayPeriod.MORNING to listOf(
            "早安呀！小咪伸个大懒腰开启新一天~",
            "清晨精神满满，小咪准备好陪你啦！",
            "早安~ 今天也要顺顺利利、开开心心呀",
        ),
        DayPeriod.EVENING to listOf(
            "傍晚啦，忙了一天辛苦咯，小咪来蹭蹭你~",
            "天色慢慢暗下来了，记得放松一下肩膀和眼睛呀~",
        ),
    )

    fun classifyDayPeriod(hour: Int, minute: Int): DayPeriod {
        val h = hour.coerceIn(0, 23)
        val m = minute.coerceIn(0, 59)
        val minuteOfDay = h * 60 + m
        return when {
            minuteOfDay >= LATE_NIGHT_START_MIN || minuteOfDay < LATE_NIGHT_END_MIN -> DayPeriod.LATE_NIGHT
            minuteOfDay in MORNING_START_MIN until MORNING_END_MIN -> DayPeriod.MORNING
            minuteOfDay in EVENING_START_MIN until LATE_NIGHT_START_MIN -> DayPeriod.EVENING
            else -> DayPeriod.DAYTIME
        }
    }

    fun classifyDayPeriod(calendar: Calendar = Calendar.getInstance()): DayPeriod =
        classifyDayPeriod(
            hour = calendar.get(Calendar.HOUR_OF_DAY),
            minute = calendar.get(Calendar.MINUTE),
        )

    fun adjustBehaviorWeights(
        baseWeights: Map<String, Float>,
        period: DayPeriod,
    ): LinkedHashMap<String, Float> {
        val adjusted = LinkedHashMap<String, Float>(baseWeights.size)
        for ((stateName, rawWeight) in baseWeights) {
            val weight = if (rawWeight.isFinite() && rawWeight > 0f) rawWeight else 0f
            val multiplier = when (period) {
                DayPeriod.LATE_NIGHT -> when {
                    stateName == "sleep" -> 2.2f
                    stateName in WALK_OR_BEG_KEYS -> 0.5f
                    else -> 1.0f
                }

                DayPeriod.MORNING -> when {
                    stateName in WALK_OR_BEG_KEYS -> 1.35f
                    else -> 1.0f
                }

                DayPeriod.DAYTIME, DayPeriod.EVENING -> 1.0f
            }
            adjusted[stateName] = weight * multiplier
        }
        return adjusted
    }

    fun pickContextBubble(
        period: DayPeriod,
        petName: String = "小咪",
        rng: Random = Random.Default,
    ): String? {
        val lines = CONTEXT_BUBBLE_LINES[period] ?: return null
        val chosen = lines[rng.nextInt(lines.size)]
        val cleanName = petName.trim()
        return if (cleanName.isNotEmpty() && cleanName != "小咪") {
            chosen.replace("小咪", cleanName)
        } else {
            chosen
        }
    }
}

data class BatteryReactionResult(
    val suggestedState: String? = null,
    val preferredStates: List<String> = emptyList(),
    val weightMultipliers: Map<String, Float> = emptyMap(),
    val bubbleText: String? = null,
    val isLowBattery: Boolean = false,
    val justStartedCharging: Boolean = false,
)

/**
 * Pure state machine reacting to Android battery level & charging transitions.
 *
 * - Below [lowBatteryThreshold] (default 20%) while unplugged: suggests sleepy/sulky low-energy
 *   postures and emits a gentle reminder bubble with a >= 15-minute cooldown.
 * - On unplugged -> charging transition: triggers one cheerful `patpat` reaction + bubble,
 *   debounced by [chargeDebounceMs] to prevent spam from loose cables.
 */
class BatteryReactionTracker(
    private val lowBatteryThreshold: Int = DEFAULT_LOW_BATTERY_THRESHOLD,
    lowBatteryBubbleCooldownMs: Long = DEFAULT_LOW_BATTERY_BUBBLE_COOLDOWN_MS,
    chargeDebounceMs: Long = DEFAULT_CHARGE_DEBOUNCE_MS,
    petName: String = "小咪",
) {
    private val safeLowCooldownMs: Long = lowBatteryBubbleCooldownMs.coerceAtLeast(MIN_LOW_BATTERY_COOLDOWN_MS)
    private val safeChargeDebounceMs: Long = chargeDebounceMs.coerceAtLeast(0L)
    private val displayPetName: String = petName.trim().ifEmpty { "小咪" }

    private var lastChargingState: Boolean? = null
    private var lastLowBatteryBubbleMs: Long? = null
    private var lastChargeReactionMs: Long? = null

    fun update(levelPercent: Int, isCharging: Boolean, nowMs: Long): BatteryReactionResult {
        val clampedLevel = levelPercent.coerceIn(0, 100)
        val previousCharging = lastChargingState
        lastChargingState = isCharging

        // Unplugged -> Charging transition
        if (previousCharging == false && isCharging) {
            val lastCharge = lastChargeReactionMs
            val canTriggerCharge = lastCharge == null || (nowMs - lastCharge) >= safeChargeDebounceMs
            if (canTriggerCharge) {
                lastChargeReactionMs = nowMs
                return BatteryReactionResult(
                    suggestedState = "patpat",
                    preferredStates = listOf("patpat"),
                    bubbleText = formatLine("充上电啦！${displayPetName}也跟着元气满满~"),
                    isLowBattery = false,
                    justStartedCharging = true,
                )
            }
            return BatteryReactionResult(isLowBattery = false, justStartedCharging = false)
        }

        // Low battery while unplugged
        if (!isCharging && clampedLevel < lowBatteryThreshold) {
            val lastBubble = lastLowBatteryBubbleMs
            val shouldEmitBubble = lastBubble == null || (nowMs - lastBubble) >= safeLowCooldownMs
            val bubble = if (shouldEmitBubble) {
                lastLowBatteryBubbleMs = nowMs
                formatLine("电量只剩 ${clampedLevel}% 啦，${displayPetName}先趴着省点电，记得给手机充电呀~")
            } else {
                null
            }
            val suggested = if (clampedLevel <= 10) "sleep" else "sulk"
            return BatteryReactionResult(
                suggestedState = suggested,
                preferredStates = listOf("sleep", "sulk"),
                weightMultipliers = LOW_BATTERY_WEIGHT_MULTIPLIERS,
                bubbleText = bubble,
                isLowBattery = true,
                justStartedCharging = false,
            )
        }

        return BatteryReactionResult(isLowBattery = false, justStartedCharging = false)
    }

    fun reset() {
        lastChargingState = null
        lastLowBatteryBubbleMs = null
        lastChargeReactionMs = null
    }

    private fun formatLine(text: String): String = text

    companion object {
        const val DEFAULT_LOW_BATTERY_THRESHOLD = 20
        const val MIN_LOW_BATTERY_COOLDOWN_MS = 15L * 60_000L
        const val DEFAULT_LOW_BATTERY_BUBBLE_COOLDOWN_MS = 15L * 60_000L
        const val DEFAULT_CHARGE_DEBOUNCE_MS = 30_000L

        private val LOW_BATTERY_WEIGHT_MULTIPLIERS: Map<String, Float> = mapOf(
            "sleep" to 1.8f,
            "sulk" to 1.5f,
            "walk_left" to 0.5f,
            "walk_right" to 0.5f,
            "walk" to 0.5f,
            "beg" to 0.6f,
        )
    }
}
