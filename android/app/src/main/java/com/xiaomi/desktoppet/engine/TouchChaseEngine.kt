package com.xiaomi.desktoppet.engine

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.hypot
import kotlin.math.sin
import kotlin.math.sqrt
import kotlin.random.Random

enum class TouchChasePhase {
    IDLE,
    WAITING,
    CHASING,
    CROUCHING,
    POUNCING,
    HOLDING,
    FALLING,
    MISSED,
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
    val missCount: Int = 0,
    val hearts: List<HeartParticle>,
    val scaleX: Float = 1f,
    val scaleY: Float = 1f,
    val rotationDeg: Float = 0f,
    val aimX: Float? = null,
    val aimY: Float? = null,
    val missedAlpha: Float = 0f,
    val airborne: Boolean = false,
    val pounceStyle: String = "",
    val frameProgress: Float? = null,
)

class TouchChaseEngine(
    private val density: Float = 2f,
    private val rng: Random = Random.Default,
) {
    private var arenaWidth: Float = 1080f
    private var arenaHeight: Float = 1400f
    private var topPaddingPx: Float = 24f * density
    private var bottomPaddingPx: Float = 24f * density
    private var catWidth: Float = 200f
    private var catHeight: Float = 200f

    private var catX: Float = 440f
    private var currentCatY: Float = 1152f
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
    private var missCount: Int = 0
    private var releaseCooldownSec: Float = 0f

    // Jump-pounce physics fields
    private var crouchElapsedSec: Float = 0f
    private var missedElapsedSec: Float = 0f
    private var pounceCooldownSec: Float = 0f
    private var aimX: Float? = null
    private var aimY: Float? = null
    private var velX: Float = 0f
    private var velY: Float = 0f
    private var caughtMidAir: Boolean = false
    private var availablePounceStyles: List<String> = listOf("pounce_leap", "pounce_reach", "play_fight")
    private var activePounceStyle: String = ""
    private var lastPounceStyle: String = ""
    private var pounceElapsedSec: Float = 0f
    private var pounceTotalFlightSec: Float = 0.55f

    // Multi-cat coordination fields (default 0f preserves 100% backward compatibility)
    var targetXOffsetPx: Float = 0f
    var pounceDelayRemainingSec: Float = 0f
    private var partnerPauseRemainingSec: Float = 0f
    private var partnerYieldDir: Float = 0f

    private val hearts = ArrayList<HeartParticle>()

    val currentPhase: TouchChasePhase
        get() = phase

    val isAirborne: Boolean
        get() = phase == TouchChasePhase.POUNCING ||
            phase == TouchChasePhase.FALLING ||
            (phase == TouchChasePhase.HOLDING && caughtMidAir)

    val isCrouching: Boolean
        get() = phase == TouchChasePhase.CROUCHING

    val isPouncing: Boolean
        get() = phase == TouchChasePhase.POUNCING

    val currentCatX: Float
        get() = catX

    val currentCatWidth: Float
        get() = catWidth

    val currentCatHeight: Float
        get() = catHeight

    val currentCatchCount: Int
        get() = catchCount

    fun injectPounceDelay(delaySec: Float) {
        val d = delaySec.coerceAtLeast(0f)
        if (d > pounceDelayRemainingSec) {
            pounceDelayRemainingSec = d
        }
    }

    fun reactToPartnerCatch(pauseSec: Float = 0.45f, catchX: Float? = null) {
        val dur = pauseSec.coerceAtLeast(0f)
        if (dur <= 0f) return
        partnerPauseRemainingSec = maxOf(partnerPauseRemainingSec, dur)
        pounceCooldownSec = maxOf(pounceCooldownSec, dur)
        if (phase == TouchChasePhase.CROUCHING) {
            phase = TouchChasePhase.CHASING
            crouchElapsedSec = 0f
            aimX = null
            aimY = null
            poseState = "stand"
        } else if (phase == TouchChasePhase.CHASING || phase == TouchChasePhase.WAITING) {
            poseState = "stand"
        }
        if (catchX != null) {
            val centerX = catX + catWidth * 0.5f
            facingRight = catchX >= centerX
            partnerYieldDir = if (centerX <= catchX) -1f else 1f
        } else {
            partnerYieldDir = 0f
        }
    }

    val hitRadiusPx: Float
        get() = HIT_RADIUS_DP * density.coerceAtLeast(1f)

    val pounceHitRadiusPx: Float
        get() = maxOf(hitRadiusPx, POUNCE_HIT_RADIUS_DP * density.coerceAtLeast(1f))

    val floorY: Float
        get() = (arenaHeight - bottomPaddingPx).coerceAtLeast(catHeight)

    val groundCatY: Float
        get() = (floorY - catHeight).coerceAtLeast(0f)

    val catY: Float
        get() = currentCatY

    val reachTopY: Float
        get() = (floorY - catHeight * 1.05f).coerceAtLeast(0f)

    private val pounceGravityPx: Float
        get() = POUNCE_GRAVITY_DP_PER_SEC2 * density.coerceAtLeast(1f)

    fun configureArena(
        arenaWidthPx: Float,
        arenaHeightPx: Float,
        catWidthPx: Float,
        catHeightPx: Float,
        bottomPaddingPx: Float = 24f * density,
        resetCatPosition: Boolean = false,
        topPaddingPx: Float = 24f * density,
    ) {
        val wasAirborne = phase == TouchChasePhase.POUNCING ||
            phase == TouchChasePhase.FALLING ||
            (phase == TouchChasePhase.HOLDING && caughtMidAir)
        val oldWidth = catWidth
        arenaWidth = arenaWidthPx.coerceAtLeast(100f)
        arenaHeight = arenaHeightPx.coerceAtLeast(100f)
        this.topPaddingPx = topPaddingPx.coerceAtLeast(0f)
        this.bottomPaddingPx = bottomPaddingPx.coerceAtLeast(0f)
        catWidth = catWidthPx.coerceIn(24f, arenaWidth)
        catHeight = catHeightPx.coerceIn(24f, arenaHeight)
        val maxX = (arenaWidth - catWidth).coerceAtLeast(0f)
        catX = if (resetCatPosition) {
            maxX * 0.5f
        } else {
            (catX + (oldWidth - catWidth) * 0.5f).coerceIn(0f, maxX)
        }
        currentCatY = if (resetCatPosition || !wasAirborne) {
            groundCatY
        } else {
            currentCatY.coerceIn(this.topPaddingPx, groundCatY)
        }
    }

    fun setCatX(x: Float) {
        val maxX = (arenaWidth - catWidth).coerceAtLeast(0f)
        catX = x.coerceIn(0f, maxX)
    }

    fun configurePounceStyles(styles: List<String>) {
        availablePounceStyles = if (styles.isNotEmpty()) styles.distinct() else listOf("fall")
    }

    private fun isDirectionalPounceStyle(style: String = activePounceStyle): Boolean =
        style == "pounce_leap" || style == "pounce_reach"

    private fun choosePounceStyle(dxAbs: Float, dyUp: Float): String {
        val styles = availablePounceStyles
        val chosen = if (styles.size <= 1) {
            styles.firstOrNull() ?: "fall"
        } else {
            val steep = dxAbs < maxOf(1f, dyUp) * 0.45f
            val weights = styles.map { s ->
                val base = when (s) {
                    "pounce_leap" -> if (steep) 0.34f else 0.58f
                    "pounce_reach" -> if (steep) 0.56f else 0.34f
                    "play_fight" -> if (steep) 0.10f else 0.08f
                    else -> 0.25f
                }
                val adjusted = if (s == lastPounceStyle) base * 0.4f else base
                adjusted.coerceAtLeast(0.01f)
            }
            val total = weights.sum()
            val roll = rng.nextFloat() * total
            var acc = 0f
            var pick = styles.last()
            for (i in styles.indices) {
                acc += weights[i]
                if (roll <= acc) {
                    pick = styles[i]
                    break
                }
            }
            pick
        }
        activePounceStyle = chosen
        lastPounceStyle = chosen
        return chosen
    }

    private fun pouncePoseState(): String = when {
        isDirectionalPounceStyle() -> "${activePounceStyle}_${if (facingRight) "right" else "left"}"
        activePounceStyle.isNotEmpty() -> activePounceStyle
        else -> "play_fight"
    }

    fun pawTipPosition(): Pair<Float, Float> {
        val px = if (facingRight) catX + catWidth * 0.74f else catX + catWidth * 0.26f
        val yRatio = if (phase == TouchChasePhase.POUNCING || phase == TouchChasePhase.CROUCHING) 0.46f else 0.76f
        val py = currentCatY + catHeight * yRatio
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
        if (phase == TouchChasePhase.POUNCING || phase == TouchChasePhase.FALLING || phase == TouchChasePhase.MISSED) {
            return
        }
        if (phase == TouchChasePhase.CROUCHING) {
            // Update aim only during first half of crouch so rapid late dodges work cleanly.
            if (crouchElapsedSec < CROUCH_DURATION_SEC * 0.55f) {
                aimX = clampedX
                aimY = clampedY
                facingRight = clampedX >= catX + catWidth * 0.5f
            }
            return
        }
        if (phase == TouchChasePhase.RELEASED) {
            if (releaseCooldownSec > 0f) return
        }

        evaluateChaseOrCatch()
    }

    fun onFingerUp() {
        fingerDown = false
        targetX = null
        targetY = null
        // If airborne during pounce/fall, let cat fall gracefully to the floor instead of teleporting.
        if (phase == TouchChasePhase.POUNCING) {
            phase = TouchChasePhase.FALLING
            poseState = "fall"
            velX *= 0.35f
            if (velY < 0f) velY *= 0.25f
            aimX = null
            aimY = null
            return
        }
        if (phase == TouchChasePhase.FALLING) {
            return
        }
        if (phase == TouchChasePhase.HOLDING && caughtMidAir) {
            holdX = null
            holdY = null
            holdRemainingSec = 0f
            caughtMidAir = false
            phase = TouchChasePhase.FALLING
            poseState = "fall"
            velX = 0f
            velY = 0f
            return
        }
        if (phase == TouchChasePhase.MISSED) {
            return
        }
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
        aimX = null
        aimY = null
        holdRemainingSec = 0f
        releaseCooldownSec = 0f
        crouchElapsedSec = 0f
        missedElapsedSec = 0f
        pounceCooldownSec = 0f
        velX = 0f
        velY = 0f
        caughtMidAir = false
        activePounceStyle = ""
        pounceElapsedSec = 0f
        pounceTotalFlightSec = 0.55f
        pounceDelayRemainingSec = 0f
        partnerPauseRemainingSec = 0f
        partnerYieldDir = 0f
        currentCatY = groundCatY
        phase = TouchChasePhase.IDLE
        poseState = "stand"
    }

    fun step(dtSec: Float): TouchChaseState {
        if (dtSec <= 0f) return snapshot()
        val safeDt = dtSec.coerceAtMost(0.08f)

        if (releaseCooldownSec > 0f) {
            releaseCooldownSec = (releaseCooldownSec - safeDt).coerceAtLeast(0f)
        }
        if (pounceCooldownSec > 0f) {
            pounceCooldownSec = (pounceCooldownSec - safeDt).coerceAtLeast(0f)
        }
        if (pounceDelayRemainingSec > 0f) {
            pounceDelayRemainingSec = (pounceDelayRemainingSec - safeDt).coerceAtLeast(0f)
        }
        if (partnerPauseRemainingSec > 0f) {
            partnerPauseRemainingSec = (partnerPauseRemainingSec - safeDt).coerceAtLeast(0f)
        }

        // Update floating heart particles.
        if (hearts.isNotEmpty()) {
            val iter = hearts.iterator()
            while (iter.hasNext()) {
                val p = iter.next()
                p.age += safeDt
                if (p.age >= p.lifetime) {
                    iter.remove()
                } else {
                    p.x += p.vx * safeDt
                    p.y += p.vy * safeDt
                }
            }
        }

        val maxX = (arenaWidth - catWidth).coerceAtLeast(0f)

        when (phase) {
            TouchChasePhase.HOLDING -> {
                holdRemainingSec -= safeDt
                if (holdRemainingSec <= 0f) {
                    val hx = holdX ?: pawTipPosition().first
                    val hy = holdY ?: pawTipPosition().second
                    spawnReleaseHearts(hx, hy)
                    holdRemainingSec = 0f
                    holdX = null
                    holdY = null
                    if (caughtMidAir && currentCatY < groundCatY - 4f) {
                        caughtMidAir = false
                        phase = TouchChasePhase.FALLING
                        poseState = "fall"
                        velX = 0f
                        velY = 0f
                    } else {
                        caughtMidAir = false
                        currentCatY = groundCatY
                        phase = TouchChasePhase.RELEASED
                        poseState = "stand"
                        releaseCooldownSec = 0.25f
                    }
                }
            }

            TouchChasePhase.FALLING -> {
                val g = pounceGravityPx
                catX = (catX + velX * safeDt).coerceIn(0f, maxX)
                currentCatY += velY * safeDt + 0.5f * g * safeDt * safeDt
                velY += g * safeDt
                poseState = "fall"
                if (currentCatY >= groundCatY) {
                    currentCatY = groundCatY
                    velX = 0f
                    velY = 0f
                    if (fingerDown && targetX != null && targetY != null) {
                        phase = TouchChasePhase.RELEASED
                        poseState = "stand"
                        releaseCooldownSec = 0.25f
                    } else {
                        phase = TouchChasePhase.IDLE
                        poseState = "stand"
                    }
                }
            }

            TouchChasePhase.CROUCHING -> {
                if (!fingerDown) {
                    cancelActiveInteraction()
                } else {
                    if (pounceDelayRemainingSec <= 0f) {
                        crouchElapsedSec += safeDt
                    }
                    poseState = if (isDirectionalPounceStyle()) pouncePoseState() else "stand"
                    if (crouchElapsedSec >= CROUCH_DURATION_SEC && pounceDelayRemainingSec <= 0f) {
                        launchPounce()
                    }
                }
            }

            TouchChasePhase.POUNCING -> {
                pounceElapsedSec += safeDt
                val g = pounceGravityPx
                catX = (catX + velX * safeDt).coerceIn(0f, maxX)
                currentCatY += velY * safeDt + 0.5f * g * safeDt * safeDt
                velY += g * safeDt

                if (currentCatY < topPaddingPx) {
                    currentCatY = topPaddingPx
                    if (velY < 0f) velY = 0f
                }

                poseState = if (isDirectionalPounceStyle()) {
                    pouncePoseState()
                } else if (velY > 90f * density) {
                    "fall"
                } else {
                    pouncePoseState()
                }

                // Live 2D hit test against current fingertip position -> dodgeable!
                val tx = targetX
                val ty = targetY
                if (fingerDown && tx != null && ty != null) {
                    val (pawX, pawY) = pawTipPosition()
                    val dist2d = hypot((pawX - tx).toDouble(), (pawY - ty).toDouble()).toFloat()
                    if (dist2d <= pounceHitRadiusPx) {
                        currentCatY = currentCatY.coerceAtMost(groundCatY)
                        phase = TouchChasePhase.HOLDING
                        poseState = "stand"
                        holdX = tx
                        holdY = ty
                        aimX = null
                        aimY = null
                        velX = 0f
                        velY = 0f
                        caughtMidAir = currentCatY < groundCatY - 4f
                        holdRemainingSec = HOLD_DURATION_SEC
                        catchCount += 1
                        return snapshot()
                    }
                }

                // Touched ground without hitting live fingertip -> dodged / missed!
                if (currentCatY >= groundCatY) {
                    currentCatY = groundCatY
                    velX = 0f
                    velY = 0f
                    aimX = null
                    aimY = null
                    missCount += 1
                    missedElapsedSec = 0f
                    phase = TouchChasePhase.MISSED
                    poseState = "sulk"
                }
            }

            TouchChasePhase.MISSED -> {
                missedElapsedSec += safeDt
                poseState = "sulk"
                if (missedElapsedSec >= MISSED_DURATION_SEC) {
                    missedElapsedSec = 0f
                    pounceCooldownSec = POUNCE_COOLDOWN_SEC
                    if (fingerDown && targetX != null && targetY != null) {
                        phase = TouchChasePhase.CHASING
                        evaluateChaseOrCatch()
                    } else {
                        phase = TouchChasePhase.IDLE
                        poseState = "stand"
                    }
                }
            }

            TouchChasePhase.CHASING, TouchChasePhase.WAITING -> {
                val tx = targetX
                val ty = targetY
                if (!fingerDown || tx == null || ty == null) {
                    cancelActiveInteraction()
                } else if (partnerPauseRemainingSec > 0f) {
                    currentCatY = groundCatY
                    val centerX = catX + catWidth * 0.5f
                    facingRight = tx >= centerX
                    if (partnerYieldDir != 0f && abs(centerX - tx) < catWidth * 0.85f) {
                        val yieldStep = CHASE_SPEED_DP_PER_SEC * 0.55f * density.coerceAtLeast(1f) * safeDt
                        val nextX = (catX + partnerYieldDir * yieldStep).coerceIn(0f, maxX)
                        poseState = if (abs(nextX - catX) > 0.5f) {
                            if (nextX > catX) "walk_right" else "walk_left"
                        } else {
                            "stand"
                        }
                        catX = nextX
                    } else {
                        poseState = "stand"
                    }
                } else {
                    currentCatY = groundCatY
                    val hasFlankOffset = abs(targetXOffsetPx) > 1e-3f
                    val approachX = (tx + targetXOffsetPx).coerceIn(0f, arenaWidth)
                    val desiredCatX = if (hasFlankOffset) {
                        (approachX - catWidth * 0.5f).coerceIn(0f, maxX)
                    } else if (tx >= catX + catWidth * 0.5f) {
                        tx - catWidth * 0.74f
                    } else {
                        tx - catWidth * 0.26f
                    }.coerceIn(0f, maxX)

                    val dx = desiredCatX - catX
                    val walkSpeedPx = CHASE_SPEED_DP_PER_SEC * density.coerceAtLeast(1f)
                    val maxStep = walkSpeedPx * safeDt

                    if (abs(dx) > 4f) {
                        facingRight = dx > 0f
                        catX = if (abs(dx) <= maxStep) {
                            desiredCatX
                        } else {
                            catX + (if (dx > 0f) maxStep else -maxStep)
                        }.coerceIn(0f, maxX)
                        poseState = if (facingRight) "walk_right" else "walk_left"
                    } else {
                        facingRight = tx >= catX + catWidth * 0.5f
                        poseState = "stand"
                    }

                    evaluateChaseOrCatch()
                }
            }

            TouchChasePhase.RELEASED -> {
                currentCatY = groundCatY
                if (fingerDown && targetX != null && targetY != null && releaseCooldownSec <= 0f) {
                    evaluateChaseOrCatch()
                } else if (!fingerDown) {
                    phase = TouchChasePhase.IDLE
                    poseState = "stand"
                }
            }

            TouchChasePhase.IDLE -> {
                currentCatY = groundCatY
                poseState = "stand"
            }
        }

        return snapshot()
    }

    private fun launchPounce() {
        val tx = aimX ?: targetX ?: (catX + catWidth * 0.5f)
        val ty = aimY ?: targetY ?: (groundCatY - catHeight * 0.5f)
        facingRight = tx >= catX + catWidth * 0.5f

        val (pawX, pawY) = pawTipPosition()
        val g = pounceGravityPx
        val apexClearance = maxOf(4f * density, catHeight * 0.03f)
        val minHUp = maxOf(12f * density, catHeight * 0.14f)
        val maxJumpH = maxOf(minHUp, catHeight * MAX_POUNCE_HEIGHT_FACTOR)
        val desiredPeakPawY = maxOf(topPaddingPx + catHeight * 0.20f, minOf(pawY, ty) - apexClearance)
        val hUp = (pawY - desiredPeakPawY).coerceIn(minHUp, maxJumpH)
        val actualPeakPawY = pawY - hUp

        velY = -sqrt(2f * g * hUp)
        val tToAim = if (ty < actualPeakPawY) {
            // Target is higher than this cat's body-size jump limit: peak right beneath it!
            -velY / g
        } else {
            val hDown = (ty - actualPeakPawY).coerceAtLeast(8f * density)
            (-velY / g) + sqrt(2f * hDown / g)
        }
        val maxVx = maxOf(220f * density.coerceAtLeast(1f), catHeight * 4.5f).coerceAtMost(720f * density.coerceAtLeast(1f))
        velX = ((tx - pawX) / tToAim.coerceAtLeast(0.16f)).coerceIn(-maxVx, maxVx)

        crouchElapsedSec = 0f
        pounceElapsedSec = 0f
        pounceTotalFlightSec = maxOf(0.28f, (-2f * velY) / g)
        phase = TouchChasePhase.POUNCING
        poseState = pouncePoseState()
    }

    private fun evaluateChaseOrCatch() {
        val tx = targetX ?: return
        val ty = targetY ?: return

        facingRight = tx >= catX + catWidth * 0.5f
        val (pawX, pawY) = pawTipPosition()
        val dist2d = hypot((pawX - tx).toDouble(), (pawY - ty).toDouble()).toFloat()

        // True 2D Euclidean paw-tip-to-target hit test on the ground.
        if (partnerPauseRemainingSec <= 0f && dist2d <= hitRadiusPx) {
            phase = TouchChasePhase.HOLDING
            poseState = "stand"
            holdX = tx
            holdY = ty
            caughtMidAir = false
            holdRemainingSec = HOLD_DURATION_SEC
            catchCount += 1
            return
        }

        if (ty < reachTopY) {
            val catCenterX = catX + catWidth * 0.5f
            val launchHoriz = maxOf(catWidth * POUNCE_LAUNCH_HORIZ_FACTOR, minOf(140f * density, catHeight * 1.20f))
            val hasFlankOffset = abs(targetXOffsetPx) > 1e-3f
            val approachX = (tx + targetXOffsetPx).coerceIn(catWidth * 0.5f, (arenaWidth - catWidth * 0.5f).coerceAtLeast(catWidth * 0.5f))
            val inFlankReadyZone = if (hasFlankOffset) {
                abs(tx - catCenterX) <= launchHoriz &&
                    abs(approachX - catCenterX) <= maxOf(catWidth * 0.45f, launchHoriz * 0.65f)
            } else {
                abs(tx - catCenterX) <= launchHoriz
            }
            if (inFlankReadyZone && pounceCooldownSec <= 0f && pounceDelayRemainingSec <= 0f && partnerPauseRemainingSec <= 0f) {
                choosePounceStyle(abs(tx - catCenterX), (groundCatY + catHeight * 0.5f - ty).coerceAtLeast(1f))
                phase = TouchChasePhase.CROUCHING
                poseState = if (isDirectionalPounceStyle()) pouncePoseState() else "stand"
                crouchElapsedSec = 0f
                aimX = tx
                aimY = ty
                return
            }
            phase = TouchChasePhase.CHASING
            val desiredCenter = if (hasFlankOffset) approachX else tx
            poseState = when {
                partnerPauseRemainingSec > 0f || pounceDelayRemainingSec > 0f && abs(desiredCenter - catCenterX) <= 6f -> "stand"
                desiredCenter > catCenterX + 4f -> "walk_right"
                desiredCenter < catCenterX - 4f -> "walk_left"
                else -> "stand"
            }
        } else {
            phase = TouchChasePhase.CHASING
            poseState = if (partnerPauseRemainingSec > 0f) {
                "stand"
            } else if (facingRight) {
                "walk_right"
            } else {
                "walk_left"
            }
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

    private fun computeFrameProgress(): Float? = when (phase) {
        TouchChasePhase.CROUCHING -> if (isDirectionalPounceStyle()) {
            ((crouchElapsedSec / CROUCH_DURATION_SEC).coerceIn(0f, 1f)) * 0.28f
        } else {
            null
        }

        TouchChasePhase.POUNCING -> {
            val p = (pounceElapsedSec / pounceTotalFlightSec.coerceAtLeast(0.18f)).coerceIn(0f, 1f)
            if (isDirectionalPounceStyle()) {
                0.28f + p * 0.72f
            } else {
                p
            }
        }

        else -> null
    }

    private fun computeVisualTransform(): Triple<Float, Float, Float> {
        val dedicated = isDirectionalPounceStyle()
        return when (phase) {
            TouchChasePhase.CROUCHING -> {
                val p = (crouchElapsedSec / CROUCH_DURATION_SEC).coerceIn(0f, 1f)
                val eased = p * p
                if (dedicated) {
                    Triple(1f + 0.06f * eased, 1f - 0.09f * eased, 0f)
                } else {
                    Triple(1f + 0.12f * eased, 1f - 0.18f * eased, 0f)
                }
            }

            TouchChasePhase.POUNCING -> {
                val rawDeg = (atan2(velY.toDouble(), maxOf(120f * density, abs(velX)).toDouble()) * 180.0 / PI).toFloat()
                if (dedicated) {
                    val clamped = (rawDeg * 0.22f).coerceIn(-10f, 10f)
                    val rot = if (facingRight) clamped else -clamped
                    Triple(0.98f, 1.03f, rot)
                } else {
                    val clamped = (rawDeg * 0.42f).coerceIn(-22f, 20f)
                    val rot = if (facingRight) clamped else -clamped
                    Triple(0.95f, 1.07f, rot)
                }
            }

            TouchChasePhase.FALLING -> Triple(0.97f, 1.04f, 0f)

            TouchChasePhase.MISSED -> {
                val fade = (1f - missedElapsedSec / MISSED_DURATION_SEC).coerceIn(0f, 1f)
                val wiggle = sin(missedElapsedSec * 26.0).toFloat() * 3.5f * fade
                Triple(1.03f, 0.96f, wiggle)
            }

            else -> Triple(1f, 1f, 0f)
        }
    }

    fun snapshot(): TouchChaseState {
        val (pawX, pawY) = pawTipPosition()
        val (sx, sy, rot) = computeVisualTransform()
        val missedAlpha = if (phase == TouchChasePhase.MISSED) {
            (1f - missedElapsedSec / MISSED_DURATION_SEC).coerceIn(0f, 1f)
        } else {
            0f
        }
        return TouchChaseState(
            phase = phase,
            catX = catX,
            catY = currentCatY,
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
            missCount = missCount,
            hearts = hearts.toList(),
            scaleX = sx,
            scaleY = sy,
            rotationDeg = rot,
            aimX = aimX,
            aimY = aimY,
            missedAlpha = missedAlpha,
            airborne = currentCatY < groundCatY - 4f,
            pounceStyle = activePounceStyle,
            frameProgress = computeFrameProgress(),
        )
    }

    companion object {
        const val HIT_RADIUS_DP = 10f
        const val POUNCE_HIT_RADIUS_DP = 24f
        const val HOLD_DURATION_SEC = 0.35f
        const val CHASE_SPEED_DP_PER_SEC = 145f
        const val CROUCH_DURATION_SEC = 0.24f
        const val MISSED_DURATION_SEC = 0.85f
        const val POUNCE_COOLDOWN_SEC = 0.35f
        const val POUNCE_GRAVITY_DP_PER_SEC2 = 1350f
        const val POUNCE_LAUNCH_HORIZ_FACTOR = 1.25f
        const val MAX_POUNCE_HEIGHT_FACTOR = 1.35f
    }
}
