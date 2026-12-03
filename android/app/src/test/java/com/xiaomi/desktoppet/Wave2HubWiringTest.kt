package com.xiaomi.desktoppet

import com.xiaomi.desktoppet.data.InMemoryPetKeyValueStore
import com.xiaomi.desktoppet.data.PetPreferencesRepository
import com.xiaomi.desktoppet.engine.BehaviorScheduler
import com.xiaomi.desktoppet.engine.CompanionStats
import com.xiaomi.desktoppet.engine.DayPeriod
import com.xiaomi.desktoppet.engine.DualChaseMode
import com.xiaomi.desktoppet.engine.InteractionKind
import com.xiaomi.desktoppet.model.AppPetConfig
import com.xiaomi.desktoppet.model.PetConfig
import com.xiaomi.desktoppet.model.PetInstanceConfig
import com.xiaomi.desktoppet.model.PetState
import com.xiaomi.desktoppet.overlay.PetOverlayService
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.random.Random

class Wave2HubWiringTest {

    @Test
    fun legacyPrefsUpgradeLoadsNewFieldsWithSafeDefaults() {
        val legacyStore = InMemoryPetKeyValueStore(
            mapOf(
                PetPreferencesRepository.KEY_BUBBLE_ENABLED to true,
                PetPreferencesRepository.KEY_SCALE to 0.72f,
                PetPreferencesRepository.KEY_PETS_CONFIG_JSON to """{"xiaomi":{"visible":true,"scale_percent":85}}""",
            ),
        )
        val repo = PetPreferencesRepository(legacyStore)
        val cfg = repo.loadAppConfig(listOf("xiaomi", "xiaohui"))

        assertFalse("soundFxEnabled must default to false", cfg.soundFxEnabled)
        assertEquals(AppPetConfig.DEFAULT_DUAL_CHASE_MODE, cfg.dualChaseMode)
        assertEquals(DualChaseMode.CO_POUNCE, cfg.resolvedDualChaseMode())
        assertEquals("none", cfg.petConfig("xiaomi").accessoryId)
        assertEquals("none", cfg.petConfig("xiaohui").accessoryId)
        assertEquals(85, cfg.petConfig("xiaomi").scalePercent)

        val legacyView: PetConfig = repo.loadConfig()
        assertFalse(legacyView.soundFxEnabled)
        assertEquals("CO_POUNCE", legacyView.dualChaseMode)
    }

    @Test
    fun newConfigFieldsAndPerPetAccessoryRoundTripCleanly() {
        val store = InMemoryPetKeyValueStore()
        val repo = PetPreferencesRepository(store)

        val initial = repo.loadAppConfig(listOf("xiaomi", "xiaohui"))
        val updated = initial
            .copy(
                soundFxEnabled = true,
                dualChaseMode = "spectator",
            )
            .withPet(initial.petConfig("xiaomi").copy(accessoryId = "crown"))
            .withPet(initial.petConfig("xiaohui").copy(accessoryId = "bow"))
        repo.saveAppConfig(updated)

        val reloaded = repo.loadAppConfig(listOf("xiaomi", "xiaohui"))
        assertTrue(reloaded.soundFxEnabled)
        assertEquals("SPECTATOR", reloaded.dualChaseMode)
        assertEquals(DualChaseMode.SPECTATOR, reloaded.resolvedDualChaseMode())
        assertEquals("crown", reloaded.petConfig("xiaomi").accessoryId)
        assertEquals("bow", reloaded.petConfig("xiaohui").accessoryId)

        // Invalid accessory IDs and dual chase modes safely clamp back to defaults.
        val clamped = reloaded
            .copy(dualChaseMode = "INVALID_MODE")
            .withPet(reloaded.petConfig("xiaomi").copy(accessoryId = "nonexistent_hat"))
            .clamped()
        assertEquals("CO_POUNCE", clamped.dualChaseMode)
        assertEquals("none", clamped.petConfig("xiaomi").accessoryId)
    }

    @Test
    fun companionStatsPersistenceRecordInteractionAndDateRollover() {
        val store = InMemoryPetKeyValueStore()
        val repo = PetPreferencesRepository(store)

        val day1 = repo.loadCompanionStats(today = "2026-12-01")
        assertEquals(1, day1.companionDays(today = "2026-12-01"))
        assertEquals(0, day1.totalPats)

        repo.recordInteraction(InteractionKind.PAT, today = "2026-12-01")
        repo.recordInteraction(InteractionKind.FEED, today = "2026-12-01")
        val afterDay1 = repo.recordInteraction("catch", today = "2026-12-01")
        assertEquals(1, afterDay1.totalPats)
        assertEquals(1, afterDay1.totalFeeds)
        assertEquals(1, afterDay1.totalCatches)
        assertEquals(1, afterDay1.todayPats)
        assertEquals(1, afterDay1.todayFeeds)
        assertEquals(1, afterDay1.todayCatches)
        assertEquals(5, afterDay1.affinityScore())

        // Roll over to day 3: totals persist, today counts reset, companionDays == 3.
        val day3 = repo.recordInteraction(InteractionKind.PAT, today = "2026-12-03")
        assertEquals(3, day3.companionDays(today = "2026-12-03"))
        assertEquals(2, day3.totalPats)
        assertEquals(1, day3.totalFeeds)
        assertEquals(1, day3.totalCatches)
        assertEquals(1, day3.todayPats)
        assertEquals(0, day3.todayFeeds)
        assertEquals(0, day3.todayCatches)

        // AppPetConfig reads persisted companionStatsJson transparently.
        val appCfg = repo.loadAppConfig()
        val resolved: CompanionStats = appCfg.resolvedCompanionStats(today = "2026-12-03")
        assertEquals(2, resolved.totalPats)
        assertEquals(3, resolved.companionDays(today = "2026-12-03"))
    }

    @Test
    fun removePetDataCleansCustomPetConfigAndStateWithoutTouchingXiaomi() {
        val store = InMemoryPetKeyValueStore()
        val repo = PetPreferencesRepository(store)

        val cfg = repo.loadAppConfig(listOf("xiaomi", "custom_mimi"))
            .withPet(PetInstanceConfig(petId = "custom_mimi", scalePercent = 90, accessoryId = "bow"))
        repo.saveAppConfig(cfg)
        repo.saveState("custom_mimi", PetState(mood = 95, affection = 30))

        repo.removePetData("custom_mimi")

        val reloaded = repo.loadAppConfig(listOf("xiaomi"))
        assertFalse(reloaded.pets.containsKey("custom_mimi"))
        assertTrue(reloaded.pets.containsKey("xiaomi"))
        assertEquals(PetState(), repo.loadState("custom_mimi"))
    }

    @Test
    fun behaviorSchedulerAppliesDayPeriodAndLowBatteryContextWeights() {
        val states = listOf(
            "stand",
            "walk_left",
            "walk_right",
            "sleep",
            "sulk",
            "easter_sploot",
            "easter_belly",
            "easter_pillow",
        )
        val scheduler = BehaviorScheduler(availableStates = states, rng = Random(42))
        val petState = PetState(hunger = 80, mood = 85)

        val daytime = scheduler.candidateWeights("stand", petState, dayPeriod = DayPeriod.DAYTIME, lowBattery = false)
        val lateNight = scheduler.candidateWeights("stand", petState, dayPeriod = DayPeriod.LATE_NIGHT, lowBattery = false)
        val morning = scheduler.candidateWeights("stand", petState, dayPeriod = DayPeriod.MORNING, lowBattery = false)
        val lowBat = scheduler.candidateWeights("stand", petState, dayPeriod = DayPeriod.DAYTIME, lowBattery = true)

        assertTrue(
            "LATE_NIGHT should boost sleep weight",
            (lateNight["sleep"] ?: 0f) > (daytime["sleep"] ?: 0f) * 2.0f,
        )
        assertTrue(
            "LATE_NIGHT should reduce walking weight",
            (lateNight["walk_left"] ?: 0f) < (daytime["walk_left"] ?: 0f),
        )
        assertTrue(
            "MORNING should boost walking weight",
            (morning["walk_right"] ?: 0f) > (daytime["walk_right"] ?: 0f) * 1.2f,
        )
        assertTrue(
            "Low battery should boost sleep weight",
            (lowBat["sleep"] ?: 0f) > (daytime["sleep"] ?: 0f) * 1.5f,
        )
        assertTrue(
            "Low battery should introduce sulk tendency",
            (lowBat["sulk"] ?: 0f) > 0.1f,
        )
        assertTrue(
            "Low battery should reduce walking weight",
            (lowBat["walk_left"] ?: 0f) < (daytime["walk_left"] ?: 0f),
        )

        val sulkDur = scheduler.durationForState("sulk")
        assertTrue("sulk duration should stay short ($sulkDur)", sulkDur in 4.0f..8.0f)
    }

    @Test
    fun saveDualChaseModeUpdatesPreferenceIndependently() {
        val store = InMemoryPetKeyValueStore()
        val repo = PetPreferencesRepository(store)
        repo.saveDualChaseMode(DualChaseMode.SPECTATOR)
        assertEquals(DualChaseMode.SPECTATOR, repo.loadAppConfig().resolvedDualChaseMode())
        repo.saveDualChaseMode(DualChaseMode.CO_POUNCE)
        assertEquals(DualChaseMode.CO_POUNCE, repo.loadAppConfig().resolvedDualChaseMode())
    }

    @Test
    fun serviceActionConstantsAreDefinedAndDistinct() {
        val actions = setOf(
            PetOverlayService.ACTION_RELOAD_PETS,
            PetOverlayService.ACTION_SET_SOUND_FX,
            PetOverlayService.ACTION_SET_ACCESSORY,
            PetOverlayService.ACTION_START_TOUCH_CHASE,
        )
        assertEquals(4, actions.size)
        assertTrue(PetOverlayService.EXTRA_ACCESSORY_ID.isNotBlank())
    }
}
