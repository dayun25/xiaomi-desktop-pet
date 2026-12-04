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
        val targetY = 980f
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
        assertTrue("Cat must jump well above ground", minY < groundY - 150f)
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

    @Test
    fun pounceRandomizesSideProfileStylesAndAdvancesFrameProgress() {
        val engine = TouchChaseEngine(density = 2f, rng = Random(7))
        engine.configureArena(1080f, 1400f, 200f, 200f, 40f, resetCatPosition = true)
        engine.configurePounceStyles(listOf("pounce_leap", "pounce_reach", "play_fight"))

        val seenStyles = mutableSetOf<String>()
        val seenDirs = mutableSetOf<String>()
        val firstJumpProgress = mutableListOf<Float>()

        for (jumpIdx in 0 until 6) {
            val goRight = jumpIdx % 2 == 0
            val catCenter = engine.snapshot().catX + 100f
            val aimX = (catCenter + if (goRight) 180f else -180f).coerceIn(80f, 1000f)
            val aimY = 620f
            val dodgeX = if (goRight) 60f else 1020f

            engine.onFingerDownOrMove(aimX, aimY)
            var launched = false
            for (stepIdx in 0 until 200) {
                val st = engine.step(0.02f)
                if (jumpIdx == 0 && (st.phase == TouchChasePhase.CROUCHING || st.phase == TouchChasePhase.POUNCING)) {
                    st.frameProgress?.let { firstJumpProgress.add(it) }
                }
                if (!launched && st.phase == TouchChasePhase.POUNCING) {
                    launched = true
                    seenStyles.add(st.pounceStyle)
                    if (st.pounceStyle == "pounce_leap" || st.pounceStyle == "pounce_reach") {
                        val suffix = if (goRight) "_right" else "_left"
                        assertTrue("Expected $suffix for ${st.poseState}", st.poseState.endsWith(suffix))
                        seenDirs.add(suffix)
                    }
                    // Dodge away so cat misses and recovers cleanly for next jump
                    engine.onFingerDownOrMove(dodgeX, 200f)
                }
                if (launched && st.phase == TouchChasePhase.MISSED) {
                    // Step through sulk + cooldown
                    repeat(70) { engine.step(0.02f) }
                    break
                }
            }
            assertTrue("Expected jump #$jumpIdx to launch", launched)
        }

        assertTrue("Expected pounce_leap in $seenStyles", "pounce_leap" in seenStyles)
        assertTrue("Expected pounce_reach in $seenStyles", "pounce_reach" in seenStyles)
        assertEquals(setOf("_right", "_left"), seenDirs)
        assertTrue("Expected multi-frame progress across jump", firstJumpProgress.size >= 10)
        assertTrue("Expected progress to start low", firstJumpProgress.first() < 0.25f)
        assertTrue("Expected progress to advance near end", firstJumpProgress.last() > 0.70f)
    }

    @Test
    fun pounceHeightFollowsFingertipAltitudeAndCapsByCatBodySize() {
        fun simulateJump(catSizePx: Float, targetY: Float): Triple<Float, Boolean, Boolean> {
            val engine = TouchChaseEngine(density = 2f, rng = Random(5))
            engine.configureArena(1080f, 1400f, catSizePx, catSizePx, 40f, resetCatPosition = true)
            val groundY = engine.groundCatY
            val targetX = engine.snapshot().catX + catSizePx * 0.85f
            engine.onFingerDownOrMove(targetX, targetY)

            var maxRise = 0f
            var caught = false
            var missed = false
            for (i in 0 until 200) {
                val st = engine.step(0.02f)
                maxRise = maxOf(maxRise, groundY - st.catY)
                if (st.phase == TouchChasePhase.HOLDING) {
                    caught = true
                    break
                }
                if (st.phase == TouchChasePhase.MISSED) {
                    missed = true
                    break
                }
            }
            return Triple(maxRise, caught, missed)
        }

        // 1. Same cat (220px): lower fingertip -> lower jump; higher fingertip -> higher jump
        val (lowRise, lowCaught, _) = simulateJump(220f, 1120f)
        val (highRise, highCaught, _) = simulateJump(220f, 970f)
        assertTrue("Expected catch on low target", lowCaught)
        assertTrue("Expected catch on high target", highCaught)
        assertTrue("Higher fingertip must produce higher jump ($highRise vs $lowRise)", highRise > lowRise + 100f)

        // 2. Same high fingertip (970f): tiny cat (80px) leaps to its max cap (~108px), falls short & sulks; big cat (220px) catches!
        val (tinyRise, tinyCaught, tinyMissed) = simulateJump(80f, 970f)
        assertTrue("Tiny cat should not catch unreachable high target", !tinyCaught)
        assertTrue("Tiny cat should land in MISSED sulk after trying its best", tinyMissed)
        assertTrue("Tiny cat jump rise ($tinyRise) must stay within body-size cap", tinyRise <= 80f * TouchChaseEngine.MAX_POUNCE_HEIGHT_FACTOR + 20f)
        assertTrue("Big cat must jump much higher than tiny cat", highRise > tinyRise + 100f)
    }
}
