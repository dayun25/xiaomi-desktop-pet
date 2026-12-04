package com.xiaomi.desktoppet.engine

import kotlin.random.Random

data class ScreenBounds(
    val left: Int,
    val top: Int,
    val right: Int,
    val bottom: Int,
) {
    val width: Int get() = (right - left).coerceAtLeast(1)
    val height: Int get() = (bottom - top).coerceAtLeast(1)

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
    val isSpark: Boolean = false,
    val fxStyle: String = CompanionStatsEngine.DEFAULT_INTERACTION_FX,
    val colorIndex: Int = 0,
    val angleDeg: Float = 0f,
) {
    val alpha: Int
        get() {
            val progress = (age / lifetime.coerceAtLeast(0.05f)).coerceIn(0f, 1f)
            return ((1f - progress) * 235f).toInt().coerceIn(0, 255)
        }
}

sealed interface PhysicsEvent {
    data class ReverseWalk(val nextState: String) : PhysicsEvent
    data class HitBoundary(val isLeftEdge: Boolean) : PhysicsEvent
    data class ReachedTarget(val targetX: Float) : PhysicsEvent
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

    fun clearHearts() {
        _hearts.clear()
    }

    fun spawnHearts(
        petWidthPx: Int,
        petHeightPx: Int,
        density: Float,
        count: Int = 3,
        fxStyle: String = CompanionStatsEngine.DEFAULT_INTERACTION_FX,
    ) {
        val style = CompanionStatsEngine.normalizeInteractionFx(fxStyle)
        val centerX = petWidthPx * 0.5f
        val startY = petHeightPx * 0.34f
        val spreadX = petWidthPx * 0.18f
        val spreadY = 7f * density
        repeat(count.coerceAtLeast(1)) { idx ->
            _hearts.add(
                HeartParticle(
                    x = centerX + randomRange(-spreadX, spreadX),
                    y = startY + randomRange(-spreadY, spreadY),
                    vx = randomRange(-16f, 16f) * density,
                    vy = randomRange(-44f, -26f) * density,
                    sizePx = randomRange(8.5f, 13f) * density,
                    lifetime = randomRange(0.95f, 1.35f),
                    isSpark = style == "gold_stars",
                    fxStyle = style,
                    colorIndex = if (style == "rainbow_hearts") rng.nextInt(6) else idx,
                    angleDeg = randomRange(-35f, 35f),
                ),
            )
        }
    }

    fun spawnSparks(
        petWidthPx: Int,
        petHeightPx: Int,
        density: Float,
        facingLeft: Boolean = false,
        count: Int = 3,
    ) {
        val frontX = petWidthPx * if (facingLeft) 0.28f else 0.72f
        val midY = petHeightPx * 0.52f
        val spreadX = petWidthPx * 0.12f
        val spreadY = petHeightPx * 0.12f
        repeat(count.coerceAtLeast(1)) {
            _hearts.add(
                HeartParticle(
                    x = frontX + randomRange(-spreadX, spreadX),
                    y = midY + randomRange(-spreadY, spreadY),
                    vx = randomRange(-36f, 36f) * density,
                    vy = randomRange(-52f, -18f) * density,
                    sizePx = randomRange(8f, 13f) * density,
                    lifetime = randomRange(0.45f, 0.72f),
                    isSpark = true,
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
        walkTargetX: Float? = null,
        speedMultiplier: Float = 1.0f,
        stopAtBoundary: Boolean = true,
    ): List<PhysicsEvent> {
        if (dtSec <= 0f) return emptyList()
        val events = mutableListOf<PhysicsEvent>()
        val groundY = bounds.groundYFor(petHeightPx).toFloat()

        if (currentState == "walk_left" || currentState == "walk_right") {
            val baseVxDp = if (moveVxDpPerSec == 0f) {
                if (currentState == "walk_left") -45f else 45f
            } else {
                moveVxDpPerSec
            }
            val effectiveVxDp = baseVxDp * speedMultiplier.coerceIn(0.15f, 2.0f)
            val candidateX = posX + effectiveVxDp * density * dtSec
            val leftLimit = bounds.left.toFloat()
            val rightLimit = maxOf(bounds.left, bounds.right - petWidthPx).toFloat()

            var reachedTarget = false
            var nextX = candidateX
            if (walkTargetX != null) {
                val clampedTarget = walkTargetX.coerceIn(leftLimit, rightLimit)
                if (currentState == "walk_left" && candidateX <= clampedTarget) {
                    nextX = clampedTarget
                    reachedTarget = true
                } else if (currentState == "walk_right" && candidateX >= clampedTarget) {
                    nextX = clampedTarget
                    reachedTarget = true
                }
            }

            if (reachedTarget) {
                posX = nextX
                posY = groundY
                events.add(PhysicsEvent.ReachedTarget(nextX))
            } else if (currentState == "walk_left" && nextX <= leftLimit) {
                posX = leftLimit
                posY = groundY
                if (stopAtBoundary) {
                    events.add(PhysicsEvent.HitBoundary(isLeftEdge = true))
                } else {
                    events.add(PhysicsEvent.ReverseWalk("walk_right"))
                }
            } else if (currentState == "walk_right" && nextX >= rightLimit) {
                posX = rightLimit
                posY = groundY
                if (stopAtBoundary) {
                    events.add(PhysicsEvent.HitBoundary(isLeftEdge = false))
                } else {
                    events.add(PhysicsEvent.ReverseWalk("walk_left"))
                }
            } else {
                posX = nextX.coerceIn(leftLimit, rightLimit)
                posY = groundY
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
