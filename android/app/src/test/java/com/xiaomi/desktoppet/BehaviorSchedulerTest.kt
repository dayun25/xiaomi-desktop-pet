package com.xiaomi.desktoppet

import com.xiaomi.desktoppet.engine.BehaviorScheduler
import com.xiaomi.desktoppet.engine.DayPeriod
import com.xiaomi.desktoppet.model.PetManifest
import com.xiaomi.desktoppet.model.PetState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.random.Random

class BehaviorSchedulerTest {

    @Test
    fun petStatePatFeedDecayAndJsonRoundTrip() {
        var state = PetState(hunger = 80, mood = 80, affection = 10)
        state = state.pat()
        assertEquals(86, state.mood)
        assertEquals(12, state.affection)
        assertEquals(1, state.totalPats)

        state = state.feed(18)
        assertEquals(98, state.hunger)
        assertEquals(90, state.mood)
        assertEquals(15, state.affection)
        assertEquals(1, state.totalFeeds)

        val restored = PetState.fromJson(state.toJson())
        assertEquals(state, restored)

        val hungryDecayed = PetState(hunger = 30, mood = 50).tickDecay()
        assertEquals(28, hungryDecayed.hunger)
        assertEquals(48, hungryDecayed.mood)
    }

    @Test
    fun resolveWalkBoundaryStopsAtEdgesByDefaultAndCanReverseWhenRequested() {
        val (stopLeft, leftX) = BehaviorScheduler.resolveWalkBoundary(
            state = "walk_left",
            x = -10f,
            width = 200,
            minX = 0,
            maxX = 1080,
            stopAtBoundary = true,
        )
        assertEquals("stand", stopLeft)
        assertEquals(0f, leftX, 0.01f)

        val (revRight, rightX) = BehaviorScheduler.resolveWalkBoundary(
            state = "walk_right",
            x = 900f,
            width = 200,
            minX = 0,
            maxX = 1080,
            stopAtBoundary = false,
        )
        assertEquals("walk_left", revRight)
        assertEquals(880f, rightX, 0.01f)
    }

    @Test
    fun block00ThirtyMinuteSimulationHasMinuteScaleRhythmAndFiniteSuccessors() {
        val allStates = listOf(
            "stand",
            "walk_left",
            "walk_right",
            "sleep",
            "easter_sploot",
            "easter_belly",
            "easter_pillow",
        )
        val scheduler = BehaviorScheduler(availableStates = allStates, rng = Random(20261202))
        val petState = PetState(hunger = 70, mood = 70)

        var elapsedSec = 0f
        var currentState = "stand"
        var currentX = 400f
        val petWidth = 200f
        val minX = 0f
        val maxX = 1080f

        var transitions = 0
        var sawRestToSleep = false
        var sawExtendCurrent = false
        var sawWalkWithTarget = false

        while (elapsedSec < 1800f) {
            val decision = scheduler.nextDecision(
                currentState = currentState,
                petState = petState,
                currentX = currentX,
                petWidthPx = petWidth,
                minX = minX,
                maxX = maxX,
                walkSpeedPxPerSec = 90f,
                dayPeriod = DayPeriod.DAYTIME,
            )

            // Verify minute-scale durations per Block 00 table
            when (decision.nextState) {
                "stand" -> assertTrue(decision.durationSec in 90f..210f)
                "walk_left", "walk_right" -> {
                    assertTrue(decision.durationSec in 8f..20f)
                    assertNotNull(decision.targetX)
                    assertTrue(decision.targetX!! in minX..(maxX - petWidth))
                    sawWalkWithTarget = true
                    currentX = decision.targetX!!
                }
                in PetManifest.EASTER_STATE_NAMES -> assertTrue(decision.durationSec in 120f..300f)
                "sleep" -> assertTrue(decision.durationSec in 180f..420f)
            }

            // Verify finite successor constraints
            if (currentState in PetManifest.EASTER_STATE_NAMES) {
                // Must stay same rest, go to sleep, or sit up to stand — never hop to another easter pose!
                assertTrue(
                    "Unexpected rest successor $currentState -> ${decision.nextState}",
                    decision.nextState == currentState || decision.nextState == "sleep" || decision.nextState == "stand",
                )
                if (decision.nextState == "sleep") sawRestToSleep = true
            }
            if (currentState == "sleep") {
                assertTrue(decision.nextState == "sleep" || decision.nextState == "stand")
            }
            if (currentState == "walk_left" || currentState == "walk_right") {
                assertFalse("Should not bounce straight back to walking", decision.nextState.startsWith("walk_"))
            }
            if (decision.extendCurrent) {
                assertEquals(currentState, decision.nextState)
                sawExtendCurrent = true
            }

            elapsedSec += decision.durationSec
            currentState = decision.nextState
            transitions++
        }

        // Minute-scale rhythm means 30 minutes should have reasonable calm transition count (< 40).
        assertTrue("Expected calm minute-scale transitions in 30m, got $transitions", transitions in 6..40)
        assertTrue("Expected at least one walk with reachable targetX", sawWalkWithTarget)
        assertTrue("Expected at least one extendCurrent decision", sawExtendCurrent)

        // Verify easter_sploot can transition directly to sleep over a larger sample.
        val restSampler = BehaviorScheduler(availableStates = allStates, rng = Random(99))
        repeat(40) {
            val d = restSampler.nextDecision("easter_sploot", petState)
            if (d.nextState == "sleep") sawRestToSleep = true
        }
        assertTrue("Expected easter_sploot -> sleep direct transition", sawRestToSleep)
    }

    @Test
    fun hunger34Vs35AndMood79Vs80ChangeCandidateWeightsAsSpecified() {
        val allStates = listOf(
            "stand",
            "walk_left",
            "walk_right",
            "sleep",
            "easter_sploot",
            "easter_belly",
            "easter_pillow",
        )
        val scheduler = BehaviorScheduler(availableStates = allStates, rng = Random(123))

        val hungry34 = scheduler.candidateWeights("stand", PetState(hunger = 34, mood = 60), dayPeriod = DayPeriod.DAYTIME)
        val normal35 = scheduler.candidateWeights("stand", PetState(hunger = 35, mood = 60), dayPeriod = DayPeriod.DAYTIME)
        val quiet34 = (hungry34["stand"] ?: 0f) + (hungry34["sleep"] ?: 0f)
        val quiet35 = (normal35["stand"] ?: 0f) + (normal35["sleep"] ?: 0f)
        assertTrue("Hunger 34 should prefer quiet waiting over 35", quiet34 > quiet35)
        val walk34 = (hungry34["walk_left"] ?: 0f) + (hungry34["walk_right"] ?: 0f)
        val walk35 = (normal35["walk_left"] ?: 0f) + (normal35["walk_right"] ?: 0f)
        assertTrue("Hunger 34 should walk less than 35", walk34 < walk35)

        val mood79 = scheduler.candidateWeights("stand", PetState(hunger = 80, mood = 79), dayPeriod = DayPeriod.DAYTIME)
        val mood80 = scheduler.candidateWeights("stand", PetState(hunger = 80, mood = 80), dayPeriod = DayPeriod.DAYTIME)
        val walk79 = (mood79["walk_left"] ?: 0f) + (mood79["walk_right"] ?: 0f)
        val walk80 = (mood80["walk_left"] ?: 0f) + (mood80["walk_right"] ?: 0f)
        assertTrue("Mood 80 should boost exploration over 79", walk80 > walk79)
        assertTrue(
            "Mood 80 should boost easter_belly over 79",
            (mood80["easter_belly"] ?: 0f) > (mood79["easter_belly"] ?: 0f),
        )
    }

    @Test
    fun petNameReplacesXiaoMiInChineseBubbleLines() {
        val xiaohuiScheduler = BehaviorScheduler(rng = Random(1), petName = "小灰")
        val recallLine = xiaohuiScheduler.pickLine("recall")
        assertTrue("Expected 小灰 in line: $recallLine", recallLine.contains("小灰"))
        assertFalse("Should not contain 小咪 in 小灰 line: $recallLine", recallLine.contains("小咪"))
    }

    @Test
    fun lowFallNeverTriggersSulk() {
        val scheduler = BehaviorScheduler(rng = Random(7))
        repeat(50) {
            assertFalse(scheduler.shouldSulkAfterFall(200f))
        }
    }
}
