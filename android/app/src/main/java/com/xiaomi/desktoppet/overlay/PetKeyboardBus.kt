package com.xiaomi.desktoppet.overlay

import com.xiaomi.desktoppet.engine.ForegroundSceneMode
import com.xiaomi.desktoppet.engine.ForegroundSceneState
import com.xiaomi.desktoppet.engine.KeyboardSource
import com.xiaomi.desktoppet.engine.KeyboardState
import java.util.concurrent.CopyOnWriteArraySet

/**
 * In-process dual-channel soft keyboard & operational scene state bus.
 *
 * Keyboard priority:
 * 1. [KeyboardSource.ACCESSIBILITY] when [PetKeyboardAccessibilityService] is connected.
 * 2. [KeyboardSource.OVERLAY_PROBE] fallback when accessibility is disabled.
 *
 * Operational scene state ([ForegroundSceneState]):
 * Driven by [PetKeyboardAccessibilityService] so focused operational screens (photo/video picker,
 * camera, QR scanner, payment, file chooser, etc.) hide cats completely until finished.
 */
object PetKeyboardBus {

    private val lock = Any()
    private val listeners = CopyOnWriteArraySet<(KeyboardState) -> Unit>()
    private val sceneListeners = CopyOnWriteArraySet<(ForegroundSceneState) -> Unit>()

    @Volatile
    private var accessibilityConnected: Boolean = false

    private var accessibilityState: KeyboardState = KeyboardState()
    private var probeState: KeyboardState = KeyboardState()

    @Volatile
    var currentState: KeyboardState = KeyboardState()
        private set

    @Volatile
    var currentSceneState: ForegroundSceneState = ForegroundSceneState()
        private set

    fun isAccessibilityConnected(): Boolean = accessibilityConnected

    fun setAccessibilityConnected(connected: Boolean) {
        var nextKb: KeyboardState? = null
        var nextScene: ForegroundSceneState? = null
        synchronized(lock) {
            accessibilityConnected = connected
            if (!connected) {
                accessibilityState = KeyboardState()
                val resetScene = ForegroundSceneState(ForegroundSceneMode.NORMAL)
                if (currentSceneState != resetScene) {
                    currentSceneState = resetScene
                    nextScene = resetScene
                }
            }
            nextKb = recomputeKeyboardLocked()
        }
        nextKb?.let { dispatchKeyboard(it) }
        nextScene?.let { dispatchScene(it) }
    }

    fun updateFromAccessibility(state: KeyboardState) {
        val next = synchronized(lock) {
            accessibilityConnected = true
            accessibilityState = state.copy(source = KeyboardSource.ACCESSIBILITY)
            recomputeKeyboardLocked()
        }
        if (next != null) {
            dispatchKeyboard(next)
        }
    }

    fun updateFromOverlayProbe(state: KeyboardState) {
        val next = synchronized(lock) {
            probeState = state.copy(source = KeyboardSource.OVERLAY_PROBE)
            recomputeKeyboardLocked()
        }
        if (next != null) {
            dispatchKeyboard(next)
        }
    }

    fun updateSceneState(state: ForegroundSceneState) {
        val next = synchronized(lock) {
            if (state == currentSceneState) return@synchronized null
            currentSceneState = state
            state
        }
        if (next != null) {
            dispatchScene(next)
        }
    }

    fun subscribe(listener: (KeyboardState) -> Unit) {
        listeners.add(listener)
        listener(currentState)
    }

    fun unsubscribe(listener: (KeyboardState) -> Unit) {
        listeners.remove(listener)
    }

    fun subscribeScene(listener: (ForegroundSceneState) -> Unit) {
        sceneListeners.add(listener)
        listener(currentSceneState)
    }

    fun unsubscribeScene(listener: (ForegroundSceneState) -> Unit) {
        sceneListeners.remove(listener)
    }

    fun resetForTest() {
        synchronized(lock) {
            accessibilityConnected = false
            accessibilityState = KeyboardState()
            probeState = KeyboardState()
            currentState = KeyboardState()
            currentSceneState = ForegroundSceneState()
            listeners.clear()
            sceneListeners.clear()
        }
    }

    private fun recomputeKeyboardLocked(): KeyboardState? {
        val desired = if (accessibilityConnected) accessibilityState else probeState
        if (desired == currentState) return null
        currentState = desired
        return desired
    }

    private fun dispatchKeyboard(state: KeyboardState) {
        for (listener in listeners) {
            listener(state)
        }
    }

    private fun dispatchScene(state: ForegroundSceneState) {
        for (listener in sceneListeners) {
            listener(state)
        }
    }
}
