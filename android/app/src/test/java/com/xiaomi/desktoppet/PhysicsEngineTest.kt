package com.xiaomi.desktoppet

import com.xiaomi.desktoppet.engine.PhysicsEngine
import com.xiaomi.desktoppet.engine.PhysicsEvent
import com.xiaomi.desktoppet.engine.ScreenBounds
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.random.Random

class PhysicsEngineTest {

    @Test
    fun gravityFallBouncesOnceAndLandsOnGround() {
        val engine = PhysicsEngine(Random(1))
        val bounds = ScreenBounds(left = 0, top = 100, right = 1080, bottom = 2200)
        val petSize = 300
        val density = 3f

        engine.setPosition(400f, 300f)
        engine.startFall()

        var landed: PhysicsEvent.Landed? = null
        var sawBounce = false
        for (i in 0 until 200) {
            val events = engine.step(
                dtSec = 0.02f,
                currentState = "fall",
                moveVxDpPerSec = 0f,
                petWidthPx = petSize,
                petHeightPx = petSize,
                bounds = bounds,
                density = density,
            )
            if (engine.bounceCount == 1) {
                sawBounce = true
            }
            val hit = events.filterIsInstance<PhysicsEvent.Landed>().firstOrNull()
            if (hit != null) {
                landed = hit
                break
            }
        }

        assertTrue("Expected a soft bounce from high drop", sawBounce)
        assertTrue("Expected pet to land within simulation steps", landed != null)
        assertEquals(bounds.groundYFor(petSize).toFloat(), engine.posY, 0.5f)
        assertTrue("Expected drop distance > 400dp", (landed?.dropDistanceDp ?: 0f) > 400f)
    }

    @Test
    fun walkingReversesAtRightBoundaryAndHeartsExpire() {
        val engine = PhysicsEngine(Random(2))
        val bounds = ScreenBounds(left = 0, top = 0, right = 1080, bottom = 2000)
        engine.setPosition(850f, 1700f)
        engine.spawnHearts(petWidthPx = 220, petHeightPx = 220, density = 2f, count = 3)
        assertEquals(3, engine.hearts.size)

        val events = engine.step(
            dtSec = 0.5f,
            currentState = "walk_right",
            moveVxDpPerSec = 45f,
            petWidthPx = 220,
            petHeightPx = 220,
            bounds = bounds,
            density = 2f,
        )
        assertTrue(events.any { it is PhysicsEvent.ReverseWalk && it.nextState == "walk_left" })

        // Advance time until all hearts expire
        repeat(100) {
            engine.step(
                dtSec = 0.05f,
                currentState = "stand",
                moveVxDpPerSec = 0f,
                petWidthPx = 220,
                petHeightPx = 220,
                bounds = bounds,
                density = 2f,
            )
        }
        assertTrue(engine.hearts.isEmpty())
    }
}
