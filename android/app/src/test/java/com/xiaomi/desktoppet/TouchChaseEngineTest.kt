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
    fun highFingertipTriggersCrouchPounceMidAirCatchAndLanding() {
        val engine = TouchChaseEngine(density = 2f, rng = Random(1))
        engine.configureArena(
            arenaWidthPx = 1080f,
            arenaHeightPx = 1400f,
            catWidthPx = 220f,
            catHeightPx = 220f,
            bottomPaddingPx = 40f,
            resetCatPosition = true,
        )

        val groundY = engine.groundCatY
        val targetX = 560f
        val targetY = 620f
        engine.onFingerDownOrMove(targetX, targetY)

        var sawCrouch = false
        var sawPounce = false
        var sawHold = false
        var sawFall = false
        var sawReleased = false
        var minY = groundY

        for (i in 0 until 200) {
            val st = engine.step(0.02f)
            minY = minOf(minY, st.catY)
            when (st.phase) {
                TouchChasePhase.CROUCHING -> sawCrouch = true
                TouchChasePhase.POUNCING -> sawPounce = true
                TouchChasePhase.HOLDING -> sawHold = true
                TouchChasePhase.FALLING -> sawFall = true
                TouchChasePhase.RELEASED -> {
                    sawReleased = true
                    break
                }
                else -> Unit
            }
        }

        val finalState = engine.snapshot()
        assertTrue("Expected crouch telegraph before jump", sawCrouch)
        assertTrue("Expected parabolic pounce phase", sawPounce)
        assertTrue("Expected mid-air catch hold", sawHold)
        assertTrue("Expected falling back to ground after airborne catch", sawFall)
        assertTrue("Expected clean release after landing", sawReleased)
        assertTrue("Cat must jump well above ground", minY < groundY - 220f)
        assertEquals(1, finalState.catchCount)
        assertEquals(0, finalState.missCount)
        assertEquals(groundY, finalState.catY, 0.5f)
        assertTrue("Expected floating heart particles on catch release", finalState.hearts.isNotEmpty())
    }

    @Test
    fun dodgedPounceLandsInMissedSulkWithoutCatchAndResumes() {
        val engine = TouchChaseEngine(density = 2f, rng = Random(7))
        engine.configureArena(
            arenaWidthPx = 1080f,
            arenaHeightPx = 1400f,
            catWidthPx = 220f,
            catHeightPx = 220f,
            bottomPaddingPx = 40f,
            resetCatPosition = true,
        )

        val groundY = engine.groundCatY
        engine.onFingerDownOrMove(560f, 640f)

        var dodged = false
        var sawMissed = false
        var sawRecovered = false

        for (i in 0 until 220) {
            val st = engine.step(0.02f)
            if (st.phase == TouchChasePhase.POUNCING && !dodged) {
                // Player dodges finger far away right after takeoff!
                engine.onFingerDownOrMove(120f, 320f)
                dodged = true
            }
            if (st.phase == TouchChasePhase.MISSED) {
                sawMissed = true
                assertEquals("sulk", st.poseState)
            } else if (sawMissed && (st.phase == TouchChasePhase.CHASING || st.phase == TouchChasePhase.CROUCHING)) {
                sawRecovered = true
                break
            }
        }

        val finalState = engine.snapshot()
        assertTrue("Expected pounce launch before dodge", dodged)
        assertTrue("Expected MISSED sulk state on dodged pounce", sawMissed)
        assertTrue("Expected recovery back to chasing after sulk", sawRecovered)
        assertEquals(0, finalState.catchCount)
        assertEquals(1, finalState.missCount)
        assertTrue("Missed pounce should not spawn catch hearts", finalState.hearts.isEmpty())
        assertEquals(groundY, finalState.catY, 0.5f)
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
