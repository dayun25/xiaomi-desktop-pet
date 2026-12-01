package com.xiaomi.desktoppet.model

import org.json.JSONObject

data class PetState(
    val hunger: Int = 85,
    val mood: Int = 85,
    val affection: Int = 10,
    val totalPats: Int = 0,
    val totalFeeds: Int = 0,
) {
    fun clamped(): PetState = copy(
        hunger = hunger.coerceIn(0, 100),
        mood = mood.coerceIn(0, 100),
        affection = affection.coerceIn(0, 9999),
        totalPats = totalPats.coerceIn(0, 1_000_000_000),
        totalFeeds = totalFeeds.coerceIn(0, 1_000_000_000),
    )

    fun pat(): PetState = copy(
        mood = mood + 6,
        affection = affection + 2,
        totalPats = totalPats + 1,
    ).clamped()

    fun feed(amount: Int = 18): PetState {
        val gain = amount.coerceAtLeast(0)
        return copy(
            hunger = hunger + gain,
            mood = mood + 4,
            affection = affection + 3,
            totalFeeds = totalFeeds + 1,
        ).clamped()
    }

    fun tickDecay(hungerDelta: Int = 2, moodDelta: Int = 1): PetState {
        val nextHunger = (hunger - hungerDelta.coerceAtLeast(0)).coerceIn(0, 100)
        val effectiveMoodDelta = if (nextHunger < 35) {
            maxOf(moodDelta.coerceAtLeast(0), 2)
        } else {
            moodDelta.coerceAtLeast(0)
        }
        return copy(
            hunger = nextHunger,
            mood = (mood - effectiveMoodDelta).coerceIn(0, 100),
        ).clamped()
    }

    fun toJson(): String = JSONObject()
        .put("hunger", hunger)
        .put("mood", mood)
        .put("affection", affection)
        .put("total_pats", totalPats)
        .put("total_feeds", totalFeeds)
        .toString()

    companion object {
        fun fromJson(raw: String?): PetState {
            if (raw.isNullOrBlank()) return PetState()
            return try {
                val obj = JSONObject(raw)
                PetState(
                    hunger = obj.optInt("hunger", 85),
                    mood = obj.optInt("mood", 85),
                    affection = obj.optInt("affection", 10),
                    totalPats = obj.optInt("total_pats", 0),
                    totalFeeds = obj.optInt("total_feeds", 0),
                ).clamped()
            } catch (_: Exception) {
                PetState()
            }
        }
    }
}
