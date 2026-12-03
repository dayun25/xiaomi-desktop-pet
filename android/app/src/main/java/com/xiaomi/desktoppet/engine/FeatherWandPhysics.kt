package com.xiaomi.desktoppet.engine

import kotlin.math.PI
import kotlin.math.atan2
import kotlin.math.ceil
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.hypot
import kotlin.math.sin
import kotlin.random.Random

/**
 * Lightweight fluff particle emitted when a cat catches the feather wand tip.
 */
data class FeatherParticle(
    var x: Float,
    var y: Float,
    var vx: Float,
    var vy: Float,
    var alpha: Float,
    var life: Float,
    val maxLife: Float,
    val colorIndex: Int,
    val size: Float,
    var rotationDeg: Float = 0f,
)

/**
 * Immutable frame snapshot of the feather wand geometry and active fluff particles.
 */
data class FeatherWandSnapshot(
    val active: Boolean,
    val targetX: Float,
    val targetY: Float,
    val rodBaseX: Float,
    val rodBaseY: Float,
    val rodTipX: Float,
    val rodTipY: Float,
    val stringCtrlX: Float,
    val stringCtrlY: Float,
    val tipX: Float,
    val tipY: Float,
    val vx: Float,
    val vy: Float,
    val angleDeg: Float,
    val angularVel: Float,
    val particles: List<FeatherParticle>,
)

/**
 * Pure Kotlin spring-damper physics engine for the feather cat wand (zero Android Framework dependency).
 *
 * The feather tip settles at `(targetX, targetY)` at rest so cat hit tests align
 * accurately with the user's touch point, while rapid motion whips the feather head
 * on a curved elastic string with underdamped sway and catch fluff particles.
 */
class FeatherWandPhysics(
    private val density: Float = 2f,
    private val stiffness: Float = DEFAULT_SPRING_STIFFNESS,
    private val damping: Float = DEFAULT_SPRING_DAMPING,
    private val rng: Random = Random.Default,
) {
    private val scale: Float
        get() = density.coerceAtLeast(1f)

    var isActive: Boolean = false
        private set
    var targetX: Float = 0f
        private set
    var targetY: Float = 0f
        private set
    var tipX: Float = 0f
        private set
    var tipY: Float = 0f
        private set
    var vx: Float = 0f
        private set
    var vy: Float = 0f
        private set
    var angleDeg: Float = 0f
        private set
    var angularVel: Float = 0f
        private set

    var rodTipX: Float = 0f
        private set
    var rodTipY: Float = 0f
        private set
    var rodBaseX: Float = 0f
        private set
    var rodBaseY: Float = 0f
        private set
    var stringCtrlX: Float = 0f
        private set
    var stringCtrlY: Float = 0f
        private set

    private val _particles = ArrayList<FeatherParticle>()
    val particles: List<FeatherParticle>
        get() = _particles

    fun start(x: Float, y: Float) {
        reset(x, y)
        isActive = true
    }

    fun reset(x: Float, y: Float) {
        targetX = x
        targetY = y
        tipX = x
        tipY = y
        vx = 0f
        vy = 0f
        angleDeg = 0f
        angularVel = 0f
        recomputeRodAndString()
    }

    fun setTarget(x: Float, y: Float) {
        if (!isActive) {
            start(x, y)
            return
        }
        targetX = x
        targetY = y
    }

    fun deactivate() {
        isActive = false
    }

    fun clear() {
        isActive = false
        vx = 0f
        vy = 0f
        angleDeg = 0f
        angularVel = 0f
        _particles.clear()
    }

    fun step(targetX: Float, targetY: Float, dtSec: Float): FeatherWandSnapshot {
        if (!isActive) {
            start(targetX, targetY)
        } else {
            this.targetX = targetX
            this.targetY = targetY
        }
        return stepCurrent(dtSec)
    }

    fun stepCurrent(dtSec: Float): FeatherWandSnapshot {
        if (dtSec <= 0f) {
            recomputeRodAndString()
            return snapshot()
        }
        val totalDt = dtSec.coerceAtMost(0.12f)
        if (isActive) {
            val substeps = ceil((totalDt / 0.016f).toDouble()).toInt().coerceAtLeast(1)
            val subDt = totalDt / substeps
            val s = scale
            val maxStretch = MAX_STRETCH_DP * s

            repeat(substeps) {
                val dx = targetX - tipX
                val dy = targetY - tipY
                val ax = dx * stiffness - vx * damping
                val ay = dy * stiffness - vy * damping

                vx += ax * subDt
                vy += ay * subDt
                tipX += vx * subDt
                tipY += vy * subDt

                val offX = tipX - targetX
                val offY = tipY - targetY
                val dist = hypot(offX.toDouble(), offY.toDouble()).toFloat()
                if (dist > maxStretch && dist > 1e-4f) {
                    val ratio = maxStretch / dist
                    tipX = targetX + offX * ratio
                    tipY = targetY + offY * ratio
                    vx *= 0.65f
                    vy *= 0.65f
                }

                val anchorTipX = targetX + ROD_TIP_DX_DP * s
                val anchorTipY = targetY + ROD_TIP_DY_DP * s
                val relX = tipX - anchorTipX
                val relY = (tipY - anchorTipY).coerceAtLeast(10f * s)
                val rawAngle = (atan2(relX.toDouble(), relY.toDouble()) * 180.0 / PI).toFloat()
                val swayTarget = (rawAngle * 0.78f - (vx / s) * 0.032f).coerceIn(-68f, 68f)

                val angAcc = (swayTarget - angleDeg) * DEFAULT_ANGULAR_STIFFNESS -
                    angularVel * DEFAULT_ANGULAR_DAMPING
                angularVel += angAcc * subDt
                angleDeg = (angleDeg + angularVel * subDt).coerceIn(-75f, 75f)
            }
            recomputeRodAndString()
        }

        stepParticles(totalDt)
        return snapshot()
    }

    fun burstCatch(x: Float, y: Float, count: Int = -1): List<FeatherParticle> {
        val n = if (count > 0) count.coerceIn(1, 12) else (5 + rng.nextInt(2)) // 5~6 fluff particles
        val s = scale
        val spawned = ArrayList<FeatherParticle>(n)
        val baseAngle = rng.nextFloat() * (2f * PI.toFloat())
        for (i in 0 until n) {
            val theta = baseAngle + (2f * PI.toFloat() * i / n) + (rng.nextFloat() * 0.56f - 0.28f)
            val speed = (38f + rng.nextFloat() * 54f) * s
            val maxLife = 0.54f + rng.nextFloat() * 0.12f
            val particle = FeatherParticle(
                x = x + (rng.nextFloat() * 10f - 5f) * s,
                y = y + (rng.nextFloat() * 10f - 5f) * s,
                vx = cos(theta) * speed,
                vy = sin(theta) * speed - 30f * s,
                alpha = 1f,
                life = 0f,
                maxLife = maxLife,
                colorIndex = i % 3,
                size = (4.5f + rng.nextFloat() * 3.0f) * s,
                rotationDeg = rng.nextFloat() * 90f - 45f,
            )
            _particles.add(particle)
            spawned.add(particle)
        }
        return spawned
    }

    private fun stepParticles(dt: Float) {
        if (_particles.isEmpty() || dt <= 0f) return
        val drag = exp((-3.2 * dt).toDouble()).toFloat()
        val gravity = 88f * scale
        val iter = _particles.iterator()
        while (iter.hasNext()) {
            val p = iter.next()
            p.life += dt
            if (p.life >= p.maxLife) {
                iter.remove()
            } else {
                p.vx *= drag
                p.vy = p.vy * drag + gravity * dt
                p.x += p.vx * dt
                p.y += p.vy * dt
                p.rotationDeg += (p.vx / scale) * 0.35f * dt
                p.alpha = (1f - p.life / p.maxLife).coerceIn(0f, 1f)
            }
        }
    }

    private fun recomputeRodAndString() {
        val s = scale
        val flexX = (-(vx / s) * 0.006f).coerceIn(-6f, 6f) * s
        val flexY = (-(vy / s) * 0.005f).coerceIn(-5f, 5f) * s

        rodTipX = targetX + ROD_TIP_DX_DP * s + flexX
        rodTipY = targetY + ROD_TIP_DY_DP * s + flexY
        rodBaseX = targetX + ROD_BASE_DX_DP * s
        rodBaseY = targetY + ROD_BASE_DY_DP * s

        val midX = 0.5f * (rodTipX + tipX)
        val midY = 0.5f * (rodTipY + tipY)
        val span = hypot((tipX - rodTipX).toDouble(), (tipY - rodTipY).toDouble()).toFloat()
        val restLen = 36f * s
        val slack = (restLen - span).coerceAtLeast(0f) * 0.36f
        val bowX = (-(vx / s) * 0.020f).coerceIn(-22f, 22f) * s
        val bowY = (8f * s + slack - (vy / s) * 0.012f * s).coerceIn(-16f * s, 24f * s)

        stringCtrlX = midX + bowX
        stringCtrlY = midY + bowY
    }

    fun snapshot(): FeatherWandSnapshot = FeatherWandSnapshot(
        active = isActive,
        targetX = targetX,
        targetY = targetY,
        rodBaseX = rodBaseX,
        rodBaseY = rodBaseY,
        rodTipX = rodTipX,
        rodTipY = rodTipY,
        stringCtrlX = stringCtrlX,
        stringCtrlY = stringCtrlY,
        tipX = tipX,
        tipY = tipY,
        vx = vx,
        vy = vy,
        angleDeg = angleDeg,
        angularVel = angularVel,
        particles = _particles.map { it.copy() },
    )

    companion object {
        const val DEFAULT_SPRING_STIFFNESS = 145f
        const val DEFAULT_SPRING_DAMPING = 14.5f
        const val DEFAULT_ANGULAR_STIFFNESS = 115f
        const val DEFAULT_ANGULAR_DAMPING = 11.5f
        const val MAX_STRETCH_DP = 115f
        private const val ROD_TIP_DX_DP = 11f
        private const val ROD_TIP_DY_DP = -30f
        private const val ROD_BASE_DX_DP = 64f
        private const val ROD_BASE_DY_DP = -66f
    }
}
