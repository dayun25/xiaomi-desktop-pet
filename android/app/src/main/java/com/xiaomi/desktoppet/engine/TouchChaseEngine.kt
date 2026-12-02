package com.xiaomi.desktoppet.engine

import kotlin.math.abs
import kotlin.math.hypot
import kotlin.random.Random

enum class TouchChasePhase {
    IDLE,
    WAITING,
    CHASING,
    HOLDING,
    RELEASED,
}

data class TouchChaseState(
    val phase: TouchChasePhase,
    val catX: Float,
    val catY: Float,
    val catWidth: Float,
    val catHeight: Float,
    val facingRight: Boolean,
    val poseState: String,
    val pawTipX: Float,
    val pawTipY: Float,
    val targetX: Float?,
    val targetY: Float?,
    val holdX: Float?,
    val holdY: Float?,
    val holdRemainingSec: Float,
    val catchCount: Int,
    val hearts: List<HeartParticle>,
)

class TouchChaseEngine(
    private val density: Float = 2f,
    private val rng: Random = Random.Default,
) {
    private var arenaWidth: Float = 1080f
    private var arenaHeight: Float = 1400f
    private var bottomPaddingPx: Float = 24f * density
    private var catWidth: Float = 200f
    private var catHeight: Float = 200f

    private var catX: Float = 440f
    private var facingRight: Boolean = true
    private var phase: TouchChasePhase = TouchChasePhase.IDLE
    private var poseState: String = "stand"

    private var fingerDown: Boolean = false
    private var targetX: Float? = null
    private var targetY: Float? = null
    private var holdX: Float? = null
    private var holdY: Float? = null
    private var holdRemainingSec: Float = 0f
    private var catchCount: Int = 0
    private var releaseCooldownSec: Float = 0f

    private val hearts = ArrayList<HeartParticle>()

    val hitRadiusPx: Float
        get() = HIT_RADIUS_DP * density.coerceAtLeast(1f)

    val floorY: Float
        get() = (arenaHeight - bottomPaddingPx).coerceAtLeast(catHeight)

    val catY: Float
        get() = (floorY - catHeight).coerceAtLeast(0f)

    val reachTopY: Float
        get() = (floorY - catHeight * 1.05f).coerceAtLeast(0f)

    fun configureArena(
        arenaWidthPx: Float,
        arenaHeightPx: Float,
        catWidthPx: Float,
        catHeightPx: Float,
        bottomPaddingPx: Float = 24f * density,
        resetCatPosition: Boolean = false,
    ) {
        arenaWidth = arenaWidthPx.coerceAtLeast(100f)
        arenaHeight = arenaHeightPx.coerceAtLeast(100f)
        this.bottomPaddingPx = bottomPaddingPx.coerceAtLeast(0f)
        catWidth = catWidthPx.coerceIn(24f, arenaWidth)
        catHeight = catHeightPx.coerceIn(24f, arenaHeight)
        val maxX = (arenaWidth - catWidth).coerceAtLeast(0f)
        catX = if (resetCatPosition) {
            maxX * 0.5f
        } else {
            catX.coerceIn(0f, maxX)
        }
    }

    fun setCatX(x: Float) {
        val maxX = (arenaWidth - catWidth).coerceAtLeast(0f)
        catX = x.coerceIn(0f, maxX)
    }

    fun pawTipPosition(): Pair<Float, Float> {
        val px = if (facingRight) catX + catWidth * 0.74f else catX + catWidth * 0.26f
        val py = floorY - catHeight * 0.24f
        return px to py
    }

    fun onFingerDownOrMove(x: Float, y: Float) {
        fingerDown = true
        val clampedX = x.coerceIn(0f, arenaWidth)
        val clampedY = y.coerceIn(0f, arenaHeight)

        // While holding (0.35s catch freeze), marker remains fixed at hold point!
        if (phase == TouchChasePhase.HOLDING) {
            return
        }

        targetX = clampedX
        targetY = clampedY
        if (phase == TouchChasePhase.RELEASED) {
            // Brief cooldown prevents immediate double-catch on the same frame.
            if (releaseCooldownSec > 0f) return
        }

        evaluateChaseOrCatch()
    }

    fun onFingerUp() {
        fingerDown = false
        cancelActiveInteraction()
    }

    fun onCancelOrBackground() {
        fingerDown = false
        cancelActiveInteraction()
        hearts.clear()
    }

    private fun cancelActiveInteraction() {
        targetX = null
        targetY = null
        holdX = null
        holdY = null
        holdRemainingSec = 0f
        releaseCooldownSec = 0f
        phase = TouchChasePhase.IDLE
        poseState = "stand"
    }

    fun step(dtSec: Float): TouchChaseState {
        if (dtSec <= 0f) return snapshot()

        if (releaseCooldownSec > 0f) {
            releaseCooldownSec = (releaseCooldownSec - dtSec).coerceAtLeast(0f)
        }

        // Update floating heart particles.
        if (hearts.isNotEmpty()) {
            val iter = hearts.iterator()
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

        when (phase) {
            TouchChasePhase.HOLDING -> {
                holdRemainingSec -= dtSec
                if (holdRemainingSec <= 0f) {
                    val hx = holdX ?: pawTipPosition().first
                    val hy = holdY ?: pawTipPosition().second
                    spawnReleaseHearts(hx, hy)
                    holdRemainingSec = 0f
                    holdX = null
                    holdY = null
                    phase = TouchChasePhase.RELEASED
                    poseState = "stand"
                    releaseCooldownSec = 0.25f
                }
            }

            TouchChasePhase.CHASING, TouchChasePhase.WAITING -> {
                val tx = targetX
                val ty = targetY
                if (!fingerDown || tx == null || ty == null) {
                    cancelActiveInteraction()
                } else {
                    // Desired cat X so paw tip aligns directly with target X.
                    val desiredCatX = if (tx >= catX + catWidth * 0.5f) {
                        tx - catWidth * 0.74f
                    } else {
                        tx - catWidth * 0.26f
                    }.coerceIn(0f, (arenaWidth - catWidth).coerceAtLeast(0f))

                    val dx = desiredCatX - catX
                    val walkSpeedPx = CHASE_SPEED_DP_PER_SEC * density.coerceAtLeast(1f)
                    val maxStep = walkSpeedPx * dtSec

                    if (abs(dx) > 4f) {
                        facingRight = dx > 0f
                        catX = if (abs(dx) <= maxStep) {
                            desiredCatX
                        } else {
                            catX + (if (dx > 0f) maxStep else -maxStep)
                        }
                        catX = catX.coerceIn(0f, (arenaWidth - catWidth).coerceAtLeast(0f))
                        poseState = if (facingRight) "walk_right" else "walk_left"
                    } else {
                        facingRight = tx >= catX + catWidth * 0.5f
                        poseState = "stand"
                    }

                    evaluateChaseOrCatch()
                }
            }

            TouchChasePhase.RELEASED -> {
                if (fingerDown && targetX != null && targetY != null && releaseCooldownSec <= 0f) {
                    evaluateChaseOrCatch()
                } else if (!fingerDown) {
                    phase = TouchChasePhase.IDLE
                    poseState = "stand"
                }
            }

            TouchChasePhase.IDLE -> {
                poseState = "stand"
            }
        }

        return snapshot()
    }

    private fun evaluateChaseOrCatch() {
        val tx = targetX ?: return
        val ty = targetY ?: return

        facingRight = tx >= catX + catWidth * 0.5f
        val (pawX, pawY) = pawTipPosition()
        val dist2d = hypot((pawX - tx).toDouble(), (pawY - ty).toDouble()).toFloat()

        // True 2D Euclidean paw-tip-to-target hit test!
        if (dist2d <= hitRadiusPx) {
            phase = TouchChasePhase.HOLDING
            poseState = "stand"
            holdX = tx
            holdY = ty
            holdRemainingSec = HOLD_DURATION_SEC
            catchCount += 1
            return
        }

        if (ty < reachTopY) {
            // Fingertip is high up: cat waits below along the floor without mid-air catch.
            phase = TouchChasePhase.WAITING
            val catCenterX = catX + catWidth * 0.5f
            poseState = if (abs(tx - catCenterX) > 16f) {
                if (tx > catCenterX) "walk_right" else "walk_left"
            } else {
                "stand"
            }
        } else {
            phase = TouchChasePhase.CHASING
            poseState = if (facingRight) "walk_right" else "walk_left"
        }
    }

    private fun spawnReleaseHearts(cx: Float, cy: Float) {
        val d = density.coerceAtLeast(1f)
        repeat(4) {
            hearts.add(
                HeartParticle(
                    x = cx + (rng.nextFloat() * 24f - 12f) * d,
                    y = cy - (8f + rng.nextFloat() * 10f) * d,
                    vx = (rng.nextFloat() * 32f - 16f) * d,
                    vy = -(36f + rng.nextFloat() * 24f) * d,
                    sizePx = (9f + rng.nextFloat() * 4f) * d,
                    lifetime = 0.9f + rng.nextFloat() * 0.35f,
                ),
            )
        }
    }

    fun snapshot(): TouchChaseState {
        val (pawX, pawY) = pawTipPosition()
        return TouchChaseState(
            phase = phase,
            catX = catX,
            catY = catY,
            catWidth = catWidth,
            catHeight = catHeight,
            facingRight = facingRight,
            poseState = poseState,
            pawTipX = pawX,
            pawTipY = pawY,
            targetX = targetX,
            targetY = targetY,
            holdX = holdX,
            holdY = holdY,
            holdRemainingSec = holdRemainingSec,
            catchCount = catchCount,
            hearts = hearts.toList(),
        )
    }

    companion object {
        const val HIT_RADIUS_DP = 10f // within 8–12dp spec
        const val HOLD_DURATION_SEC = 0.35f
        const val CHASE_SPEED_DP_PER_SEC = 135f
    }
}
