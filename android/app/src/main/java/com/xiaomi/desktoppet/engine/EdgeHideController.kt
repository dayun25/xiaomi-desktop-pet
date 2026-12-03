package com.xiaomi.desktoppet.engine

import com.xiaomi.desktoppet.model.HideAnchor
import com.xiaomi.desktoppet.model.PetInstanceConfig
import kotlin.math.abs
import kotlin.math.roundToInt

enum class HideStage {
    NONE,
    HIDDEN,
    PEEKING,
}

enum class HideTapAction {
    NONE,
    PEEK,
    RECALL,
}

data class PetSizeMetrics(
    val drawWidthPx: Int,
    val drawHeightPx: Int,
    val windowWidthPx: Int,
    val windowHeightPx: Int,
)

data class EdgeHideLayout(
    val anchor: HideAnchor,
    val stage: HideStage,
    val windowX: Int,
    val windowY: Int,
    val windowWidth: Int,
    val windowHeight: Int,
    val fullWidth: Int,
    val fullHeight: Int,
    val clipOffsetX: Float,
    val clipOffsetY: Float,
    val poseState: String,
    val baseRotationDegrees: Float = 0f,
    val pivotFractionX: Float = 0.5f,
    val pivotFractionY: Float = 0.5f,
)

enum class DndSettleAction {
    SETTLE_TO_ANCHOR,
    DEFER_UNTIL_DRAG_END,
    SKIP_HIDDEN,
}

data class DndCatInput(
    val petId: String,
    val visible: Boolean,
    val scalePercent: Int,
    val isDragging: Boolean,
    val x: Float,
    val widthPx: Int,
    val existingAnchor: HideAnchor? = null,
    val availableStates: Set<String> = setOf("stand", "sleep"),
)

data class DndSettleDecision(
    val petId: String,
    val action: DndSettleAction,
    val anchor: HideAnchor? = null,
    val poseState: String = "stand",
)

object EdgeHideController {

    const val BASE_PET_DP = 160f
    const val EDGE_EXPOSED_RATIO = 0.48f
    const val EDGE_PEEK_RATIO = 0.82f
    const val DEDICATED_EDGE_HIDDEN_WINDOW_RATIO = 0.44f
    const val DEDICATED_EDGE_PEEK_WINDOW_RATIO = 0.48f
    // Keep tuck shift <= 3.2% of full canvas width (~8px on 256px sprite) so dedicated
    // edge_peek sprites never slice off the inner ear while tucked.
    const val DEDICATED_EDGE_TUCK_SHIFT_RATIO = 0.032f
    // Wall-top pivot (80/256) keeps wall-flush body/paw pressed against screen edge with
    // zero gap and keeps ear tips from rotating above the top silhouette edge.
    const val DEDICATED_EDGE_PIVOT_Y_FRACTION = 0.3125f
    const val TOP_EXPOSED_RATIO = 0.56f
    const val TOP_PEEK_RATIO = 0.84f
    const val CORNER_EXPOSED_RATIO = 0.68f
    const val CORNER_PEEK_RATIO = 0.90f
    const val PEEK_TILT_MAX_DEGREES = 4.5f
    const val HIDE_TUCK_ANIM_MS = 280L
    const val KEYBOARD_DODGE_ANIM_MS = 360L
    const val KEYBOARD_RETURN_SLIDE_MS = 460L
    const val HIDE_PEEK_ANIM_MS = 220L

    fun easeOutCubic(t: Float): Float {
        val x = t.coerceIn(0f, 1f)
        val inv = 1f - x
        return 1f - inv * inv * inv
    }

    fun easeInOutCubic(t: Float): Float {
        val x = t.coerceIn(0f, 1f)
        return if (x < 0.5f) {
            4f * x * x * x
        } else {
            val k = -2f * x + 2f
            1f - (k * k * k) * 0.5f
        }
    }

    fun peekTiltDegrees(anchor: HideAnchor, progress: Float): Float {
        val eased = easeOutCubic(progress)
        val sign = when {
            anchor.isLeftSide -> 1f
            anchor.isTopEdge -> 1f
            else -> -1f
        }
        return sign * PEEK_TILT_MAX_DEGREES * eased
    }

    fun recommendedPoseState(
        anchor: HideAnchor,
        availableStates: Set<String> = setOf("stand", "sleep", "easter_sploot"),
    ): String = when (anchor) {
        HideAnchor.LEFT_EDGE -> if ("edge_peek_right" in availableStates) "edge_peek_right" else "stand"
        HideAnchor.RIGHT_EDGE -> if ("edge_peek_left" in availableStates) "edge_peek_left" else "stand"
        HideAnchor.TOP_EDGE -> if ("stand" in availableStates) "stand" else availableStates.firstOrNull() ?: "stand"
        HideAnchor.BOTTOM_LEFT_CORNER, HideAnchor.BOTTOM_RIGHT_CORNER -> when {
            "sleep" in availableStates -> "sleep"
            "easter_sploot" in availableStates -> "easter_sploot"
            else -> "stand"
        }
    }

    fun computePetSizeMetrics(
        canvasWidth: Int,
        canvasHeight: Int,
        displayScale: Float,
        scalePercent: Int,
        density: Float,
        basePetDp: Float = BASE_PET_DP,
    ): PetSizeMetrics {
        val safePercent = scalePercent.coerceIn(
            PetInstanceConfig.MIN_SCALE_PERCENT,
            PetInstanceConfig.MAX_SCALE_PERCENT,
        )
        if (safePercent == 0) {
            return PetSizeMetrics(0, 0, 0, 0)
        }
        val safeDisplayScale = if (displayScale.isFinite() && displayScale > 0f) displayScale else 1.0f
        val safeDensity = density.coerceAtLeast(1f)
        val aspect = canvasHeight.toFloat().coerceAtLeast(1f) / canvasWidth.toFloat().coerceAtLeast(1f)

        val drawW = (basePetDp * safeDisplayScale * (safePercent / 100f) * safeDensity)
            .roundToInt()
            .coerceAtLeast(1)
        val drawH = (drawW * aspect).roundToInt().coerceAtLeast(1)

        // Separate OS minimum touch window size from visual draw size so 1%..15% still visibly shrink.
        val minTouchPx = (24f * safeDensity).roundToInt().coerceAtLeast(24)
        val winW = maxOf(drawW, minTouchPx)
        val winH = maxOf(drawH, minTouchPx)
        return PetSizeMetrics(
            drawWidthPx = drawW,
            drawHeightPx = drawH,
            windowWidthPx = winW,
            windowHeightPx = winH,
        )
    }

    fun preserveBottomCenterPosition(
        oldX: Int,
        oldY: Int,
        oldWidth: Int,
        oldHeight: Int,
        newWidth: Int,
        newHeight: Int,
        bounds: ScreenBounds,
    ): Pair<Int, Int> {
        val oldCenterX = oldX + oldWidth * 0.5f
        val oldBottomY = oldY + oldHeight
        return bounds.clampPosition(
            x = (oldCenterX - newWidth * 0.5f).roundToInt(),
            y = oldBottomY - newHeight,
            petWidthPx = newWidth,
            petHeightPx = newHeight,
        )
    }

    fun preserveDragAnchorPosition(
        pointerRawX: Float,
        pointerRawY: Float,
        anchorRatioX: Float,
        anchorRatioY: Float,
        newWidth: Int,
        newHeight: Int,
    ): Pair<Float, Float> {
        val anchorX = newWidth * anchorRatioX.coerceIn(0f, 1f)
        val anchorY = newHeight * anchorRatioY.coerceIn(0f, 1f)
        return (pointerRawX - anchorX) to (pointerRawY - anchorY)
    }

    fun computeSafeBounds(
        screenLeft: Int,
        screenTop: Int,
        screenRight: Int,
        screenBottom: Int,
        insetLeft: Int,
        insetTop: Int,
        insetRight: Int,
        insetBottom: Int,
    ): ScreenBounds {
        val safeLeft = screenLeft + insetLeft.coerceAtLeast(0)
        val safeTop = screenTop + insetTop.coerceAtLeast(0)
        val safeRight = (screenRight - insetRight.coerceAtLeast(0)).coerceAtLeast(safeLeft + 100)
        val safeBottom = (screenBottom - insetBottom.coerceAtLeast(0)).coerceAtLeast(safeTop + 100)
        return ScreenBounds(
            left = safeLeft,
            top = safeTop,
            right = safeRight,
            bottom = safeBottom,
        )
    }

    fun computeLayout(
        anchor: HideAnchor,
        stage: HideStage,
        fullWidth: Int,
        fullHeight: Int,
        currentY: Int,
        safeBounds: ScreenBounds,
        minExposedPx: Int,
        availableStates: Set<String> = setOf("stand", "sleep", "easter_sploot"),
        currentX: Int = safeBounds.left,
    ): EdgeHideLayout {
        val safeFullW = fullWidth.coerceAtLeast(1)
        val safeFullH = fullHeight.coerceAtLeast(1)
        val poseState = recommendedPoseState(anchor, availableStates)

        if (anchor.isTopEdge) {
            val exposedRatio = if (stage == HideStage.PEEKING) TOP_PEEK_RATIO else TOP_EXPOSED_RATIO
            val maxAllowedW = safeBounds.width.coerceAtLeast(1)
            val maxAllowedH = safeBounds.height.coerceAtLeast(1)
            val effectiveW = minOf(safeFullW, maxAllowedW)
            val effectiveFullH = minOf(safeFullH, maxAllowedH)
            val desiredExposedH = (effectiveFullH * exposedRatio).roundToInt()
            val floorExposedH = minOf(effectiveFullH, minExposedPx.coerceAtLeast(1))
            val exposedH = desiredExposedH.coerceIn(floorExposedH, effectiveFullH)

            val maxX = maxOf(safeBounds.left, safeBounds.right - effectiveW)
            val windowX = currentX.coerceIn(safeBounds.left, maxX)
            val windowY = safeBounds.top
            val clipOffsetY = -(safeFullH - exposedH).toFloat()

            return EdgeHideLayout(
                anchor = anchor,
                stage = if (stage == HideStage.NONE) HideStage.HIDDEN else stage,
                windowX = windowX,
                windowY = windowY,
                windowWidth = effectiveW,
                windowHeight = exposedH,
                fullWidth = safeFullW,
                fullHeight = safeFullH,
                clipOffsetX = 0f,
                clipOffsetY = clipOffsetY,
                poseState = poseState,
                baseRotationDegrees = 180f,
            )
        }

        val isDedicatedSidePeek =
            (anchor == HideAnchor.LEFT_EDGE && poseState == "edge_peek_right") ||
                (anchor == HideAnchor.RIGHT_EDGE && poseState == "edge_peek_left")

        if (isDedicatedSidePeek) {
            // Dedicated edge_peek_right pixels live in x=[0..0.36*W] (left-wall flush);
            // edge_peek_left pixels live in x=[0.64*W..1.0*W] (right-wall flush).
            // Window hugs only the opaque peeking strip so BOTH left & right cats stay clearly visible.
            val windowRatio = if (stage == HideStage.PEEKING) {
                DEDICATED_EDGE_PEEK_WINDOW_RATIO
            } else {
                DEDICATED_EDGE_HIDDEN_WINDOW_RATIO
            }
            val maxAllowedW = safeBounds.width.coerceAtLeast(1)
            val effectiveFullW = minOf(safeFullW, maxAllowedW)
            val floorExposedW = minOf(effectiveFullW, minExposedPx.coerceAtLeast(1))
            val exposedW = (effectiveFullW * windowRatio).roundToInt().coerceIn(floorExposedW, effectiveFullW)

            val windowX = if (anchor.isLeftSide) {
                safeBounds.left
            } else {
                (safeBounds.right - exposedW).coerceAtLeast(safeBounds.left)
            }
            val groundY = safeBounds.groundYFor(safeFullH)
            val windowY = currentY.coerceIn(safeBounds.top, groundY)

            val tuckShift = if (stage == HideStage.PEEKING) 0f else safeFullW * DEDICATED_EDGE_TUCK_SHIFT_RATIO
            val clipOffsetX = if (anchor.isLeftSide) {
                -tuckShift
            } else {
                -(safeFullW - exposedW).toFloat() + tuckShift
            }

            return EdgeHideLayout(
                anchor = anchor,
                stage = if (stage == HideStage.NONE) HideStage.HIDDEN else stage,
                windowX = windowX,
                windowY = windowY,
                windowWidth = exposedW,
                windowHeight = safeFullH,
                fullWidth = safeFullW,
                fullHeight = safeFullH,
                clipOffsetX = clipOffsetX,
                clipOffsetY = 0f,
                poseState = poseState,
                baseRotationDegrees = 0f,
                pivotFractionX = if (anchor.isLeftSide) 0f else 1f,
                pivotFractionY = DEDICATED_EDGE_PIVOT_Y_FRACTION,
            )
        }

        val exposedRatio = when (anchor) {
            HideAnchor.LEFT_EDGE, HideAnchor.RIGHT_EDGE ->
                if (stage == HideStage.PEEKING) EDGE_PEEK_RATIO else EDGE_EXPOSED_RATIO
            HideAnchor.BOTTOM_LEFT_CORNER, HideAnchor.BOTTOM_RIGHT_CORNER ->
                if (stage == HideStage.PEEKING) CORNER_PEEK_RATIO else CORNER_EXPOSED_RATIO
            HideAnchor.TOP_EDGE ->
                if (stage == HideStage.PEEKING) TOP_PEEK_RATIO else TOP_EXPOSED_RATIO
        }

        val maxAllowedW = safeBounds.width.coerceAtLeast(1)
        val effectiveFullW = minOf(safeFullW, maxAllowedW)
        val desiredExposedW = (effectiveFullW * exposedRatio).roundToInt()
        val floorExposedW = minOf(effectiveFullW, minExposedPx.coerceAtLeast(1))
        val exposedW = desiredExposedW.coerceIn(floorExposedW, effectiveFullW)

        val windowX = if (anchor.isLeftSide) {
            safeBounds.left
        } else {
            (safeBounds.right - exposedW).coerceAtLeast(safeBounds.left)
        }

        val groundY = safeBounds.groundYFor(safeFullH)
        val windowY = if (anchor.isCorner) {
            groundY
        } else {
            currentY.coerceIn(safeBounds.top, groundY)
        }

        val clipOffsetX = if (anchor.isLeftSide) {
            -(safeFullW - exposedW).toFloat()
        } else {
            0f
        }

        return EdgeHideLayout(
            anchor = anchor,
            stage = if (stage == HideStage.NONE) HideStage.HIDDEN else stage,
            windowX = windowX,
            windowY = windowY,
            windowWidth = exposedW,
            windowHeight = safeFullH,
            fullWidth = safeFullW,
            fullHeight = safeFullH,
            clipOffsetX = clipOffsetX,
            clipOffsetY = 0f,
            poseState = poseState,
            baseRotationDegrees = 0f,
        )
    }

    fun onTapExposed(currentStage: HideStage): HideTapAction = when (currentStage) {
        HideStage.HIDDEN -> HideTapAction.PEEK
        HideStage.PEEKING -> HideTapAction.RECALL
        HideStage.NONE -> HideTapAction.NONE
    }

    fun shouldRecallOnDrag(
        anchor: HideAnchor,
        dragDeltaX: Float,
        thresholdPx: Float,
    ): Boolean = shouldRecallOnDrag(anchor, dragDeltaX, 0f, thresholdPx)

    fun shouldRecallOnDrag(
        anchor: HideAnchor,
        dragDeltaX: Float,
        dragDeltaY: Float,
        thresholdPx: Float,
    ): Boolean {
        val threshold = thresholdPx.coerceAtLeast(8f)
        return when {
            anchor.isTopEdge -> dragDeltaY >= threshold
            anchor.isLeftSide -> dragDeltaX >= threshold
            else -> dragDeltaX <= -threshold
        }
    }

    fun detectSnapAnchorOnDrop(
        x: Float,
        y: Float,
        fullWidth: Int,
        fullHeight: Int,
        safeBounds: ScreenBounds,
        edgeThresholdPx: Float,
        occupiedAnchors: Set<HideAnchor> = emptySet(),
    ): HideAnchor? {
        val leftDist = x - safeBounds.left
        val rightDist = safeBounds.right - (x + fullWidth)
        val topDist = y - safeBounds.top
        val topThresholdPx = maxOf(edgeThresholdPx * 1.8f, fullHeight * 0.30f)

        val nearLeft = leftDist <= edgeThresholdPx
        val nearRight = rightDist <= edgeThresholdPx
        val nearTop = topDist <= topThresholdPx
        if (!nearLeft && !nearRight && !nearTop) return null

        val groundY = safeBounds.groundYFor(fullHeight)
        val nearBottom = abs(y - groundY) <= fullHeight * 0.65f

        val preferTop = nearTop && (
            (!nearLeft && !nearRight) ||
                topDist <= minOf(leftDist, rightDist)
            )
        val preferred = when {
            preferTop -> HideAnchor.TOP_EDGE
            nearLeft && nearBottom -> HideAnchor.BOTTOM_LEFT_CORNER
            nearRight && nearBottom -> HideAnchor.BOTTOM_RIGHT_CORNER
            nearLeft -> HideAnchor.LEFT_EDGE
            else -> HideAnchor.RIGHT_EDGE
        }

        if (preferred == HideAnchor.TOP_EDGE ||
            preferred == HideAnchor.LEFT_EDGE ||
            preferred == HideAnchor.RIGHT_EDGE
        ) {
            // Multiple cats can hide cleanly along the same top/left/right edge
            // (side edges stack vertically via resolveNonOverlappingSideY without overlapping).
            return preferred
        }

        if (preferred !in occupiedAnchors) return preferred
        return chooseFreeAnchor(
            preferredAnchor = preferred,
            x = x,
            fullWidth = fullWidth,
            safeBounds = safeBounds,
            occupiedAnchors = occupiedAnchors,
            preferCorner = nearBottom,
        )
    }

    /**
     * Picks the nearest side edge (LEFT_EDGE or RIGHT_EDGE) purely from the cat's current X,
     * allowing multiple cats to peek from the same side instead of kicking across the screen.
     */
    fun nearestSideEdgeAnchor(
        x: Float,
        fullWidth: Int,
        safeBounds: ScreenBounds,
    ): HideAnchor {
        val midX = safeBounds.left + safeBounds.width * 0.5f
        val catCenterX = x + fullWidth * 0.5f
        return if (catCenterX < midX) HideAnchor.LEFT_EDGE else HideAnchor.RIGHT_EDGE
    }

    /**
     * Resolves a non-overlapping vertical Y coordinate for a cat hiding on LEFT_EDGE or RIGHT_EDGE
     * when one or more other cats are already peeking on that same edge.
     */
    fun resolveNonOverlappingSideY(
        desiredY: Int,
        fullHeight: Int,
        safeBounds: ScreenBounds,
        occupiedVerticalRanges: List<IntRange>,
        gapPx: Int = 12,
    ): Int {
        val safeH = fullHeight.coerceAtLeast(1)
        val minY = safeBounds.top
        val maxY = safeBounds.groundYFor(safeH).coerceAtLeast(minY)
        val clamped = desiredY.coerceIn(minY, maxY)
        if (occupiedVerticalRanges.isEmpty()) return clamped

        val safeGap = gapPx.coerceAtLeast(0)
        fun overlapsAny(y: Int): Boolean {
            val top = y
            val bottom = y + safeH
            return occupiedVerticalRanges.any { r ->
                top < (r.last + safeGap) && bottom > (r.first - safeGap)
            }
        }

        if (!overlapsAny(clamped)) return clamped

        val candidates = LinkedHashSet<Int>()
        for (r in occupiedVerticalRanges) {
            val above = r.first - safeGap - safeH
            val below = r.last + safeGap
            if (above in minY..maxY) candidates.add(above)
            if (below in minY..maxY) candidates.add(below)
        }
        candidates.add(minY)
        candidates.add(maxY)

        val valid = candidates.filter { !overlapsAny(it) }
        if (valid.isNotEmpty()) {
            return valid.minByOrNull { abs(it - clamped) } ?: clamped
        }

        // Tight-space fallback: pick candidate with minimal overlap area.
        return candidates.minByOrNull { y ->
            val top = y
            val bottom = y + safeH
            occupiedVerticalRanges.sumOf { r ->
                (minOf(bottom, r.last) - maxOf(top, r.first)).coerceAtLeast(0)
            }
        } ?: clamped
    }

    fun chooseFreeAnchor(
        preferredAnchor: HideAnchor? = null,
        x: Float,
        fullWidth: Int,
        safeBounds: ScreenBounds,
        occupiedAnchors: Set<HideAnchor> = emptySet(),
        preferCorner: Boolean = false,
    ): HideAnchor {
        val midX = safeBounds.left + safeBounds.width * 0.5f
        val catCenterX = x + fullWidth * 0.5f
        val isLeftCloser = catCenterX < midX

        val order = mutableListOf<HideAnchor>()
        if (preferredAnchor != null) {
            order.add(preferredAnchor)
        }
        val defaults = if (preferCorner) {
            if (isLeftCloser) {
                listOf(
                    HideAnchor.BOTTOM_LEFT_CORNER,
                    HideAnchor.BOTTOM_RIGHT_CORNER,
                    HideAnchor.LEFT_EDGE,
                    HideAnchor.RIGHT_EDGE,
                )
            } else {
                listOf(
                    HideAnchor.BOTTOM_RIGHT_CORNER,
                    HideAnchor.BOTTOM_LEFT_CORNER,
                    HideAnchor.RIGHT_EDGE,
                    HideAnchor.LEFT_EDGE,
                )
            }
        } else {
            if (isLeftCloser) {
                listOf(
                    HideAnchor.LEFT_EDGE,
                    HideAnchor.RIGHT_EDGE,
                    HideAnchor.BOTTOM_LEFT_CORNER,
                    HideAnchor.BOTTOM_RIGHT_CORNER,
                )
            } else {
                listOf(
                    HideAnchor.RIGHT_EDGE,
                    HideAnchor.LEFT_EDGE,
                    HideAnchor.BOTTOM_RIGHT_CORNER,
                    HideAnchor.BOTTOM_LEFT_CORNER,
                )
            }
        }
        for (a in defaults) {
            if (a !in order) order.add(a)
        }
        return order.firstOrNull { it !in occupiedAnchors } ?: order.first()
    }

    fun computeRecallPosition(
        anchor: HideAnchor?,
        fullWidth: Int,
        fullHeight: Int,
        safeBounds: ScreenBounds,
        marginPx: Int,
        slotIndex: Int = 0,
        currentX: Int? = null,
    ): Pair<Int, Int> {
        val groundY = safeBounds.groundYFor(fullHeight)
        val rawX = when (anchor) {
            HideAnchor.TOP_EDGE ->
                currentX ?: (safeBounds.left + (safeBounds.width - fullWidth) / 2)
            HideAnchor.LEFT_EDGE, HideAnchor.BOTTOM_LEFT_CORNER ->
                safeBounds.left + marginPx + slotIndex * (fullWidth + marginPx)
            HideAnchor.RIGHT_EDGE, HideAnchor.BOTTOM_RIGHT_CORNER, null ->
                safeBounds.right - fullWidth - marginPx - slotIndex * (fullWidth + marginPx)
        }
        return safeBounds.clampPosition(rawX, groundY, fullWidth, fullHeight)
    }

    fun planDndSettle(
        cats: List<DndCatInput>,
        safeBounds: ScreenBounds,
    ): List<DndSettleDecision> {
        val occupied = LinkedHashSet<HideAnchor>()
        val decisions = ArrayList<DndSettleDecision>(cats.size)

        for (cat in cats) {
            if (!cat.visible || cat.scalePercent <= 0) {
                decisions.add(
                    DndSettleDecision(
                        petId = cat.petId,
                        action = DndSettleAction.SKIP_HIDDEN,
                    ),
                )
                continue
            }
            if (cat.isDragging) {
                decisions.add(
                    DndSettleDecision(
                        petId = cat.petId,
                        action = DndSettleAction.DEFER_UNTIL_DRAG_END,
                    ),
                )
                continue
            }
            val chosen = chooseFreeAnchor(
                preferredAnchor = cat.existingAnchor,
                x = cat.x,
                fullWidth = cat.widthPx,
                safeBounds = safeBounds,
                occupiedAnchors = occupied,
                preferCorner = true,
            )
            occupied.add(chosen)
            val quietPose = when {
                chosen.isCorner && "sleep" in cat.availableStates -> "sleep"
                else -> recommendedPoseState(chosen, cat.availableStates)
            }
            decisions.add(
                DndSettleDecision(
                    petId = cat.petId,
                    action = DndSettleAction.SETTLE_TO_ANCHOR,
                    anchor = chosen,
                    poseState = quietPose,
                ),
            )
        }
        return decisions
    }
}
