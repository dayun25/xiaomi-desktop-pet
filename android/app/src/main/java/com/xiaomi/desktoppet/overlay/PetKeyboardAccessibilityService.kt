package com.xiaomi.desktoppet.overlay

import android.accessibilityservice.AccessibilityService
import android.graphics.Rect
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityWindowInfo
import com.xiaomi.desktoppet.engine.ForegroundSceneClassifier
import com.xiaomi.desktoppet.engine.KeyboardAvoidanceController
import com.xiaomi.desktoppet.engine.KeyboardSource
import com.xiaomi.desktoppet.engine.KeyboardState
import kotlin.math.roundToInt

/**
 * Ultra-minimal, privacy-first accessibility service used solely to detect:
 * 1. Soft keyboard (TYPE_INPUT_METHOD) visibility and height -> smooth side-edge dodge above input bar.
 * 2. Focused operational Activity scenes (photo/video pickers, camera, QR scanner, payment,
 *    file chooser, immersive fullscreen) via Activity class name ONLY -> auto-hide until finished.
 *
 * It NEVER reads any node text, passwords, notifications, or application view content.
 */
class PetKeyboardAccessibilityService : AccessibilityService() {

    private val tmpRect = Rect()
    private var lastTrackedPackage: String = ""
    private var lastTrackedClass: String = ""

    override fun onServiceConnected() {
        super.onServiceConnected()
        PetKeyboardBus.setAccessibilityConnected(true)
        inspectWindows()
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        val ev = event ?: return
        val type = ev.eventType

        if (type == AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED) {
            val pkg = ev.packageName?.toString()
            val cls = ev.className?.toString()
            if (ForegroundSceneClassifier.isTrackableWindowEvent(pkg, cls)) {
                lastTrackedPackage = pkg.orEmpty()
                lastTrackedClass = cls.orEmpty()
                updateForegroundScene(isImmersiveFullscreen = detectImmersiveFullscreen())
            }
            inspectWindows()
        } else if (type == AccessibilityEvent.TYPE_WINDOWS_CHANGED) {
            inspectWindows()
        }
    }

    override fun onInterrupt() {
        PetKeyboardBus.setAccessibilityConnected(false)
    }

    override fun onDestroy() {
        PetKeyboardBus.setAccessibilityConnected(false)
        super.onDestroy()
    }

    private fun inspectWindows() {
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

        if (lastTrackedPackage.isNotEmpty() && lastTrackedClass.isNotEmpty()) {
            updateForegroundScene(isImmersiveFullscreen = detectImmersiveFullscreen(allWindows))
        }
    }

    private fun detectImmersiveFullscreen(existingWindows: List<AccessibilityWindowInfo>? = null): Boolean {
        val allWindows = existingWindows ?: try {
            windows
        } catch (_: Exception) {
            null
        } ?: return false
        if (allWindows.isEmpty()) return false

        val dm = resources.displayMetrics
        val screenW = dm.widthPixels
        val screenH = dm.heightPixels
        if (screenW <= 0 || screenH <= 0) return false

        var hasTopSystemBar = false
        var hasFullScreenApp = false
        val statusBarTolerance = (72f * dm.density).roundToInt()

        for (w in allWindows) {
            tmpRect.setEmpty()
            w.getBoundsInScreen(tmpRect)
            when (w.type) {
                AccessibilityWindowInfo.TYPE_SYSTEM -> {
                    if (tmpRect.top <= 4 && tmpRect.height() in 1..statusBarTolerance && tmpRect.width() >= screenW / 2) {
                        hasTopSystemBar = true
                    }
                }

                AccessibilityWindowInfo.TYPE_APPLICATION -> {
                    if (tmpRect.width() >= screenW - 4 && tmpRect.height() >= screenH - 4) {
                        hasFullScreenApp = true
                    }
                }
            }
        }
        return hasFullScreenApp && !hasTopSystemBar
    }

    private fun updateForegroundScene(isImmersiveFullscreen: Boolean) {
        val scene = ForegroundSceneClassifier.classify(
            packageName = lastTrackedPackage,
            className = lastTrackedClass,
            isImmersiveFullscreen = isImmersiveFullscreen,
        )
        PetKeyboardBus.updateSceneState(scene)
    }
}
