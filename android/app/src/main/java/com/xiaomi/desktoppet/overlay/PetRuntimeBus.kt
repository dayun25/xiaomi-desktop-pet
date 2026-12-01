package com.xiaomi.desktoppet.overlay

import android.os.Handler
import android.os.Looper
import com.xiaomi.desktoppet.engine.PomodoroPhase
import com.xiaomi.desktoppet.model.PetConfig
import com.xiaomi.desktoppet.model.PetState
import java.util.concurrent.CopyOnWriteArraySet

data class PetRuntimeSnapshot(
    val running: Boolean = false,
    val currentState: String = "stand",
    val currentStateLabel: String = "发呆",
    val petState: PetState = PetState(),
    val config: PetConfig = PetConfig(),
    val pomodoroPhase: PomodoroPhase = PomodoroPhase.IDLE,
    val pomodoroRemainingMin: Int = 0,
    val waterEnabled: Boolean = false,
)

object PetRuntimeBus {
    private val mainHandler = Handler(Looper.getMainLooper())
    private val listeners = CopyOnWriteArraySet<(PetRuntimeSnapshot) -> Unit>()

    @Volatile
    var snapshot: PetRuntimeSnapshot = PetRuntimeSnapshot()
        private set

    fun publish(newSnapshot: PetRuntimeSnapshot) {
        snapshot = newSnapshot
        mainHandler.post {
            for (listener in listeners) {
                listener(newSnapshot)
            }
        }
    }

    fun subscribe(listener: (PetRuntimeSnapshot) -> Unit) {
        listeners.add(listener)
        listener(snapshot)
    }

    fun unsubscribe(listener: (PetRuntimeSnapshot) -> Unit) {
        listeners.remove(listener)
    }
}
