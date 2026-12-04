package com.xiaomi.desktoppet.engine

import org.json.JSONObject
import java.time.LocalDate
import java.time.temporal.ChronoUnit

enum class InteractionKind(val key: String) {
    PAT("pat"),
    FEED("feed"),
    CATCH("catch"),
    ;

    companion object {
        fun fromKey(raw: String?): InteractionKind? {
            if (raw.isNullOrBlank()) return null
            val normalized = raw.trim().lowercase()
            return entries.firstOrNull { it.key == normalized }
        }
    }
}

data class AffinityTier(
    val level: Int,
    val title: String,
    val minScore: Int,
)

data class InteractionFxSpec(
    val id: String,
    val label: String,
    val emoji: String,
)

data class AccessorySpec(
    val id: String,
    val label: String,
    val emoji: String,
    val unlockLevel: Int,
)

object CompanionStatsEngine {
    val AFFINITY_TIERS: List<AffinityTier> = listOf(
        AffinityTier(level = 1, title = "初次见面", minScore = 0),
        AffinityTier(level = 2, title = "熟络伙伴", minScore = 15),
        AffinityTier(level = 3, title = "粘人小跟班", minScore = 50),
        AffinityTier(level = 4, title = "贴心小棉袄", minScore = 120),
        AffinityTier(level = 5, title = "灵魂猫搭子", minScore = 260),
    )

    const val DEFAULT_INTERACTION_FX = "pink_hearts"

    val INTERACTION_FX_CATALOG: List<InteractionFxSpec> = listOf(
        InteractionFxSpec(id = "pink_hearts", label = "粉红爱心", emoji = "💗"),
        InteractionFxSpec(id = "gold_stars", label = "暖金星光", emoji = "✨"),
        InteractionFxSpec(id = "sakura_petals", label = "樱花花瓣", emoji = "🌸"),
        InteractionFxSpec(id = "rainbow_hearts", label = "彩虹爱心", emoji = "🌈"),
    )

    private val fxById: Map<String, InteractionFxSpec> = INTERACTION_FX_CATALOG.associateBy { it.id }

    fun normalizeInteractionFx(raw: String?): String {
        val key = raw?.trim().orEmpty()
        return if (key in fxById) key else DEFAULT_INTERACTION_FX
    }

    val ACCESSORY_CATALOG: List<AccessorySpec> = listOf(
        AccessorySpec(id = "none", label = "无", emoji = "", unlockLevel = 1),
        AccessorySpec(id = "bow", label = "小领结", emoji = "🎀", unlockLevel = 1),
        AccessorySpec(id = "sunglasses", label = "酷墨镜", emoji = "🕶️", unlockLevel = 3),
        AccessorySpec(id = "crown", label = "小皇冠", emoji = "👑", unlockLevel = 4),
        AccessorySpec(id = "santa_hat", label = "圣诞帽", emoji = "🎅", unlockLevel = 5),
    )

    private val accessoryById: Map<String, AccessorySpec> = ACCESSORY_CATALOG.associateBy { it.id }

    fun tierForScore(score: Int): AffinityTier {
        val safeScore = score.coerceAtLeast(0)
        var resolved = AFFINITY_TIERS.first()
        for (tier in AFFINITY_TIERS) {
            if (safeScore >= tier.minScore) {
                resolved = tier
            }
        }
        return resolved
    }

    fun getAccessorySpec(accessoryId: String?): AccessorySpec {
        if (accessoryId.isNullOrBlank()) return accessoryById.getValue("none")
        return accessoryById[accessoryId.trim()] ?: accessoryById.getValue("none")
    }

    fun unlockedAccessories(level: Int): List<AccessorySpec> {
        val safeLevel = level.coerceAtLeast(1)
        return ACCESSORY_CATALOG.filter { it.unlockLevel <= safeLevel }
    }

    fun isAccessoryUnlocked(accessoryId: String?, level: Int): Boolean {
        if (accessoryId.isNullOrBlank()) return false
        val spec = accessoryById[accessoryId.trim()] ?: return false
        return level.coerceAtLeast(1) >= spec.unlockLevel
    }

    internal fun parseIsoDate(raw: String?): LocalDate? {
        if (raw.isNullOrBlank()) return null
        return try {
            LocalDate.parse(raw.trim())
        } catch (_: Exception) {
            null
        }
    }

    internal fun resolveToday(today: String?): LocalDate =
        parseIsoDate(today) ?: LocalDate.now()
}

data class CompanionStats(
    val firstSeenDate: String = "",
    val totalPats: Int = 0,
    val totalFeeds: Int = 0,
    val totalCatches: Int = 0,
    val todayDate: String = "",
    val todayPats: Int = 0,
    val todayFeeds: Int = 0,
    val todayCatches: Int = 0,
) {
    fun clamped(): CompanionStats = copy(
        firstSeenDate = CompanionStatsEngine.parseIsoDate(firstSeenDate)?.toString().orEmpty(),
        totalPats = totalPats.coerceIn(0, MAX_COUNT),
        totalFeeds = totalFeeds.coerceIn(0, MAX_COUNT),
        totalCatches = totalCatches.coerceIn(0, MAX_COUNT),
        todayDate = CompanionStatsEngine.parseIsoDate(todayDate)?.toString().orEmpty(),
        todayPats = todayPats.coerceIn(0, MAX_COUNT),
        todayFeeds = todayFeeds.coerceIn(0, MAX_COUNT),
        todayCatches = todayCatches.coerceIn(0, MAX_COUNT),
    )

    fun companionDays(today: String? = null): Int {
        val current = CompanionStatsEngine.resolveToday(today)
        val first = CompanionStatsEngine.parseIsoDate(firstSeenDate) ?: return 1
        val days = ChronoUnit.DAYS.between(first, current).toInt()
        return (days + 1).coerceAtLeast(1)
    }

    fun affinityScore(): Int =
        totalPats.coerceAtLeast(0) +
            totalFeeds.coerceAtLeast(0) * 2 +
            totalCatches.coerceAtLeast(0) * 2

    fun affinityTier(): AffinityTier = CompanionStatsEngine.tierForScore(affinityScore())

    fun nextAffinityTier(): AffinityTier? {
        val currentLevel = affinityTier().level
        return CompanionStatsEngine.AFFINITY_TIERS.firstOrNull { it.level > currentLevel }
    }

    fun withDateRollover(today: String? = null): CompanionStats {
        val todayStr = CompanionStatsEngine.resolveToday(today).toString()
        val firstSeen = CompanionStatsEngine.parseIsoDate(firstSeenDate)?.toString() ?: todayStr
        if (todayDate == todayStr) {
            return if (firstSeen == firstSeenDate) this else copy(firstSeenDate = firstSeen)
        }
        return copy(
            firstSeenDate = firstSeen,
            todayDate = todayStr,
            todayPats = 0,
            todayFeeds = 0,
            todayCatches = 0,
        )
    }

    fun recordInteraction(kind: InteractionKind, today: String? = null): CompanionStats {
        val base = withDateRollover(today)
        return when (kind) {
            InteractionKind.PAT -> base.copy(
                totalPats = base.totalPats + 1,
                todayPats = base.todayPats + 1,
            )

            InteractionKind.FEED -> base.copy(
                totalFeeds = base.totalFeeds + 1,
                todayFeeds = base.todayFeeds + 1,
            )

            InteractionKind.CATCH -> base.copy(
                totalCatches = base.totalCatches + 1,
                todayCatches = base.todayCatches + 1,
            )
        }.clamped()
    }

    fun recordInteraction(kind: String, today: String? = null): CompanionStats {
        val resolved = InteractionKind.fromKey(kind)
            ?: throw IllegalArgumentException("Unsupported interaction kind: $kind")
        return recordInteraction(resolved, today = today)
    }

    fun toJsonObject(): JSONObject = JSONObject()
        .put("first_seen_date", firstSeenDate)
        .put("total_pats", totalPats)
        .put("total_feeds", totalFeeds)
        .put("total_catches", totalCatches)
        .put("today_date", todayDate)
        .put("today_pats", todayPats)
        .put("today_feeds", todayFeeds)
        .put("today_catches", todayCatches)

    fun toJson(): String = toJsonObject().toString()

    companion object {
        private const val MAX_COUNT = 1_000_000_000

        fun fromJsonObject(obj: JSONObject): CompanionStats = CompanionStats(
            firstSeenDate = obj.optString("first_seen_date", ""),
            totalPats = obj.optInt("total_pats", 0),
            totalFeeds = obj.optInt("total_feeds", 0),
            totalCatches = obj.optInt("total_catches", 0),
            todayDate = obj.optString("today_date", ""),
            todayPats = obj.optInt("today_pats", 0),
            todayFeeds = obj.optInt("today_feeds", 0),
            todayCatches = obj.optInt("today_catches", 0),
        ).clamped()

        fun fromJson(raw: String?): CompanionStats {
            if (raw.isNullOrBlank()) return CompanionStats()
            return try {
                fromJsonObject(JSONObject(raw))
            } catch (_: Exception) {
                CompanionStats()
            }
        }
    }
}
