package com.xiaomi.desktoppet.overlay

import android.os.Handler
import android.os.Looper
import com.xiaomi.desktoppet.engine.HideStage
import com.xiaomi.desktoppet.engine.PomodoroPhase
import com.xiaomi.desktoppet.model.AppPetConfig
import com.xiaomi.desktoppet.model.PetConfig
import com.xiaomi.desktoppet.model.PetInstanceConfig
import com.xiaomi.desktoppet.model.PetManifest
import com.xiaomi.desktoppet.model.PetState
import java.util.concurrent.CopyOnWriteArraySet

data class PetInstanceSnapshot(
    val petId: String,
    val petName: String,
    val iconAssetPath: String? = null,
    val currentState: String = "stand",
    val currentStateLabel: String = "发呆",
    val petState: PetState = PetState(),
    val instanceConfig: PetInstanceConfig = PetInstanceConfig(petId = petId),
    val attached: Boolean = false,
    val hideStage: HideStage = HideStage.NONE,
    val isSocialActive: Boolean = false,
)

data class PetRuntimeSnapshot(
    val running: Boolean = false,
    val primaryPetId: String = PetManifest.DEFAULT_PET_ID,
    val appConfig: AppPetConfig = AppPetConfig(),
    val pets: Map<String, PetInstanceSnapshot> = emptyMap(),
    val pomodoroPhase: PomodoroPhase = PomodoroPhase.IDLE,
    val pomodoroRemainingMin: Int = 0,
    val waterEnabled: Boolean = false,
) {
    private val primaryPet: PetInstanceSnapshot?
        get() = pets[primaryPetId] ?: pets.values.firstOrNull()

    val currentState: String
        get() = primaryPet?.currentState ?: "stand"

    val currentStateLabel: String
        get() = primaryPet?.currentStateLabel ?: "发呆"

    val petState: PetState
        get() = primaryPet?.petState ?: PetState()

    val config: PetConfig
        get() = appConfig.toLegacyPetConfig(primaryPetId)

    val lowDisturbanceMode: Boolean
        get() = appConfig.lowDisturbanceMode

    val touchInteractive: Boolean
        get() = appConfig.touchInteractive

    fun pet(petId: String): PetInstanceSnapshot? = pets[petId]
}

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
