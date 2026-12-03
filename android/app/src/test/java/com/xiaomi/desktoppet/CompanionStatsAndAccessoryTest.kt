package com.xiaomi.desktoppet

import com.xiaomi.desktoppet.engine.CompanionStats
import com.xiaomi.desktoppet.engine.CompanionStatsEngine
import com.xiaomi.desktoppet.engine.InteractionKind
import com.xiaomi.desktoppet.overlay.AccessoryPlacement
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CompanionStatsAndAccessoryTest {

    @Test
    fun companionStatsTracksDaysAffinityTiersAndDateRollover() {
        val s0 = CompanionStats()
        val s1 = s0.recordInteraction(InteractionKind.PAT, today = "2026-12-01")
        val s2 = s1.recordInteraction(InteractionKind.FEED, today = "2026-12-01")
        val s3 = s2.recordInteraction("catch", today = "2026-12-01")

        assertEquals("2026-12-01", s3.firstSeenDate)
        assertEquals("2026-12-01", s3.todayDate)
        assertEquals(1, s3.totalPats)
        assertEquals(1, s3.totalFeeds)
        assertEquals(1, s3.totalCatches)
        assertEquals(5, s3.affinityScore())
        assertEquals(1, s3.affinityTier().level)
        assertEquals("初次见面", s3.affinityTier().title)
        assertEquals(1, s3.companionDays("2026-12-01"))

        // Next day resets today_* counters and keeps total_* counters
        val s4 = s3.recordInteraction(InteractionKind.PAT, today = "2026-12-07")
        assertEquals("2026-12-01", s4.firstSeenDate)
        assertEquals("2026-12-07", s4.todayDate)
        assertEquals(2, s4.totalPats)
        assertEquals(1, s4.todayPats)
        assertEquals(0, s4.todayFeeds)
        assertEquals(0, s4.todayCatches)
        assertEquals(7, s4.companionDays("2026-12-07"))

        // Exact affinity tier boundaries aligned with desktop
        assertEquals(1, CompanionStatsEngine.tierForScore(0).level)
        assertEquals(1, CompanionStatsEngine.tierForScore(14).level)
        assertEquals(2, CompanionStatsEngine.tierForScore(15).level)
        assertEquals("熟络伙伴", CompanionStatsEngine.tierForScore(15).title)
        assertEquals(3, CompanionStatsEngine.tierForScore(50).level)
        assertEquals("粘人小跟班", CompanionStatsEngine.tierForScore(50).title)
        assertEquals(4, CompanionStatsEngine.tierForScore(120).level)
        assertEquals("贴心小棉袄", CompanionStatsEngine.tierForScore(120).title)
        assertEquals(5, CompanionStatsEngine.tierForScore(260).level)
        assertEquals("灵魂猫搭子", CompanionStatsEngine.tierForScore(260).title)
        assertNull(CompanionStats(totalPats = 260).nextAffinityTier())
    }

    @Test
    fun companionStatsJsonRoundTripAndMalformedFallback() {
        val original = CompanionStats(
            firstSeenDate = "2026-11-10",
            totalPats = 30,
            totalFeeds = 12,
            totalCatches = 7,
            todayDate = "2026-12-03",
            todayPats = 4,
            todayFeeds = 2,
            todayCatches = 1,
        )
        val json = original.toJson()
        val restored = CompanionStats.fromJson(json)
        assertEquals(original, restored)

        assertEquals(CompanionStats(), CompanionStats.fromJson("not-json"))
        assertEquals(CompanionStats(), CompanionStats.fromJson(null))
    }

    @Test
    fun accessoryCatalogUnlockLevelsMatchDesktop() {
        assertEquals(
            listOf("none", "bow", "sunglasses", "crown", "santa_hat"),
            CompanionStatsEngine.ACCESSORY_CATALOG.map { it.id },
        )
        assertEquals(listOf("none", "bow"), CompanionStatsEngine.unlockedAccessories(1).map { it.id })
        assertEquals(listOf("none", "bow"), CompanionStatsEngine.unlockedAccessories(2).map { it.id })
        assertEquals(
            listOf("none", "bow", "sunglasses"),
            CompanionStatsEngine.unlockedAccessories(3).map { it.id },
        )
        assertEquals(
            listOf("none", "bow", "sunglasses", "crown"),
            CompanionStatsEngine.unlockedAccessories(4).map { it.id },
        )
        assertEquals(
            listOf("none", "bow", "sunglasses", "crown", "santa_hat"),
            CompanionStatsEngine.unlockedAccessories(5).map { it.id },
        )
        assertTrue(CompanionStatsEngine.isAccessoryUnlocked("bow", 1))
        assertFalse(CompanionStatsEngine.isAccessoryUnlocked("sunglasses", 2))
        assertTrue(CompanionStatsEngine.isAccessoryUnlocked("sunglasses", 3))
        assertTrue(CompanionStatsEngine.isAccessoryUnlocked("crown", 4))
        assertTrue(CompanionStatsEngine.isAccessoryUnlocked("santa_hat", 5))
    }

    @Test
    fun accessoryPlacementSupportsAllowedPosesAndMirrorsHorizontalFacing() {
        val allowed = listOf("stand", "walk_left", "walk_right", "patpat", "beg", "feed", "groom", "sleep")
        for (state in allowed) {
            assertTrue("Expected visible for $state", AccessoryPlacement.isVisibleForState(state))
            assertNotNull(AccessoryPlacement.computeAnchor(10f, 20f, 210f, 220f, state, facingRight = true))
        }

        val hidden = listOf("drag", "fall", "sulk", "edge_peek_right", "easter_sploot", "")
        for (state in hidden) {
            assertFalse("Expected hidden for $state", AccessoryPlacement.isVisibleForState(state))
            assertNull(AccessoryPlacement.computeAnchor(10f, 20f, 210f, 220f, state, facingRight = true))
        }

        val rightAnchor = AccessoryPlacement.computeAnchor(20f, 10f, 220f, 210f, "walk_right", facingRight = true)!!
        val leftAnchor = AccessoryPlacement.computeAnchor(20f, 10f, 220f, 210f, "walk_left", facingRight = false)!!
        val centerX = 120f
        assertTrue(rightAnchor.headCx > centerX)
        assertTrue(leftAnchor.headCx < centerX)
        assertEquals(rightAnchor.headCx - centerX, centerX - leftAnchor.headCx, 1e-4f)
        assertEquals(rightAnchor.headCy, leftAnchor.headCy, 1e-4f)
        assertEquals(200f, rightAnchor.unit, 1e-4f)
    }
}
