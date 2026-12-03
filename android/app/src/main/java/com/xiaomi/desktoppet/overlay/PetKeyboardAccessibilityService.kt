package com.xiaomi.desktoppet.overlay

import android.accessibilityservice.AccessibilityService
import android.graphics.Rect
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityWindowInfo
import com.xiaomi.desktoppet.engine.KeyboardAvoidanceController
import com.xiaomi.desktoppet.engine.KeyboardSource
import com.xiaomi.desktoppet.engine.KeyboardState
import kotlin.math.roundToInt

/**
 * Ultra-minimal, privacy-first accessibility service used solely to detect whether
 * a soft keyboard (TYPE_INPUT_METHOD) window is visible and where its top edge sits,
 * so floating cats automatically dodge out of the keyboard while the user is typing.
 *
 * It NEVER reads any node text, passwords, notifications, or application view hierarchies.
 */
class PetKeyboardAccessibilityService : AccessibilityService() {

    private val tmpRect = Rect()

    override fun onServiceConnected() {
        super.onServiceConnected()
        PetKeyboardBus.setAccessibilityConnected(true)
        inspectKeyboardWindows()
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        val type = event?.eventType ?: return
        if (
            type == AccessibilityEvent.TYPE_WINDOWS_CHANGED ||
            type == AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED
        ) {
            inspectKeyboardWindows()
        }
    }

    override fun onInterrupt() {
        PetKeyboardBus.setAccessibilityConnected(false)
    }

    override fun onDestroy() {
        PetKeyboardBus.setAccessibilityConnected(false)
        super.onDestroy()
    }

    private fun inspectKeyboardWindows() {
        val allWindows = try {
            windows
        } catch (_: Exception) {
            null
        } ?: return

        val density = resources.displayMetrics.density.coerceAtLeast(1f)
        val minKeyboardHeightPx = (KeyboardAvoidanceController.MIN_KEYBOARD_HEIGHT_DP * density).roundToInt()

        var bestTop = Int.MAX_VALUE
        var bestHeight = 0
        var foundKeyboard = false

        for (window in allWindows) {
            if (window.type == AccessibilityWindowInfo.TYPE_INPUT_METHOD) {
                tmpRect.setEmpty()
                window.getBoundsInScreen(tmpRect)
                val h = tmpRect.height()
                if (h >= minKeyboardHeightPx && tmpRect.top > 0) {
                    foundKeyboard = true
                    if (tmpRect.top < bestTop) {
                        bestTop = tmpRect.top
                        bestHeight = h
                    }
                }
            }
        }

        if (foundKeyboard) {
            PetKeyboardBus.updateFromAccessibility(
                KeyboardState(
                    visible = true,
                    topPx = bestTop,
                    heightPx = bestHeight,
                    source = KeyboardSource.ACCESSIBILITY,
                ),
            )
        } else {
            PetKeyboardBus.updateFromAccessibility(
                KeyboardState(
                    visible = false,
                    topPx = 0,
                    heightPx = 0,
                    source = KeyboardSource.ACCESSIBILITY,
                ),
            )
        }
    }
}
