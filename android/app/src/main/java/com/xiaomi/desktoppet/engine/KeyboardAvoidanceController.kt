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
 */
object KeyboardAvoidanceController {

    const val MIN_KEYBOARD_HEIGHT_DP = 110f
    const val KEYBOARD_GAP_DP = 10f
    const val MIN_USABLE_ABOVE_KEYBOARD_DP = 140f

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
            listOf(HideAnchor.TOP_EDGE, HideAnchor.LEFT_EDGE, HideAnchor.RIGHT_EDGE)
        } else {
            listOf(HideAnchor.TOP_EDGE, HideAnchor.RIGHT_EDGE, HideAnchor.LEFT_EDGE)
        }
        return order.firstOrNull { it !in occupiedAnchors } ?: HideAnchor.TOP_EDGE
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

    fun computeKeyboardDodgeSideY(
        safeBoundsAboveKeyboard: ScreenBounds,
        fullHeight: Int,
        slotIndex: Int,
    ): Int {
        val groundY = safeBoundsAboveKeyboard.groundYFor(fullHeight)
        val upperY = safeBoundsAboveKeyboard.top +
            ((groundY - safeBoundsAboveKeyboard.top) * (if (slotIndex % 2 == 0) 0.12f else 0.32f)).roundToInt()
        return upperY.coerceIn(safeBoundsAboveKeyboard.top, groundY)
    }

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
