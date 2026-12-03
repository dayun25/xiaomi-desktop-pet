package com.xiaomi.desktoppet

import com.xiaomi.desktoppet.engine.BatteryReactionTracker
import com.xiaomi.desktoppet.engine.ContextAwarenessEngine
import com.xiaomi.desktoppet.engine.DayPeriod
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.random.Random

class ContextAwarenessEngineTest {

    @Test
    fun classifyDayPeriodMatchesDesktopBoundaries() {
        assertEquals(DayPeriod.EVENING, ContextAwarenessEngine.classifyDayPeriod(23, 29))
        assertEquals(DayPeriod.LATE_NIGHT, ContextAwarenessEngine.classifyDayPeriod(23, 30))
        assertEquals(DayPeriod.LATE_NIGHT, ContextAwarenessEngine.classifyDayPeriod(0, 0))
        assertEquals(DayPeriod.LATE_NIGHT, ContextAwarenessEngine.classifyDayPeriod(5, 59))
        assertEquals(DayPeriod.DAYTIME, ContextAwarenessEngine.classifyDayPeriod(6, 0))
        assertEquals(DayPeriod.DAYTIME, ContextAwarenessEngine.classifyDayPeriod(6, 29))
        assertEquals(DayPeriod.MORNING, ContextAwarenessEngine.classifyDayPeriod(6, 30))
        assertEquals(DayPeriod.MORNING, ContextAwarenessEngine.classifyDayPeriod(9, 29))
        assertEquals(DayPeriod.DAYTIME, ContextAwarenessEngine.classifyDayPeriod(9, 30))
        assertEquals(DayPeriod.DAYTIME, ContextAwarenessEngine.classifyDayPeriod(17, 59))
        assertEquals(DayPeriod.EVENING, ContextAwarenessEngine.classifyDayPeriod(18, 0))
    }

    @Test
    fun adjustBehaviorWeightsAppliesPeriodMultipliersWithoutMutatingInput() {
        val base = linkedMapOf(
            "stand" to 0.30f,
            "sleep" to 0.10f,
            "walk" to 0.20f,
            "walk_left" to 0.16f,
            "walk_right" to 0.16f,
            "beg" to 0.08f,
        )

        val night = ContextAwarenessEngine.adjustBehaviorWeights(base, DayPeriod.LATE_NIGHT)
        assertEquals(0.10f, base["sleep"]!!, 1e-5f)
        assertEquals(0.22f, night["sleep"]!!, 1e-5f)
        assertEquals(0.10f, night["walk"]!!, 1e-5f)
        assertEquals(0.08f, night["walk_left"]!!, 1e-5f)
        assertEquals(0.08f, night["walk_right"]!!, 1e-5f)
        assertEquals(0.04f, night["beg"]!!, 1e-5f)
        assertEquals(0.30f, night["stand"]!!, 1e-5f)

        val morning = ContextAwarenessEngine.adjustBehaviorWeights(base, DayPeriod.MORNING)
        assertEquals(0.27f, morning["walk"]!!, 1e-5f)
        assertEquals(0.216f, morning["walk_left"]!!, 1e-5f)
        assertEquals(0.108f, morning["beg"]!!, 1e-5f)
        assertEquals(0.10f, morning["sleep"]!!, 1e-5f)

        val daytime = ContextAwarenessEngine.adjustBehaviorWeights(base, DayPeriod.DAYTIME)
        val evening = ContextAwarenessEngine.adjustBehaviorWeights(base, DayPeriod.EVENING)
        assertEquals(base, daytime)
        assertEquals(base, evening)
    }

    @Test
    fun pickContextBubbleAppliesPetNameAndSkipsDaytime() {
        val rng = Random(11)
        val night = ContextAwarenessEngine.pickContextBubble(DayPeriod.LATE_NIGHT, petName = "小灰", rng = rng)
        val morning = ContextAwarenessEngine.pickContextBubble(DayPeriod.MORNING, petName = "小灰", rng = rng)
        val evening = ContextAwarenessEngine.pickContextBubble(DayPeriod.EVENING, petName = "小灰", rng = rng)
        val daytime = ContextAwarenessEngine.pickContextBubble(DayPeriod.DAYTIME, petName = "小灰", rng = rng)

        assertNotNull(night)
        assertNotNull(morning)
        assertNotNull(evening)
        assertFalse(night!!.contains("小咪"))
        assertFalse(morning!!.contains("小咪"))
        assertFalse(evening!!.contains("小咪"))
        assertNull(daytime)
    }

    @Test
    fun batteryReactionTrackerHandlesLowBatteryCooldownAndChargeDebounce() {
        val tracker = BatteryReactionTracker(petName = "小灰")
        var nowMs = 1_000_000L

        // Normal unplugged state -> no reaction
        val normal = tracker.update(levelPercent = 65, isCharging = false, nowMs = nowMs)
        assertFalse(normal.isLowBattery)
        assertFalse(normal.justStartedCharging)
        assertNull(normal.bubbleText)

        // Drops below 20% while unplugged -> low battery state + first bubble
        nowMs += 60_000L
        val low1 = tracker.update(levelPercent = 18, isCharging = false, nowMs = nowMs)
        assertTrue(low1.isLowBattery)
        assertTrue(low1.suggestedState == "sleep" || low1.suggestedState == "sulk")
        assertTrue(low1.preferredStates.containsAll(listOf("sleep", "sulk")))
        assertNotNull(low1.bubbleText)
        assertTrue(low1.bubbleText!!.contains("小灰"))

        // 10 minutes later (< 15 min cooldown) -> still low battery, but bubble suppressed
        nowMs += 10L * 60_000L
        val low2 = tracker.update(levelPercent = 15, isCharging = false, nowMs = nowMs)
        assertTrue(low2.isLowBattery)
        assertNull(low2.bubbleText)

        // 5+ minutes later (>= 15 min cooldown) -> bubble allowed again
        nowMs += 5L * 60_000L + 1_000L
        val low3 = tracker.update(levelPercent = 9, isCharging = false, nowMs = nowMs)
        assertTrue(low3.isLowBattery)
        assertEquals("sleep", low3.suggestedState)
        assertNotNull(low3.bubbleText)

        // Plug in charger -> immediate happy patpat reaction + charging bubble
        nowMs += 10_000L
        val plugged = tracker.update(levelPercent = 9, isCharging = true, nowMs = nowMs)
        assertTrue(plugged.justStartedCharging)
        assertFalse(plugged.isLowBattery)
        assertEquals("patpat", plugged.suggestedState)
        assertNotNull(plugged.bubbleText)

        // Loose cable unplug & replug within 30s debounce -> does NOT spam charging bubble
        nowMs += 3_000L
        tracker.update(levelPercent = 10, isCharging = false, nowMs = nowMs)
        nowMs += 3_000L
        val jitterPlug = tracker.update(levelPercent = 10, isCharging = true, nowMs = nowMs)
        assertFalse(jitterPlug.justStartedCharging)
        assertNull(jitterPlug.bubbleText)

        // After debounce expires, a genuine new plug-in triggers again
        nowMs += 40_000L
        tracker.update(levelPercent = 40, isCharging = false, nowMs = nowMs)
        nowMs += 2_000L
        val freshPlug = tracker.update(levelPercent = 40, isCharging = true, nowMs = nowMs)
        assertTrue(freshPlug.justStartedCharging)
        assertEquals("patpat", freshPlug.suggestedState)
        assertNotNull(freshPlug.bubbleText)
    }
}
