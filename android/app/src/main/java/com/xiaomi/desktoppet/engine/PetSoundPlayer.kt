package com.xiaomi.desktoppet.engine

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioManager
import android.media.SoundPool
import android.os.SystemClock
import com.xiaomi.desktoppet.R
import java.io.File
import java.util.concurrent.ConcurrentHashMap

enum class PetSoundEvent(val key: String) {
    PURR("purr"),
    MEOW_SOFT("meow_soft"),
    CRUNCH("crunch"),
    BELL_SOFT("bell_soft"),
    ;

    companion object {
        fun fromKey(raw: String?): PetSoundEvent? {
            if (raw.isNullOrBlank()) return null
            val cleaned = raw.trim().lowercase().removeSuffix(".wav")
            return entries.firstOrNull { it.key == cleaned }
        }
    }
}

interface PetSoundBackend {
    fun play(event: PetSoundEvent, customFile: File?): Boolean
    fun reloadCustomDir(customDir: File?)
    fun release()
}

interface RingerModeProvider {
    fun isRingerNormal(): Boolean
}

/**
 * Pure sound playback gating & cooldown controller shared by [PetSoundPlayer] and JVM unit tests.
 */
class PetSoundController(
    private val backend: PetSoundBackend,
    private val ringerModeProvider: RingerModeProvider,
    var enabled: Boolean = false,
    var lowDisturbance: Boolean = false,
    cooldownMs: Long = DEFAULT_COOLDOWN_MS,
    var customSfxDir: File? = null,
    private val clockMs: () -> Long = { SystemClock.elapsedRealtime() },
) {
    private val safeCooldownMs: Long = cooldownMs.coerceAtLeast(0L)
    private val lastPlayedMs = HashMap<PetSoundEvent, Long>()
    private var released = false

    fun resolveCustomFile(event: PetSoundEvent): File? {
        val dir = customSfxDir ?: return null
        val candidate = File(dir, "${event.key}.wav")
        return if (candidate.isFile && candidate.length() > 0L) candidate else null
    }

    fun isOnCooldown(event: PetSoundEvent, nowMs: Long = clockMs()): Boolean {
        if (safeCooldownMs <= 0L) return false
        val previous = lastPlayedMs[event] ?: return false
        return (nowMs - previous) < safeCooldownMs
    }

    fun play(event: PetSoundEvent, ignoreCooldown: Boolean = false): Boolean {
        if (released || !enabled || lowDisturbance) return false
        if (!ringerModeProvider.isRingerNormal()) return false

        val now = clockMs()
        if (!ignoreCooldown && isOnCooldown(event, now)) return false

        val played = try {
            backend.play(event, resolveCustomFile(event))
        } catch (_: Throwable) {
            false
        }
        if (played) {
            lastPlayedMs[event] = now
        }
        return played
    }

    fun play(eventName: String, ignoreCooldown: Boolean = false): Boolean {
        val event = PetSoundEvent.fromKey(eventName) ?: return false
        return play(event, ignoreCooldown = ignoreCooldown)
    }

    fun reloadCustomSounds() {
        if (released) return
        backend.reloadCustomDir(customSfxDir)
    }

    fun resetCooldowns() {
        lastPlayedMs.clear()
    }

    fun release() {
        if (released) return
        released = true
        lastPlayedMs.clear()
        backend.release()
    }

    companion object {
        const val DEFAULT_COOLDOWN_MS = 1_200L
    }
}

private class SoundPoolPetSoundBackend(
    context: Context,
    initialCustomDir: File?,
    private val volume: Float = 0.55f,
) : PetSoundBackend {

    private val appContext = context.applicationContext
    private val soundPool: SoundPool = SoundPool.Builder()
        .setMaxStreams(2)
        .setAudioAttributes(
            AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_ASSISTANCE_SONIFICATION)
                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                .build(),
        )
        .build()

    private val soundIds = ConcurrentHashMap<PetSoundEvent, Int>()
    private val loadedIds = ConcurrentHashMap.newKeySet<Int>()
    private val customSourcePath = ConcurrentHashMap<PetSoundEvent, String>()
    @Volatile
    private var released = false

    init {
        soundPool.setOnLoadCompleteListener { _, sampleId, status ->
            if (status == 0) {
                loadedIds.add(sampleId)
            }
        }
        preloadAll(initialCustomDir)
    }

    private fun rawResFor(event: PetSoundEvent): Int = when (event) {
        PetSoundEvent.PURR -> R.raw.purr
        PetSoundEvent.MEOW_SOFT -> R.raw.meow_soft
        PetSoundEvent.CRUNCH -> R.raw.crunch
        PetSoundEvent.BELL_SOFT -> R.raw.bell_soft
    }

    private fun loadEvent(event: PetSoundEvent, customFile: File?) {
        if (released) return
        val existing = soundIds.remove(event)
        if (existing != null && existing > 0) {
            loadedIds.remove(existing)
            runCatching { soundPool.unload(existing) }
        }
        val id = if (customFile != null && customFile.isFile && customFile.length() > 0L) {
            customSourcePath[event] = customFile.absolutePath
            runCatching { soundPool.load(customFile.absolutePath, 1) }.getOrDefault(0)
        } else {
            customSourcePath.remove(event)
            runCatching { soundPool.load(appContext, rawResFor(event), 1) }.getOrDefault(0)
        }
        if (id > 0) {
            soundIds[event] = id
        }
    }

    private fun preloadAll(customDir: File?) {
        for (event in PetSoundEvent.entries) {
            val file = customDir?.let { File(it, "${event.key}.wav") }
                ?.takeIf { it.isFile && it.length() > 0L }
            loadEvent(event, file)
        }
    }

    override fun play(event: PetSoundEvent, customFile: File?): Boolean {
        if (released) return false
        val desiredCustomPath = customFile?.absolutePath
        if (desiredCustomPath != customSourcePath[event]) {
            loadEvent(event, customFile)
        }
        val soundId = soundIds[event] ?: return false
        if (soundId <= 0 || !loadedIds.contains(soundId)) return false
        val streamId = runCatching {
            soundPool.play(soundId, volume, volume, 1, 0, 1.0f)
        }.getOrDefault(0)
        return streamId != 0
    }

    override fun reloadCustomDir(customDir: File?) {
        preloadAll(customDir)
    }

    override fun release() {
        if (released) return
        released = true
        soundIds.clear()
        loadedIds.clear()
        customSourcePath.clear()
        runCatching { soundPool.release() }
    }
}

/**
 * Android SoundPool-based gentle pet sound player.
 *
 * - Disabled by default ([enabled] = false).
 * - Automatically suppresses playback unless [AudioManager.getRingerMode] == [AudioManager.RINGER_MODE_NORMAL].
 * - Prefers user-recorded overrides under `filesDir/custom_sfx/<name>.wav`, falling back to `res/raw/`.
 * - Enforces a 1.2s per-event cooldown and exposes [release] for lifecycle cleanup.
 */
class PetSoundPlayer private constructor(
    private val controller: PetSoundController,
) {
    constructor(
        context: Context,
        enabled: Boolean = false,
        cooldownMs: Long = PetSoundController.DEFAULT_COOLDOWN_MS,
        customSfxDir: File = File(context.filesDir, CUSTOM_SFX_DIR_NAME),
        clockMs: () -> Long = { SystemClock.elapsedRealtime() },
    ) : this(
        PetSoundController(
            backend = SoundPoolPetSoundBackend(context, customSfxDir),
            ringerModeProvider = object : RingerModeProvider {
                private val audioManager =
                    context.applicationContext.getSystemService(Context.AUDIO_SERVICE) as? AudioManager

                override fun isRingerNormal(): Boolean {
                    val manager = audioManager ?: return false
                    return manager.ringerMode == AudioManager.RINGER_MODE_NORMAL
                }
            },
            enabled = enabled,
            cooldownMs = cooldownMs,
            customSfxDir = customSfxDir,
            clockMs = clockMs,
        ),
    )

    var enabled: Boolean
        get() = controller.enabled
        set(value) {
            controller.enabled = value
        }

    var lowDisturbance: Boolean
        get() = controller.lowDisturbance
        set(value) {
            controller.lowDisturbance = value
        }

    var customSfxDir: File?
        get() = controller.customSfxDir
        set(value) {
            controller.customSfxDir = value
        }

    fun play(event: PetSoundEvent, ignoreCooldown: Boolean = false): Boolean =
        controller.play(event, ignoreCooldown = ignoreCooldown)

    fun play(eventName: String, ignoreCooldown: Boolean = false): Boolean =
        controller.play(eventName, ignoreCooldown = ignoreCooldown)

    fun reloadCustomSounds() = controller.reloadCustomSounds()

    fun resetCooldowns() = controller.resetCooldowns()

    fun release() = controller.release()

    companion object {
        const val CUSTOM_SFX_DIR_NAME = "custom_sfx"

        internal fun forTesting(controller: PetSoundController): PetSoundPlayer =
            PetSoundPlayer(controller)
    }
}
