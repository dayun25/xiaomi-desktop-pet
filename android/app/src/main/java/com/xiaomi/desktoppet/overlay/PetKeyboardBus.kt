package com.xiaomi.desktoppet.overlay

import com.xiaomi.desktoppet.engine.KeyboardSource
import com.xiaomi.desktoppet.engine.KeyboardState
import java.util.concurrent.CopyOnWriteArraySet

/**
 * In-process dual-channel soft keyboard state bus.
 *
 * Priority:
 * 1. [KeyboardSource.ACCESSIBILITY] when [PetKeyboardAccessibilityService] is connected (100% accurate cross-app).
 * 2. [KeyboardSource.OVERLAY_PROBE] fallback when accessibility is disabled.
 */
object PetKeyboardBus {

    private val lock = Any()
    private val listeners = CopyOnWriteArraySet<(KeyboardState) -> Unit>()

    @Volatile
    private var accessibilityConnected: Boolean = false

    private var accessibilityState: KeyboardState = KeyboardState()
    private var probeState: KeyboardState = KeyboardState()

    @Volatile
    var currentState: KeyboardState = KeyboardState()
        private set

    fun isAccessibilityConnected(): Boolean = accessibilityConnected

    fun setAccessibilityConnected(connected: Boolean) {
        val next = synchronized(lock) {
            accessibilityConnected = connected
            if (!connected) {
                accessibilityState = KeyboardState()
            }
            recomputeLocked()
        }
        if (next != null) {
            dispatch(next)
        }
    }

    fun updateFromAccessibility(state: KeyboardState) {
        val next = synchronized(lock) {
            accessibilityConnected = true
            accessibilityState = state.copy(source = KeyboardSource.ACCESSIBILITY)
            recomputeLocked()
        }
        if (next != null) {
            dispatch(next)
        }
    }

    fun updateFromOverlayProbe(state: KeyboardState) {
        val next = synchronized(lock) {
            probeState = state.copy(source = KeyboardSource.OVERLAY_PROBE)
            recomputeLocked()
        }
        if (next != null) {
            dispatch(next)
        }
    }

    fun subscribe(listener: (KeyboardState) -> Unit) {
        listeners.add(listener)
        listener(currentState)
    }

    fun unsubscribe(listener: (KeyboardState) -> Unit) {
        listeners.remove(listener)
    }

    fun resetForTest() {
        synchronized(lock) {
            accessibilityConnected = false
            accessibilityState = KeyboardState()
            probeState = KeyboardState()
            currentState = KeyboardState()
            listeners.clear()
        }
    }

    private fun recomputeLocked(): KeyboardState? {
        val desired = if (accessibilityConnected) accessibilityState else probeState
        if (desired == currentState) return null
        currentState = desired
        return desired
    }

    private fun dispatch(state: KeyboardState) {
        for (listener in listeners) {
            listener(state)
        }
    }
}
