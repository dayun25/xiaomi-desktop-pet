package com.xiaomi.desktoppet

import com.xiaomi.desktoppet.engine.CatChaseSlot
import com.xiaomi.desktoppet.engine.ChaseCatchEvent
import com.xiaomi.desktoppet.engine.DualChaseCoordinator
import com.xiaomi.desktoppet.engine.DualChaseMode
import com.xiaomi.desktoppet.engine.TouchChaseEngine
import com.xiaomi.desktoppet.engine.TouchChasePhase
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.abs
import kotlin.random.Random

class DualChaseCoordinatorTest {

    private fun createDualCoordinator(
        initialMode: DualChaseMode = DualChaseMode.CO_POUNCE,
    ): Triple<DualChaseCoordinator, TouchChaseEngine, TouchChaseEngine> {
        val engA = TouchChaseEngine(density = 2f, rng = Random(3))
        val engB = TouchChaseEngine(density = 2f, rng = Random(4))
        val coord = DualChaseCoordinator(density = 2f, rng = Random(9))
        coord.configureSlots(
            listOf(
                CatChaseSlot(petId = "xiaomi", isPrimary = true, engine = engA),
                CatChaseSlot(petId = "xiaohui", isPrimary = false, engine = engB),
            ),
            initialMode = initialMode,
        )
        coord.configureArena(
            arenaWidthPx = 1080f,
            arenaHeightPx = 1400f,
            sizesByPetId = mapOf("xiaomi" to (200f to 200f), "xiaohui" to (200f to 200f)),
            bottomPaddingPx = 40f,
            resetCatPosition = true,
        )
        return Triple(coord, engA, engB)
    }

    @Test
    fun coPounceAssignsFlankOffsetsStaggersLaunchesAndPreventsOverlap() {
        val (coord, engA, engB) = createDualCoordinator(DualChaseMode.CO_POUNCE)
        engA.setCatX(320f)
        engB.setCatX(560f)

        // High feather target at center
        coord.onTargetDownOrMove(540f, 640f)

        var sawOppositeFlanks = false
        val pounceTimes = HashMap<String, Float>()
        var elapsed = 0f

        for (i in 0 until 150) {
            elapsed += 0.02f
            val snap = coord.step(0.02f)
            if (engA.targetXOffsetPx < -60f && engB.targetXOffsetPx > 60f) {
                sawOppositeFlanks = true
            }
            for ((pid, st) in snap.states) {
                if (st.phase == TouchChasePhase.POUNCING && pid !in pounceTimes) {
                    pounceTimes[pid] = elapsed
                }
            }
            if (pounceTimes.size == 2) break
        }

        assertTrue("Expected left/right flank offsets", sawOppositeFlanks)
        assertEquals(-DualChaseCoordinator.FLANK_OFFSET_RATIO * 200f, engA.targetXOffsetPx, 1f)
        assertEquals(+DualChaseCoordinator.FLANK_OFFSET_RATIO * 200f, engB.targetXOffsetPx, 1f)
        assertEquals("Expected both cats to launch staggered pounces", 2, pounceTimes.size)
        val gap = abs((pounceTimes["xiaomi"] ?: 0f) - (pounceTimes["xiaohui"] ?: 0f))
        assertTrue("Expected staggered launch gap >= 0.24s, got $gap", gap in 0.24f..0.70f)
    }

    @Test
    fun groundSeparationGuardPreventsCompleteOverlap() {
        val (coord, engA, engB) = createDualCoordinator(DualChaseMode.CO_POUNCE)
        // Force both cats to the exact same X on the ground
        engA.setCatX(440f)
        engB.setCatX(440f)
        coord.onTargetDownOrMove(900f, 1250f)

        val snap = coord.step(0.02f)
        val stA = snap.states["xiaomi"]!!
        val stB = snap.states["xiaohui"]!!
        val centerDist = abs((stA.catX + stA.catWidth * 0.5f) - (stB.catX + stB.catWidth * 0.5f))
        assertTrue(
            "Expected ground separation guard to push cats apart (dist=$centerDist)",
            centerDist >= DualChaseCoordinator.MIN_SEPARATION_RATIO * 200f - 2f,
        )
    }

    @Test
    fun eitherCatCatchCountsScoreAndTriggersPartnerPauseReaction() {
        val (coord, engA, engB) = createDualCoordinator(DualChaseMode.CO_POUNCE)
        engA.setCatX(240f)
        engB.setCatX(600f)

        val events = ArrayList<ChaseCatchEvent>()
        coord.onCatchEvent = { events.add(it) }

        // Place target directly on Cat A's front paw at ground height
        val (pawX, pawY) = engA.pawTipPosition()
        coord.onTargetDownOrMove(pawX, pawY)
        val snap = coord.step(0.02f)

        assertEquals(1, snap.totalCatchCount)
        assertEquals(TouchChasePhase.HOLDING, snap.states["xiaomi"]?.phase)
        assertEquals(1, events.size)
        assertEquals("xiaomi", events[0].petId)
        // Partner cat reacts cleanly (stands/yields rather than crouching onto the catching cat)
        val partnerState = snap.states["xiaohui"]
        assertNotNull(partnerState)
        assertTrue(partnerState!!.phase != TouchChasePhase.CROUCHING)
        assertEquals("stand", partnerState.poseState)
    }

    @Test
    fun modeSwitchingBetweenCoPounceAndSpectatorNotifiesAndIsolatesPrimaryCat() {
        val (coord, engA, engB) = createDualCoordinator(DualChaseMode.CO_POUNCE)
        val modeCallbacks = ArrayList<Pair<DualChaseMode, String?>>()
        coord.onSpectatorModeChanged = { m, spectatorId -> modeCallbacks.add(m to spectatorId) }

        coord.onTargetDownOrMove(540f, 700f)
        val snapCo = coord.step(0.02f)
        assertEquals(DualChaseMode.CO_POUNCE, snapCo.mode)
        assertEquals(listOf("xiaomi", "xiaohui"), snapCo.activePetIds)
        assertNull(snapCo.spectatorPetId)

        // Switch instantaneously to SPECTATOR: only primary cat remains in active chase
        coord.setMode(DualChaseMode.SPECTATOR)
        val snapSpec = coord.step(0.02f)
        assertEquals(DualChaseMode.SPECTATOR, snapSpec.mode)
        assertEquals(listOf("xiaomi"), snapSpec.activePetIds)
        assertEquals("xiaohui", snapSpec.spectatorPetId)
        assertEquals(TouchChasePhase.IDLE, engB.currentPhase)
        assertEquals(listOf(DualChaseMode.SPECTATOR to "xiaohui"), modeCallbacks)

        // Switch back to CO_POUNCE: secondary resumes seamlessly without losing finger target
        coord.setMode(DualChaseMode.CO_POUNCE)
        val snapBack = coord.step(0.02f)
        assertEquals(DualChaseMode.CO_POUNCE, snapBack.mode)
        assertEquals(listOf("xiaomi", "xiaohui"), snapBack.activePetIds)
        assertNull(snapBack.spectatorPetId)
        assertTrue("Secondary cat should resume chasing", engB.currentPhase != TouchChasePhase.IDLE)
        assertEquals(DualChaseMode.CO_POUNCE to null, modeCallbacks.last())

        val finalPos = coord.finalCatXMap()
        assertEquals(setOf("xiaomi", "xiaohui"), finalPos.keys)
        assertEquals(engA.currentCatX, finalPos["xiaomi"]!!, 0.01f)
    }
}
