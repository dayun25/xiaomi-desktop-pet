package com.xiaomi.desktoppet

import com.xiaomi.desktoppet.engine.PetSoundBackend
import com.xiaomi.desktoppet.engine.PetSoundController
import com.xiaomi.desktoppet.engine.PetSoundEvent
import com.xiaomi.desktoppet.engine.PetSoundPlayer
import com.xiaomi.desktoppet.engine.RingerModeProvider
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File

class PetSoundPlayerTest {

    @get:Rule
    val tempFolder = TemporaryFolder()

    private class FakeBackend : PetSoundBackend {
        val played = mutableListOf<Pair<PetSoundEvent, File?>>()
        var reloadCount = 0
        var released = false

        override fun play(event: PetSoundEvent, customFile: File?): Boolean {
            if (released) return false
            played.add(event to customFile)
            return true
        }

        override fun reloadCustomDir(customDir: File?) {
            reloadCount++
        }

        override fun release() {
            released = true
        }
    }

    @Test
    fun disabledByDefaultRespectsRingerModeCooldownCustomOverrideAndRelease() {
        val backend = FakeBackend()
        var ringerNormal = true
        var nowMs = 5_000L
        val customDir = tempFolder.newFolder("custom_sfx")
        val customPurr = File(customDir, "purr.wav").apply {
            writeBytes(ByteArray(64) { 1 })
        }

        val controller = PetSoundController(
            backend = backend,
            ringerModeProvider = object : RingerModeProvider {
                override fun isRingerNormal(): Boolean = ringerNormal
            },
            enabled = false,
            cooldownMs = 1_200L,
            customSfxDir = customDir,
            clockMs = { nowMs },
        )
        val player = PetSoundPlayer.forTesting(controller)

        // Default disabled -> silent
        assertFalse(player.enabled)
        assertFalse(player.play(PetSoundEvent.PURR))
        assertTrue(backend.played.isEmpty())

        // Enable -> plays custom override for purr, falls back to null (raw res) for meow_soft
        player.enabled = true
        assertTrue(player.play(PetSoundEvent.PURR))
        assertTrue(player.play("meow_soft"))
        assertEquals(2, backend.played.size)
        assertEquals(customPurr, backend.played[0].second)
        assertNull(backend.played[1].second)

        // Per-event 1.2s cooldown blocks repeat purr, allows bell_soft
        nowMs += 800L
        assertFalse(player.play(PetSoundEvent.PURR))
        assertTrue(player.play(PetSoundEvent.BELL_SOFT))

        // After >= 1.2s cooldown expires -> purr plays again
        nowMs += 450L
        assertTrue(player.play(PetSoundEvent.PURR))

        // Silent / vibrate ringer mode suppresses playback
        nowMs += 5_000L
        ringerNormal = false
        assertFalse(player.play(PetSoundEvent.CRUNCH))
        ringerNormal = true
        assertTrue(player.play(PetSoundEvent.CRUNCH))

        // Low disturbance suppresses playback
        nowMs += 5_000L
        player.lowDisturbance = true
        assertFalse(player.play(PetSoundEvent.PURR))
        player.lowDisturbance = false

        // Reload & release lifecycle
        player.reloadCustomSounds()
        assertEquals(1, backend.reloadCount)
        player.release()
        assertTrue(backend.released)
        nowMs += 5_000L
        assertFalse(player.play(PetSoundEvent.PURR))
    }

    @Test
    fun androidRawWavAssetsExistAndStayUnder120KbBudget() {
        val repoAssets = System.getProperty("xiaomi.repo.assets.dir")
        assertNotNull(repoAssets)
        val rawDir = File(File(repoAssets!!).parentFile, "android/app/src/main/res/raw")
        assertTrue("Expected raw dir at ${rawDir.absolutePath}", rawDir.isDirectory)

        var totalBytes = 0L
        for (event in PetSoundEvent.entries) {
            val wav = File(rawDir, "${event.key}.wav")
            assertTrue("Missing raw WAV: ${wav.name}", wav.isFile)
            assertTrue("Empty raw WAV: ${wav.name}", wav.length() > 44L)
            totalBytes += wav.length()
        }
        assertTrue("Total raw WAV bytes $totalBytes must be < 120 KB", totalBytes < 120L * 1024L)
    }
}
