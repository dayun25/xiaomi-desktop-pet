package com.xiaomi.desktoppet.engine

import kotlin.random.Random

data class ScreenBounds(
    val left: Int,
    val top: Int,
    val right: Int,
    val bottom: Int,
) {
    fun groundYFor(petHeightPx: Int): Int = maxOf(top, bottom - petHeightPx)

    fun clampPosition(x: Int, y: Int, petWidthPx: Int, petHeightPx: Int): Pair<Int, Int> {
        val maxX = maxOf(left, right - petWidthPx)
        val maxY = maxOf(top, groundYFor(petHeightPx))
        return x.coerceIn(left, maxX) to y.coerceIn(top, maxY)
    }
}

data class HeartParticle(
    var x: Float,
    var y: Float,
    val vx: Float,
    val vy: Float,
    val sizePx: Float,
    var age: Float = 0f,
    val lifetime: Float = 1.15f,
) {
    val alpha: Int
        get() {
            val progress = (age / lifetime.coerceAtLeast(0.05f)).coerceIn(0f, 1f)
            return ((1f - progress) * 235f).toInt().coerceIn(0, 255)
        }
}

sealed interface PhysicsEvent {
    data class ReverseWalk(val nextState: String) : PhysicsEvent
    data class Landed(val dropDistanceDp: Float) : PhysicsEvent
}

class PhysicsEngine(
    private val rng: Random = Random.Default,
) {
    var posX: Float = 0f
    var posY: Float = 0f
    var fallStartY: Float = 0f
    var fallVyPx: Float = 0f
    var bounceCount: Int = 0

    private val _hearts = ArrayList<HeartParticle>()
    val hearts: List<HeartParticle> get() = _hearts

    fun setPosition(x: Float, y: Float) {
        posX = x
        posY = y
    }

    fun startFall() {
        fallStartY = posY
        fallVyPx = 0f
        bounceCount = 0
    }

    fun spawnHearts(petWidthPx: Int, petHeightPx: Int, density: Float, count: Int = 3) {
        val centerX = petWidthPx * 0.5f
        val startY = petHeightPx * 0.34f
        val spreadX = petWidthPx * 0.16f
        val spreadY = 6f * density
        repeat(count.coerceAtLeast(1)) {
            _hearts.add(
                HeartParticle(
                    x = centerX + randomRange(-spreadX, spreadX),
                    y = startY + randomRange(-spreadY, spreadY),
                    vx = randomRange(-14f, 14f) * density,
                    vy = randomRange(-42f, -28f) * density,
                    sizePx = randomRange(8f, 12f) * density,
                    lifetime = randomRange(0.95f, 1.30f),
                ),
            )
        }
    }

    fun step(
        dtSec: Float,
        currentState: String,
        moveVxDpPerSec: Float,
        petWidthPx: Int,
        petHeightPx: Int,
        bounds: ScreenBounds,
        density: Float,
    ): List<PhysicsEvent> {
        if (dtSec <= 0f) return emptyList()
        val events = mutableListOf<PhysicsEvent>()
        val groundY = bounds.groundYFor(petHeightPx).toFloat()

        if (currentState == "walk_left" || currentState == "walk_right") {
            val effectiveVxDp = if (moveVxDpPerSec == 0f) {
                if (currentState == "walk_left") -45f else 45f
            } else {
                moveVxDpPerSec
            }
            val candidateX = posX + effectiveVxDp * density * dtSec
            val (nextState, clampedX) = BehaviorScheduler.resolveWalkBoundary(
                state = currentState,
                x = candidateX,
                width = petWidthPx,
                minX = bounds.left,
                maxX = bounds.right,
            )
            posX = clampedX
            posY = groundY
            if (nextState != currentState) {
                events.add(PhysicsEvent.ReverseWalk(nextState))
            }
        } else if (currentState == "fall") {
            val gravityPx = GRAVITY_DP_PER_SEC2 * density
            val minBouncePx = MIN_BOUNCE_SPEED_DP * density
            fallVyPx += gravityPx * dtSec
            val nextY = posY + fallVyPx * dtSec

            if (nextY >= groundY) {
                posY = groundY
                if (bounceCount == 0 && fallVyPx > minBouncePx) {
                    fallVyPx = -fallVyPx * BOUNCE_RESTITUTION
                    bounceCount = 1
                } else {
                    fallVyPx = 0f
                    val (cx, cy) = bounds.clampPosition(
                        x = posX.toInt(),
                        y = groundY.toInt(),
                        petWidthPx = petWidthPx,
                        petHeightPx = petHeightPx,
                    )
                    posX = cx.toFloat()
                    posY = cy.toFloat()
                    val dropDistanceDp = ((cy - fallStartY).coerceAtLeast(0f)) / density.coerceAtLeast(0.5f)
                    events.add(PhysicsEvent.Landed(dropDistanceDp))
                }
            } else {
                posY = nextY
            }
        }

        if (_hearts.isNotEmpty()) {
            val iter = _hearts.iterator()
            while (iter.hasNext()) {
                val p = iter.next()
                p.age += dtSec
                if (p.age >= p.lifetime) {
                    iter.remove()
                } else {
                    p.x += p.vx * dtSec
                    p.y += p.vy * dtSec
                }
            }
        }

        return events
    }

    private fun randomRange(min: Float, max: Float): Float = min + rng.nextFloat() * (max - min)

    companion object {
        const val GRAVITY_DP_PER_SEC2 = 1800.0f
        const val BOUNCE_RESTITUTION = 0.28f
        const val MIN_BOUNCE_SPEED_DP = 220.0f
    }
}
