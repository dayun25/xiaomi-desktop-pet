package com.xiaomi.desktoppet.engine

import com.xiaomi.desktoppet.model.HideAnchor
import kotlin.math.roundToInt

enum class KeyboardSource {
    NONE,
    OVERLAY_PROBE,
    ACCESSIBILITY,
}

data class KeyboardState(
    val visible: Boolean = false,
    val topPx: Int = 0,
    val heightPx: Int = 0,
    val source: KeyboardSource = KeyboardSource.NONE,
)

/**
 * Pure JVM-testable logic for keeping floating cats completely out of the soft keyboard (IME) area.
 *
 * When typing, cats glide smoothly to the LEFT_EDGE and RIGHT_EDGE right above the app's input bar
 * (never flying up to the status bar / top title bar), and linger calmly on the edges after the
 * keyboard closes before smoothly gliding back down.
 */
object KeyboardAvoidanceController {

    const val MIN_KEYBOARD_HEIGHT_DP = 110f
    const val KEYBOARD_GAP_DP = 10f
    const val INPUT_BAR_CLEARANCE_DP = 68f
    const val TOP_APP_BAR_CLEARANCE_DP = 56f
    const val MIN_USABLE_ABOVE_KEYBOARD_DP = 140f
    const val POST_KEYBOARD_LINGER_MIN_MS = 5_000L
    const val POST_KEYBOARD_LINGER_STAGGER_MS = 2_200L

    fun effectiveBoundsForKeyboard(
        baseSafeBounds: ScreenBounds,
        keyboardState: KeyboardState,
        screenBottomPx: Int,
        minUsableHeightPx: Int,
        gapPx: Int,
    ): ScreenBounds {
        if (!keyboardState.visible) return baseSafeBounds
        val safeGap = gapPx.coerceAtLeast(0)
        val imeTop = resolveKeyboardTopPx(
            baseSafeBounds = baseSafeBounds,
            keyboardState = keyboardState,
            screenBottomPx = screenBottomPx,
        ) ?: return baseSafeBounds

        val minBottom = (baseSafeBounds.top + minUsableHeightPx.coerceAtLeast(80))
            .coerceAtMost(baseSafeBounds.bottom)
        val adjustedBottom = (imeTop - safeGap).coerceIn(minBottom, baseSafeBounds.bottom)
        return baseSafeBounds.copy(bottom = adjustedBottom)
    }

    fun resolveKeyboardTopPx(
        baseSafeBounds: ScreenBounds,
        keyboardState: KeyboardState,
        screenBottomPx: Int,
    ): Int? {
        if (!keyboardState.visible) return null
        val candidate = when {
            keyboardState.topPx > baseSafeBounds.top && keyboardState.topPx < screenBottomPx ->
                keyboardState.topPx
            keyboardState.heightPx > 0 ->
                screenBottomPx - keyboardState.heightPx
            else -> return null
        }
        return if (candidate < baseSafeBounds.bottom) candidate else null
    }

    fun overlapsKeyboard(
        windowY: Int,
        windowHeight: Int,
        keyboardTopPx: Int,
        gapPx: Int = 0,
    ): Boolean {
        if (keyboardTopPx <= 0) return false
        val safeBottomLimit = keyboardTopPx - gapPx.coerceAtLeast(0)
        return (windowY + windowHeight) > safeBottomLimit
    }

    /**
     * Always routes keyboard-dodging cats to LEFT_EDGE and RIGHT_EDGE (never TOP_EDGE),
     * preferring the side closer to each cat's current X so paths don't awkwardly cross.
     */
    fun chooseKeyboardDodgeAnchor(
        petX: Float,
        fullWidth: Int,
        safeBoundsAboveKeyboard: ScreenBounds,
        occupiedAnchors: Set<HideAnchor>,
    ): HideAnchor {
        val midX = safeBoundsAboveKeyboard.left + safeBoundsAboveKeyboard.width * 0.5f
        val centerX = petX + fullWidth * 0.5f
        val isLeftCloser = centerX < midX

        val order = if (isLeftCloser) {
            listOf(HideAnchor.LEFT_EDGE, HideAnchor.RIGHT_EDGE)
        } else {
            listOf(HideAnchor.RIGHT_EDGE, HideAnchor.LEFT_EDGE)
        }
        return order.firstOrNull { it !in occupiedAnchors } ?: order.first()
    }

    /**
     * Assigns LEFT_EDGE / RIGHT_EDGE to a list of dodging cats sorted by X so the leftmost cat
     * glides cleanly to LEFT_EDGE and the rightmost cat glides cleanly to RIGHT_EDGE.
     */
    fun assignKeyboardSideAnchors(
        catsByX: List<Pair<String, Float>>,
        safeBoundsAboveKeyboard: ScreenBounds,
        occupiedSideAnchors: Set<HideAnchor> = emptySet(),
    ): Map<String, HideAnchor> {
        val result = LinkedHashMap<String, HideAnchor>()
        if (catsByX.isEmpty()) return result
        val used = LinkedHashSet(occupiedSideAnchors)

        if (catsByX.size == 1) {
            val (id, x) = catsByX.first()
            result[id] = chooseKeyboardDodgeAnchor(x, 0, safeBoundsAboveKeyboard, used)
            return result
        }

        val sorted = catsByX.sortedBy { it.second }
        val leftId = sorted.first().first
        val rightId = sorted.last().first
        val leftAnchor = if (HideAnchor.LEFT_EDGE !in used) HideAnchor.LEFT_EDGE else HideAnchor.RIGHT_EDGE
        used.add(leftAnchor)
        val rightAnchor = if (HideAnchor.RIGHT_EDGE !in used) HideAnchor.RIGHT_EDGE else HideAnchor.LEFT_EDGE
        result[leftId] = leftAnchor
        result[rightId] = rightAnchor

        for (i in 1 until sorted.size - 1) {
            val (id, x) = sorted[i]
            result[id] = chooseKeyboardDodgeAnchor(x, 0, safeBoundsAboveKeyboard, used)
        }
        return result
    }

    /**
     * Places the dodging cat on the left/right screen edge right above the app's chat input bar
     * (i.e. keyboardTopPx - inputBarClearancePx - fullHeight), staying below the app title bar
     * when space allows and never overlapping the keyboard or input bar.
     */
    fun computeKeyboardDodgeSideY(
        safeBoundsAboveKeyboard: ScreenBounds,
        keyboardTopPx: Int,
        fullHeight: Int,
        inputBarClearancePx: Int,
        topAppBarClearancePx: Int,
        slotIndex: Int = 0,
    ): Int {
        val maxY = (keyboardTopPx - inputBarClearancePx.coerceAtLeast(0) - fullHeight)
            .coerceAtMost(safeBoundsAboveKeyboard.groundYFor(fullHeight))
        val preferredMinY = (safeBoundsAboveKeyboard.top + topAppBarClearancePx.coerceAtLeast(0))
            .coerceAtMost(maxOf(safeBoundsAboveKeyboard.top, maxY))
        // Slight vertical offset between the two cats looks organic rather than mirrored robots.
        val staggerUpPx = if (slotIndex % 2 == 0) 0 else (fullHeight * 0.12f).roundToInt()
        val desiredY = maxY - staggerUpPx
        return desiredY.coerceIn(preferredMinY, maxOf(preferredMinY, maxY))
            .coerceIn(safeBoundsAboveKeyboard.top, safeBoundsAboveKeyboard.groundYFor(fullHeight))
    }

    fun computeKeyboardDodgeX(
        petX: Float,
        fullWidth: Int,
        safeBoundsAboveKeyboard: ScreenBounds,
        slotIndex: Int,
        totalSlots: Int,
    ): Int {
        val maxX = maxOf(safeBoundsAboveKeyboard.left, safeBoundsAboveKeyboard.right - fullWidth)
        if (totalSlots <= 1) {
            return petX.roundToInt().coerceIn(safeBoundsAboveKeyboard.left, maxX)
        }
        val ratio = if (slotIndex % 2 == 0) 0.28f else 0.72f
        val target = safeBoundsAboveKeyboard.left + (safeBoundsAboveKeyboard.width * ratio - fullWidth * 0.5f).roundToInt()
        return target.coerceIn(safeBoundsAboveKeyboard.left, maxX)
    }

    fun computePostKeyboardLingerMs(slotIndex: Int): Long =
        POST_KEYBOARD_LINGER_MIN_MS + (slotIndex.coerceAtLeast(0) * POST_KEYBOARD_LINGER_STAGGER_MS)

    /**
     * Heuristic keyboard height extraction for the zero-permission overlay IME probe.
     */
    fun detectProbeKeyboardState(
        screenHeightPx: Int,
        imeInsetBottomPx: Int,
        imeInsetVisible: Boolean,
        visibleFrameBottomPx: Int,
        probeViewHeightPx: Int,
        navBarInsetPx: Int,
        statusBarInsetPx: Int,
        minKeyboardHeightPx: Int,
    ): KeyboardState {
        if (screenHeightPx <= 0) return KeyboardState()
        val threshold = maxOf(minKeyboardHeightPx, (screenHeightPx * 0.16f).roundToInt())

        if (imeInsetVisible && imeInsetBottomPx >= threshold && imeInsetBottomPx < screenHeightPx) {
            val topPx = (screenHeightPx - imeInsetBottomPx).coerceAtLeast(statusBarInsetPx)
            return KeyboardState(
                visible = true,
                topPx = topPx,
                heightPx = imeInsetBottomPx,
                source = KeyboardSource.OVERLAY_PROBE,
            )
        }

        val frameDiff = if (visibleFrameBottomPx in 1 until screenHeightPx) {
            screenHeightPx - visibleFrameBottomPx
        } else {
            0
        }
        val probeDiff = if (probeViewHeightPx in 1 until screenHeightPx) {
            screenHeightPx - probeViewHeightPx - statusBarInsetPx
        } else {
            0
        }
        val inferredHeight = maxOf(frameDiff, probeDiff)
        if (inferredHeight >= threshold && inferredHeight > navBarInsetPx + minKeyboardHeightPx / 2) {
            val topPx = (screenHeightPx - inferredHeight).coerceAtLeast(statusBarInsetPx)
            return KeyboardState(
                visible = true,
                topPx = topPx,
                heightPx = inferredHeight,
                source = KeyboardSource.OVERLAY_PROBE,
            )
        }
        return KeyboardState(visible = false, source = KeyboardSource.OVERLAY_PROBE)
    }
}
