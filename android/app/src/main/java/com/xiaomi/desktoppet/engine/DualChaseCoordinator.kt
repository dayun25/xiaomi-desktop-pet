package com.xiaomi.desktoppet.engine

import kotlin.math.abs
import kotlin.random.Random

/**
 * Dual-cat mobile chase mode:
 * - [CO_POUNCE]: both cats actively stalk, flank, and pounce on the feather wand together.
 * - [SPECTATOR]: only the primary cat chases; the secondary cat peeks from the screen edge externally.
 */
enum class DualChaseMode {
    CO_POUNCE,
    SPECTATOR,
}

data class CatChaseSlot(
    val petId: String,
    val isPrimary: Boolean,
    val engine: TouchChaseEngine,
)

data class ChaseCatchEvent(
    val petId: String,
    val x: Float,
    val y: Float,
    val totalCatchCount: Int,
)

data class DualChaseSnapshot(
    val mode: DualChaseMode,
    val activePetIds: List<String>,
    val spectatorPetId: String?,
    val states: Map<String, TouchChaseState>,
    val totalCatchCount: Int,
    val totalMissCount: Int,
    val dominantPhase: TouchChasePhase,
    val recentCatches: List<ChaseCatchEvent>,
)

/**
 * Pure Kotlin coordinator managing 1~2 [TouchChaseEngine] slots for Android feather-wand play.
 *
 * Coordinates:
 * - Left/right non-crossing flanking offsets (`±0.55 * catWidth`).
 * - Staggered pounce launch delays (`0.28~0.42s`) so two cats never jump in lockstep.
 * - Ground minimum-separation guard to prevent full overlap.
 * - Partner micro-reaction (brief pause & yield) when either cat catches the feather.
 * - Instant switching between [DualChaseMode.CO_POUNCE] and [DualChaseMode.SPECTATOR].
 */
class DualChaseCoordinator(
    private val density: Float = 2f,
    private val rng: Random = Random.Default,
) {
    private val slots = ArrayList<CatChaseSlot>(2)
    private var arenaWidthPx: Float = 1080f
    private var mode: DualChaseMode = DualChaseMode.CO_POUNCE
    private var fingerDown: Boolean = false
    private var liveTargetX: Float? = null
    private var liveTargetY: Float? = null

    private val prevPhases = HashMap<String, TouchChasePhase>()
    private val prevCatches = HashMap<String, Int>()
    private var totalCatchCount: Int = 0
    private var totalMissCount: Int = 0

    var onSpectatorModeChanged: ((mode: DualChaseMode, spectatorPetId: String?) -> Unit)? = null
    var onCatchEvent: ((ChaseCatchEvent) -> Unit)? = null

    val currentMode: DualChaseMode
        get() = mode

    val slotCount: Int
        get() = slots.size

    fun hasSecondaryPet(): Boolean = slots.size >= 2

    fun primarySlot(): CatChaseSlot? = slots.firstOrNull { it.isPrimary } ?: slots.firstOrNull()

    fun secondarySlot(): CatChaseSlot? = slots.firstOrNull { !it.isPrimary } ?: slots.getOrNull(1)

    fun activeSlots(): List<CatChaseSlot> {
        if (slots.isEmpty()) return emptyList()
        if (slots.size == 1 || mode == DualChaseMode.CO_POUNCE) {
            return slots.toList()
        }
        val primary = primarySlot()
        return if (primary != null) listOf(primary) else emptyList()
    }

    fun spectatorPetId(): String? {
        if (slots.size < 2 || mode != DualChaseMode.SPECTATOR) return null
        return secondarySlot()?.petId
    }

    fun configureSlots(
        slotConfigs: List<CatChaseSlot>,
        initialMode: DualChaseMode = DualChaseMode.CO_POUNCE,
    ) {
        slots.clear()
        slots.addAll(slotConfigs.take(2))
        mode = if (slots.size >= 2) initialMode else DualChaseMode.CO_POUNCE
        prevPhases.clear()
        prevCatches.clear()
        totalCatchCount = 0
        totalMissCount = 0
        for (slot in slots) {
            slot.engine.targetXOffsetPx = 0f
            slot.engine.pounceDelayRemainingSec = 0f
            val st = slot.engine.snapshot()
            prevPhases[slot.petId] = st.phase
            prevCatches[slot.petId] = st.catchCount
            totalCatchCount += st.catchCount
            totalMissCount += st.missCount
        }
    }

    fun setMode(newMode: DualChaseMode) {
        val effectiveMode = if (slots.size >= 2) newMode else DualChaseMode.CO_POUNCE
        if (effectiveMode == mode) return
        mode = effectiveMode
        val secondary = secondarySlot()
        if (effectiveMode == DualChaseMode.SPECTATOR) {
            secondary?.engine?.let { eng ->
                eng.targetXOffsetPx = 0f
                eng.pounceDelayRemainingSec = 0f
                eng.onCancelOrBackground()
            }
            primarySlot()?.engine?.targetXOffsetPx = 0f
            onSpectatorModeChanged?.invoke(DualChaseMode.SPECTATOR, secondary?.petId)
        } else {
            if (fingerDown && liveTargetX != null && liveTargetY != null) {
                secondary?.engine?.onFingerDownOrMove(liveTargetX!!, liveTargetY!!)
            }
            onSpectatorModeChanged?.invoke(DualChaseMode.CO_POUNCE, null)
        }
    }

    fun configureArena(
        arenaWidthPx: Float,
        arenaHeightPx: Float,
        sizesByPetId: Map<String, Pair<Float, Float>>,
        bottomPaddingPx: Float = 24f * density,
        resetCatPosition: Boolean = false,
        topPaddingPx: Float = 24f * density,
    ) {
        this.arenaWidthPx = arenaWidthPx.coerceAtLeast(100f)
        for ((index, slot) in slots.withIndex()) {
            val (w, h) = sizesByPetId[slot.petId] ?: (200f to 200f)
            slot.engine.configureArena(
                arenaWidthPx = this.arenaWidthPx,
                arenaHeightPx = arenaHeightPx,
                catWidthPx = w,
                catHeightPx = h,
                bottomPaddingPx = bottomPaddingPx,
                resetCatPosition = resetCatPosition,
                topPaddingPx = topPaddingPx,
            )
            if (resetCatPosition && slots.size == 2) {
                val defaultX = if (index == 0) {
                    (this.arenaWidthPx * 0.30f - w * 0.5f).coerceIn(0f, (this.arenaWidthPx - w).coerceAtLeast(0f))
                } else {
                    (this.arenaWidthPx * 0.70f - w * 0.5f).coerceIn(0f, (this.arenaWidthPx - w).coerceAtLeast(0f))
                }
                slot.engine.setCatX(defaultX)
            }
        }
    }

    fun setPetX(petId: String, x: Float) {
        slots.firstOrNull { it.petId == petId }?.engine?.setCatX(x)
    }

    fun onTargetDownOrMove(x: Float, y: Float) {
        fingerDown = true
        liveTargetX = x
        liveTargetY = y
        val active = activeSlots()
        if (active.size >= 2) {
            assignFlankOffsets(active, x, y)
        } else {
            active.firstOrNull()?.engine?.targetXOffsetPx = 0f
        }
        val ordered = if (active.size >= 2) {
            active.sortedBy { slot ->
                abs((slot.engine.currentCatX + slot.engine.currentCatWidth * 0.5f) - x)
            }
        } else {
            active
        }
        for (slot in ordered) {
            val prevPhase = prevPhases[slot.petId] ?: slot.engine.currentPhase
            slot.engine.onFingerDownOrMove(x, y)
            val currPhase = slot.engine.currentPhase
            prevPhases[slot.petId] = currPhase
            val enteredJump = (currPhase == TouchChasePhase.CROUCHING || currPhase == TouchChasePhase.POUNCING) &&
                (prevPhase != TouchChasePhase.CROUCHING && prevPhase != TouchChasePhase.POUNCING)
            if (enteredJump && ordered.size >= 2) {
                staggerPartnersOf(slot, ordered)
            }
        }
    }

    fun onTargetUp() {
        fingerDown = false
        liveTargetX = null
        liveTargetY = null
        for (slot in activeSlots()) {
            slot.engine.onFingerUp()
        }
    }

    fun onCancelOrBackground() {
        fingerDown = false
        liveTargetX = null
        liveTargetY = null
        for (slot in slots) {
            slot.engine.targetXOffsetPx = 0f
            slot.engine.pounceDelayRemainingSec = 0f
            slot.engine.onCancelOrBackground()
            prevPhases[slot.petId] = TouchChasePhase.IDLE
        }
    }

    fun step(dtSec: Float): DualChaseSnapshot {
        val active = activeSlots()
        if (active.isEmpty()) {
            return snapshot()
        }

        val tx = liveTargetX
        val ty = liveTargetY
        if (active.size >= 2 && tx != null && ty != null) {
            assignFlankOffsets(active, tx, ty)
        } else if (active.size == 1) {
            active[0].engine.targetXOffsetPx = 0f
        }

        // Step the cat closer to the target first so it cleanly claims the lead pounce.
        val ordered = if (active.size >= 2 && tx != null) {
            active.sortedBy { slot ->
                abs((slot.engine.currentCatX + slot.engine.currentCatWidth * 0.5f) - tx)
            }
        } else {
            active
        }

        val newCatches = ArrayList<ChaseCatchEvent>()
        val statesMap = LinkedHashMap<String, TouchChaseState>(active.size)

        for (slot in ordered) {
            val prevPhase = prevPhases[slot.petId] ?: slot.engine.currentPhase
            val prevCatch = prevCatches[slot.petId] ?: slot.engine.currentCatchCount

            val st = slot.engine.step(dtSec)
            statesMap[slot.petId] = st
            prevPhases[slot.petId] = st.phase

            val enteredJump = (st.phase == TouchChasePhase.CROUCHING || st.phase == TouchChasePhase.POUNCING) &&
                (prevPhase != TouchChasePhase.CROUCHING && prevPhase != TouchChasePhase.POUNCING)
            if (enteredJump && ordered.size >= 2) {
                staggerPartnersOf(slot, ordered)
            }

            if (st.catchCount > prevCatch) {
                prevCatches[slot.petId] = st.catchCount
                val catchX = st.holdX ?: st.pawTipX
                val catchY = st.holdY ?: st.pawTipY
                newCatches.add(
                    ChaseCatchEvent(
                        petId = slot.petId,
                        x = catchX,
                        y = catchY,
                        totalCatchCount = computeTotalCatches(),
                    ),
                )
            }
        }

        // Trigger brief partner micro-reaction on any catch.
        for (ev in newCatches) {
            for (other in ordered) {
                if (other.petId == ev.petId) continue
                other.engine.reactToPartnerCatch(PARTNER_CATCH_PAUSE_SEC, catchX = ev.x)
                statesMap[other.petId] = other.engine.snapshot()
            }
            onCatchEvent?.invoke(ev)
        }

        // Enforce ground minimum separation when both cats are grounded so they never fully overlap.
        if (active.size == 2) {
            enforceGroundSeparation(active[0], active[1])
            statesMap[active[0].petId] = active[0].engine.snapshot()
            statesMap[active[1].petId] = active[1].engine.snapshot()
        }

        totalCatchCount = computeTotalCatches()
        totalMissCount = slots.sumOf { it.engine.snapshot().missCount }

        return DualChaseSnapshot(
            mode = mode,
            activePetIds = active.map { it.petId },
            spectatorPetId = spectatorPetId(),
            states = statesMap,
            totalCatchCount = totalCatchCount,
            totalMissCount = totalMissCount,
            dominantPhase = pickDominantPhase(statesMap.values),
            recentCatches = newCatches,
        )
    }

    fun snapshot(): DualChaseSnapshot {
        val active = activeSlots()
        val statesMap = LinkedHashMap<String, TouchChaseState>(active.size)
        for (slot in active) {
            statesMap[slot.petId] = slot.engine.snapshot()
        }
        return DualChaseSnapshot(
            mode = mode,
            activePetIds = active.map { it.petId },
            spectatorPetId = spectatorPetId(),
            states = statesMap,
            totalCatchCount = computeTotalCatches(),
            totalMissCount = slots.sumOf { it.engine.snapshot().missCount },
            dominantPhase = pickDominantPhase(statesMap.values),
            recentCatches = emptyList(),
        )
    }

    fun finalCatXMap(): Map<String, Float> {
        val map = LinkedHashMap<String, Float>(slots.size)
        for (slot in slots) {
            map[slot.petId] = slot.engine.currentCatX
        }
        return map
    }

    private fun computeTotalCatches(): Int = slots.sumOf { it.engine.currentCatchCount }

    private fun drawStaggerDelaySec(): Float =
        STAGGER_MIN_SEC + rng.nextFloat() * (STAGGER_MAX_SEC - STAGGER_MIN_SEC)

    private fun staggerPartnersOf(lead: CatChaseSlot, ordered: List<CatChaseSlot>) {
        for (other in ordered) {
            if (other.petId == lead.petId) continue
            if (!other.engine.isAirborne &&
                other.engine.currentPhase != TouchChasePhase.HOLDING &&
                other.engine.currentPhase != TouchChasePhase.CROUCHING &&
                other.engine.pounceDelayRemainingSec <= 0f
            ) {
                other.engine.injectPounceDelay(drawStaggerDelaySec())
            }
        }
    }

    private fun assignFlankOffsets(
        active: List<CatChaseSlot>,
        targetX: Float,
        targetY: Float,
    ) {
        if (active.size < 2) return
        val a = active[0]
        val b = active[1]
        val centerA = a.engine.currentCatX + a.engine.currentCatWidth * 0.5f
        val centerB = b.engine.currentCatX + b.engine.currentCatWidth * 0.5f

        val leftSlot: CatChaseSlot
        val rightSlot: CatChaseSlot
        if (centerA <= centerB) {
            leftSlot = a
            rightSlot = b
        } else {
            leftSlot = b
            rightSlot = a
        }

        val highTarget = targetY < minOf(leftSlot.engine.reachTopY, rightSlot.engine.reachTopY)
        if (highTarget) {
            leftSlot.engine.targetXOffsetPx = -FLANK_OFFSET_RATIO * leftSlot.engine.currentCatWidth
            rightSlot.engine.targetXOffsetPx = +FLANK_OFFSET_RATIO * rightSlot.engine.currentCatWidth
        } else {
            val distLeft = abs((leftSlot.engine.currentCatX + leftSlot.engine.currentCatWidth * 0.5f) - targetX)
            val distRight = abs((rightSlot.engine.currentCatX + rightSlot.engine.currentCatWidth * 0.5f) - targetX)
            if (distLeft <= distRight) {
                leftSlot.engine.targetXOffsetPx = 0f
                rightSlot.engine.targetXOffsetPx = +FLANK_OFFSET_RATIO * rightSlot.engine.currentCatWidth
            } else {
                leftSlot.engine.targetXOffsetPx = -FLANK_OFFSET_RATIO * leftSlot.engine.currentCatWidth
                rightSlot.engine.targetXOffsetPx = 0f
            }
        }
    }

    private fun enforceGroundSeparation(slotA: CatChaseSlot, slotB: CatChaseSlot) {
        val engA = slotA.engine
        val engB = slotB.engine
        if (engA.isAirborne || engB.isAirborne) return
        if (engA.currentPhase == TouchChasePhase.HOLDING || engB.currentPhase == TouchChasePhase.HOLDING) return

        val centerA = engA.currentCatX + engA.currentCatWidth * 0.5f
        val centerB = engB.currentCatX + engB.currentCatWidth * 0.5f
        val minSep = MIN_SEPARATION_RATIO * minOf(engA.currentCatWidth, engB.currentCatWidth)
        val dx = centerB - centerA
        if (abs(dx) >= minSep) return

        val deficit = (minSep - abs(dx)) * 0.5f
        val pushSign = if (dx >= 0f) 1f else -1f
        engA.setCatX(engA.currentCatX - pushSign * deficit)
        engB.setCatX(engB.currentCatX + pushSign * deficit)
    }

    private fun pickDominantPhase(states: Collection<TouchChaseState>): TouchChasePhase {
        if (states.isEmpty()) return TouchChasePhase.IDLE
        return states.maxByOrNull { phasePriority(it.phase) }?.phase ?: TouchChasePhase.IDLE
    }

    private fun phasePriority(phase: TouchChasePhase): Int = when (phase) {
        TouchChasePhase.HOLDING -> 8
        TouchChasePhase.POUNCING -> 7
        TouchChasePhase.CROUCHING -> 6
        TouchChasePhase.MISSED -> 5
        TouchChasePhase.FALLING -> 4
        TouchChasePhase.CHASING -> 3
        TouchChasePhase.RELEASED -> 2
        TouchChasePhase.WAITING -> 1
        TouchChasePhase.IDLE -> 0
    }

    companion object {
        const val FLANK_OFFSET_RATIO = 0.55f
        const val STAGGER_MIN_SEC = 0.28f
        const val STAGGER_MAX_SEC = 0.42f
        const val PARTNER_CATCH_PAUSE_SEC = 0.45f
        const val MIN_SEPARATION_RATIO = 0.58f
    }
}
