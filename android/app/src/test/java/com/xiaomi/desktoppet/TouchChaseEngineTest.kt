package com.xiaomi.desktoppet

import com.xiaomi.desktoppet.engine.TouchChaseEngine
import com.xiaomi.desktoppet.engine.TouchChasePhase
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.random.Random

class TouchChaseEngineTest {

    @Test
    fun highFingertipCausesWaitingBelowWithoutMidAirCatch() {
        val engine = TouchChaseEngine(density = 2f, rng = Random(1))
        engine.configureArena(
            arenaWidthPx = 1080f,
            arenaHeightPx = 1400f,
            catWidthPx = 220f,
            catHeightPx = 220f,
            bottomPaddingPx = 40f,
            resetCatPosition = true,
        )

        // Place finger high near top of arena, directly above the cat's paw X
        val (pawX, _) = engine.pawTipPosition()
        engine.onFingerDownOrMove(pawX, 120f)
        repeat(40) {
            engine.step(0.02f)
        }
        val state = engine.snapshot()
        assertEquals(TouchChasePhase.WAITING, state.phase)
        assertEquals(0, state.catchCount)
    }

    @Test
    fun reachableFingertipTriggersChase2DCatch035sHoldAndHeartRelease() {
        val engine = TouchChaseEngine(density = 2f, rng = Random(2))
        engine.configureArena(
            arenaWidthPx = 1080f,
            arenaHeightPx = 1400f,
            catWidthPx = 220f,
            catHeightPx = 220f,
            bottomPaddingPx = 40f,
            resetCatPosition = false,
        )
        engine.setCatX(100f)

        val (_, pawY) = engine.pawTipPosition()
        val targetX = 520f
        engine.onFingerDownOrMove(targetX, pawY)
        assertEquals(TouchChasePhase.CHASING, engine.snapshot().phase)
        assertEquals("walk_right", engine.snapshot().poseState)

        // Step until cat reaches and catches target via true 2D paw-tip hit test
        var caughtState = engine.snapshot()
        for (i in 0 until 150) {
            caughtState = engine.step(0.02f)
            if (caughtState.phase == TouchChasePhase.HOLDING) break
        }
        assertEquals(TouchChasePhase.HOLDING, caughtState.phase)
        assertEquals(1, caughtState.catchCount)
        assertEquals("stand", caughtState.poseState)
        assertEquals(targetX, caughtState.holdX!!, 0.01f)
        assertEquals(pawY, caughtState.holdY!!, 0.01f)
        assertEquals(TouchChaseEngine.HOLD_DURATION_SEC, caughtState.holdRemainingSec, 0.025f)

        // Moving finger while HOLDING must keep the in-game marker fixed at holdX/holdY!
        engine.onFingerDownOrMove(900f, 300f)
        val duringHold = engine.step(0.10f)
        assertEquals(TouchChasePhase.HOLDING, duringHold.phase)
        assertEquals(targetX, duringHold.holdX!!, 0.01f)

        // Advance past 0.35s hold duration -> releases cleanly with floating heart particles
        var released = duringHold
        for (i in 0 until 25) {
            released = engine.step(0.02f)
            if (released.phase == TouchChasePhase.RELEASED) break
        }
        assertEquals(TouchChasePhase.RELEASED, released.phase)
        assertNull(released.holdX)
        assertTrue("Expected floating heart particles on release", released.hearts.isNotEmpty())
    }

    @Test
    fun fingerUpAndBackgroundImmediatelyCancelActiveHold() {
        val engine = TouchChaseEngine(density = 2f, rng = Random(3))
        engine.configureArena(1080f, 1400f, 220f, 220f, 40f, resetCatPosition = true)

        val (pawX, pawY) = engine.pawTipPosition()
        engine.onFingerDownOrMove(pawX, pawY)
        assertEquals(TouchChasePhase.HOLDING, engine.snapshot().phase)
        assertNotNull(engine.snapshot().holdX)

        // Finger lift immediately clears hold
        engine.onFingerUp()
        val afterUp = engine.snapshot()
        assertEquals(TouchChasePhase.IDLE, afterUp.phase)
        assertNull(afterUp.holdX)
        assertNull(afterUp.targetX)

        // Catch again, then simulate backgrounding / Back button
        engine.onFingerDownOrMove(pawX, pawY)
        assertEquals(TouchChasePhase.HOLDING, engine.snapshot().phase)
        engine.onCancelOrBackground()
        val afterBg = engine.snapshot()
        assertEquals(TouchChasePhase.IDLE, afterBg.phase)
        assertNull(afterBg.holdX)
        assertTrue(afterBg.hearts.isEmpty())
    }
}
