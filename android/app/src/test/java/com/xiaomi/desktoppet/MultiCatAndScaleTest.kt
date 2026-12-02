package com.xiaomi.desktoppet

import com.xiaomi.desktoppet.data.InMemoryPetKeyValueStore
import com.xiaomi.desktoppet.data.PetPreferencesRepository
import com.xiaomi.desktoppet.engine.EdgeHideController
import com.xiaomi.desktoppet.engine.ScreenBounds
import com.xiaomi.desktoppet.model.PetInstanceConfig
import com.xiaomi.desktoppet.model.PetState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MultiCatAndScaleTest {

    @Test
    fun legacySingleCatConfigAndStateMigrateOnlyToXiaomiWhileXiaohuiUsesDefaults() {
        val legacyState = PetState(hunger = 64, mood = 91, affection = 55, totalPats = 12, totalFeeds = 4)
        val store = InMemoryPetKeyValueStore(
            mapOf(
                PetPreferencesRepository.KEY_SCALE to 0.9f,
                PetPreferencesRepository.KEY_HAS_LAST_POS to true,
                PetPreferencesRepository.KEY_LAST_POS_X to 320,
                PetPreferencesRepository.KEY_LAST_POS_Y to 1400,
                PetPreferencesRepository.KEY_STATE_JSON to legacyState.toJson(),
                PetPreferencesRepository.KEY_BUBBLE_ENABLED to true,
            ),
        )
        val repo = PetPreferencesRepository(store)
        val cfg = repo.loadAppConfig(
            knownPetIds = listOf("xiaomi", "xiaohui"),
            defaultScalePercents = mapOf("xiaomi" to 72, "xiaohui" to 72),
        )

        val xiaomiCfg = cfg.petConfig("xiaomi")
        assertEquals(90, xiaomiCfg.scalePercent)
        assertEquals(320, xiaomiCfg.lastPosX)
        assertEquals(1400, xiaomiCfg.lastPosY)
        assertTrue(xiaomiCfg.visible)
        assertTrue(cfg.bubbleEnabled)

        val xiaohuiCfg = cfg.petConfig("xiaohui")
        assertEquals(72, xiaohuiCfg.scalePercent)
        assertNull(xiaohuiCfg.lastPosX)
        assertNull(xiaohuiCfg.lastPosY)
        assertTrue(xiaohuiCfg.visible)

        assertEquals(legacyState, repo.loadState("xiaomi"))
        assertEquals(PetState(), repo.loadState("xiaohui"))
    }

    @Test
    fun legacyPresetScalesMapToExactIntegerPercentagesAndClampOutOfRange() {
        assertEquals(50, PetInstanceConfig.legacyScaleToPercent(0.5f))
        assertEquals(72, PetInstanceConfig.legacyScaleToPercent(0.72f))
        assertEquals(90, PetInstanceConfig.legacyScaleToPercent(0.9f))
        assertEquals(110, PetInstanceConfig.legacyScaleToPercent(1.1f))
        assertEquals(0, PetInstanceConfig.legacyScaleToPercent(-0.4f))
        assertEquals(200, PetInstanceConfig.legacyScaleToPercent(2.8f))
    }

    @Test
    fun all201ScalePercentValuesRoundTripIndependentlyPerCat() {
        val store = InMemoryPetKeyValueStore()
        val repo = PetPreferencesRepository(store)

        for (pct in 0..200) {
            val partnerPct = 200 - pct
            val base = repo.loadAppConfig(listOf("xiaomi", "xiaohui"))
            val updated = base
                .withPet(base.petConfig("xiaomi").copy(scalePercent = pct))
                .withPet(base.petConfig("xiaohui").copy(scalePercent = partnerPct))
            repo.saveAppConfig(updated)

            val reloaded = repo.loadAppConfig(listOf("xiaomi", "xiaohui"))
            assertEquals("Failed round-trip for xiaomi pct=$pct", pct, reloaded.petConfig("xiaomi").scalePercent)
            assertEquals("Failed round-trip for xiaohui pct=$partnerPct", partnerPct, reloaded.petConfig("xiaohui").scalePercent)
        }
    }

    @Test
    fun zeroPercentPreservesVisiblePreferenceAndRespectsManualHiddenFlag() {
        val store = InMemoryPetKeyValueStore()
        val repo = PetPreferencesRepository(store)

        // Visible cat set to 0%: disappears effectively, preserves visible=true, restores when raised > 0
        var cfg = repo.loadAppConfig(listOf("xiaomi", "xiaohui"))
        cfg = cfg
            .withPet(cfg.petConfig("xiaomi").copy(visible = true, scalePercent = 0, lastPosX = 123, lastPosY = 456))
            .withPet(cfg.petConfig("xiaohui").copy(visible = false, scalePercent = 0))
        repo.saveAppConfig(cfg)

        val reloaded = repo.loadAppConfig(listOf("xiaomi", "xiaohui"))
        val xm = reloaded.petConfig("xiaomi")
        assertTrue(xm.visible)
        assertEquals(0, xm.scalePercent)
        assertFalse(xm.isEffectivelyVisible)
        assertEquals(123, xm.lastPosX)
        assertEquals(456, xm.lastPosY)

        val xh = reloaded.petConfig("xiaohui")
        assertFalse(xh.visible)
        assertEquals(0, xh.scalePercent)
        assertFalse(xh.isEffectivelyVisible)

        // Raising back to 75%: xiaomi becomes effectively visible, xiaohui stays hidden because visible==false!
        val raisedXm = xm.copy(scalePercent = 75)
        val raisedXh = xh.copy(scalePercent = 75)
        assertTrue(raisedXm.isEffectivelyVisible)
        assertFalse(raisedXh.isEffectivelyVisible)
    }

    @Test
    fun sizeMetricsSeparateSmallDrawSizeFromTouchWindowAndPreserveBottomCenter() {
        val m0 = EdgeHideController.computePetSizeMetrics(256, 256, 1.0f, 0, 2f)
        assertEquals(0, m0.drawWidthPx)
        assertEquals(0, m0.windowWidthPx)

        val m1 = EdgeHideController.computePetSizeMetrics(256, 256, 1.0f, 1, 2f)
        val m10 = EdgeHideController.computePetSizeMetrics(256, 256, 1.0f, 10, 2f)
        val m100 = EdgeHideController.computePetSizeMetrics(256, 256, 1.0f, 100, 2f)
        val m200 = EdgeHideController.computePetSizeMetrics(256, 256, 1.0f, 200, 2f)

        assertTrue("1% draw size (${m1.drawWidthPx}) < 10% (${m10.drawWidthPx})", m1.drawWidthPx < m10.drawWidthPx)
        assertTrue("10% draw size < 100%", m10.drawWidthPx < m100.drawWidthPx)
        assertEquals(m100.drawWidthPx * 2, m200.drawWidthPx)
        assertTrue("Small 1% keeps touchable window >= 48px", m1.windowWidthPx >= 48)

        // display_scale multiplies size proportionally
        val mWalk = EdgeHideController.computePetSizeMetrics(256, 256, 1.12f, 100, 2f)
        assertTrue(mWalk.drawWidthPx > m100.drawWidthPx)

        // Preserves bottom-center anchor on ground
        val bounds = ScreenBounds(0, 0, 1080, 2000)
        val (nx, ny) = EdgeHideController.preserveBottomCenterPosition(
            oldX = 400,
            oldY = 1800,
            oldWidth = 200,
            oldHeight = 200,
            newWidth = 300,
            newHeight = 300,
            bounds = bounds,
        )
        assertEquals(350, nx) // old center 500 - 150
        assertEquals(1700, ny) // old bottom 2000 - 300
    }
}
