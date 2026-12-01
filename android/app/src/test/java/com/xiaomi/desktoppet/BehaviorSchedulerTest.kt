package com.xiaomi.desktoppet

import com.xiaomi.desktoppet.engine.BehaviorScheduler
import com.xiaomi.desktoppet.model.PetState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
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
    fun resolveWalkBoundaryReversesAtScreenEdges() {
        val (leftState, leftX) = BehaviorScheduler.resolveWalkBoundary(
            state = "walk_left",
            x = -10f,
            width = 200,
            minX = 0,
            maxX = 1080,
        )
        assertEquals("walk_right", leftState)
        assertEquals(0f, leftX, 0.01f)

        val (rightState, rightX) = BehaviorScheduler.resolveWalkBoundary(
            state = "walk_right",
            x = 900f,
            width = 200,
            minX = 0,
            maxX = 1080,
        )
        assertEquals("walk_left", rightState)
        assertEquals(880f, rightX, 0.01f)
    }

    @Test
    fun nonStandStateReturnsToStand() {
        val scheduler = BehaviorScheduler(
            availableStates = listOf("stand", "walk_left", "walk_right", "sleep"),
            rng = Random(42),
        )
        val decision = scheduler.nextDecision("sleep", PetState())
        assertEquals("stand", decision.nextState)
        assertTrue(decision.durationSec in 4.0f..8.0f)
    }

    @Test
    fun lowFallNeverTriggersSulk() {
        val scheduler = BehaviorScheduler(rng = Random(7))
        repeat(50) {
            assertFalse(scheduler.shouldSulkAfterFall(200f))
        }
    }
}
