package com.xiaomi.desktoppet

import com.xiaomi.desktoppet.engine.FeatherWandPhysics
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.abs
import kotlin.math.hypot
import kotlin.random.Random

class FeatherWandPhysicsTest {

    @Test
    fun springDamperLagsBehindRapidMotionAndSettlesAtTarget() {
        val physics = FeatherWandPhysics(density = 2f, rng = Random(11))
        physics.start(200f, 300f)
        assertTrue(physics.isActive)
        assertEquals(200f, physics.tipX, 0.01f)
        assertEquals(300f, physics.tipY, 0.01f)

        val snap1 = physics.step(480f, 220f, 0.016f)
        assertTrue("Tip should lag behind target on rapid move", snap1.tipX > 200f && snap1.tipX < 480f)
        assertTrue("Positive velocity expected toward right", snap1.vx > 0f)
        assertTrue("Rod geometry must be finite and non-degenerate", snap1.rodBaseX != snap1.rodTipX)

        // Hold stationary -> settles smoothly at target
        var settled = snap1
        repeat(160) {
            settled = physics.step(480f, 220f, 0.016f)
        }
        assertEquals(480f, settled.tipX, 1.5f)
        assertEquals(220f, settled.tipY, 1.5f)
        assertTrue(abs(settled.vx) < 3f)
        assertTrue(abs(settled.vy) < 3f)
    }

    @Test
    fun stretchClampAndLargeDtRemainNumericallyStable() {
        val physics = FeatherWandPhysics(density = 3f, rng = Random(2))
        physics.start(0f, 0f)
        val snap = physics.step(3000f, 2000f, 0.30f)
        assertTrue(snap.tipX.isFinite() && snap.tipY.isFinite())
        assertTrue(snap.angleDeg.isFinite() && abs(snap.angleDeg) <= 75f)
        val dist = hypot((snap.tipX - 3000f).toDouble(), (snap.tipY - 2000f).toDouble()).toFloat()
        assertTrue("Stretch must stay capped (got $dist)", dist <= FeatherWandPhysics.MAX_STRETCH_DP * 3f + 5f)
    }

    @Test
    fun burstCatchSpawns5To6FluffParticlesThatFadeOutAround06s() {
        val physics = FeatherWandPhysics(density = 2f, rng = Random(42))
        physics.start(500f, 600f)
        val spawned = physics.burstCatch(500f, 600f)
        assertTrue("Expected 5~6 fluff particles, got ${spawned.size}", spawned.size in 5..6)
        assertEquals(spawned.size, physics.particles.size)
        for (p in spawned) {
            assertEquals(1f, p.alpha, 0.01f)
            assertTrue(p.maxLife in 0.50f..0.70f)
            assertTrue(p.colorIndex in 0..2)
            assertTrue(p.size > 0f)
        }

        // Deactivate wand (finger up), particles still animate & fade out cleanly!
        physics.deactivate()
        assertFalse(physics.isActive)

        repeat(15) { physics.stepCurrent(0.02f) }
        assertTrue("Particles should still exist mid-fade", physics.particles.isNotEmpty())
        assertTrue(physics.particles.all { it.alpha in 0.01f..0.99f })

        repeat(30) { physics.stepCurrent(0.02f) }
        assertTrue("All fluff particles should expire after ~0.9s", physics.particles.isEmpty())
    }
}
