package com.xiaomi.desktoppet

import com.xiaomi.desktoppet.data.InMemoryPetKeyValueStore
import com.xiaomi.desktoppet.data.PetPreferencesRepository
import com.xiaomi.desktoppet.engine.CatSocialSnapshot
import com.xiaomi.desktoppet.engine.DndCatInput
import com.xiaomi.desktoppet.engine.DndSettleAction
import com.xiaomi.desktoppet.engine.EdgeHideController
import com.xiaomi.desktoppet.engine.HideStage
import com.xiaomi.desktoppet.engine.HideTapAction
import com.xiaomi.desktoppet.engine.ScreenBounds
import com.xiaomi.desktoppet.engine.SocialCommand
import com.xiaomi.desktoppet.engine.SocialCoordinator
import com.xiaomi.desktoppet.engine.SocialScene
import com.xiaomi.desktoppet.model.HideAnchor
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.random.Random

class SocialAndHideDndTest {

    @Test
    fun followWalkWorksInBothRolesEnforcesDelayGapCooldownAndInstantCancel() {
        var nowMs = 10_000L
        val coordinator = SocialCoordinator(nowMs = { nowMs }, rng = Random(42))

        fun cat(
            id: String,
            state: String,
            x: Float,
            walkStart: Long? = null,
            dragging: Boolean = false,
            scale: Int = 72,
        ) = CatSocialSnapshot(
            petId = id,
            visible = true,
            scalePercent = scale,
            state = state,
            x = x,
            y = 1700f,
            widthPx = 200f,
            heightPx = 200f,
            groundY = 1700f,
            isDragging = dragging,
            walkStartMs = walkStart,
            screenLeft = 0f,
            screenRight = 1080f,
        )

        // Leader walked only 0.5s (< 1.0s) -> must NOT start follow yet
        val tooEarly = coordinator.tick(
            listOf(
                cat("xiaomi", "walk_right", x = 500f, walkStart = 9_500L),
                cat("xiaohui", "stand", x = 160f),
            ),
            lowDisturbanceMode = false,
        )
        assertTrue(tooEarly.isEmpty())
        assertNull(coordinator.activeScene)

        // Advance past 1.0s walk & 250ms scan -> xiaohui starts following xiaomi right!
        nowMs = 10_600L
        val started = coordinator.tick(
            listOf(
                cat("xiaomi", "walk_right", x = 540f, walkStart = 9_500L),
                cat("xiaohui", "stand", x = 160f),
            ),
            lowDisturbanceMode = false,
        )
        assertTrue(coordinator.activeScene is SocialScene.FollowWalk)
        val walkCmd = started.filterIsInstance<SocialCommand.WalkTo>().single()
        assertEquals("xiaohui", walkCmd.petId)
        assertEquals("walk_right", walkCmd.walkState)
        assertTrue("Target should leave positive body gap behind leader", walkCmd.targetX < 540f)

        // Leader stops -> once follower reaches gap, stops cleanly and starts 45-90s cooldown
        nowMs = 12_000L
        val stopCmds = coordinator.tick(
            listOf(
                cat("xiaomi", "stand", x = 620f),
                cat("xiaohui", "walk_right", x = walkCmd.targetX + 80f),
            ),
            lowDisturbanceMode = false,
        )
        assertTrue(stopCmds.any { it is SocialCommand.StopAndPose && it.petId == "xiaohui" })
        assertNull(coordinator.activeScene)
        val cooldown = coordinator.cooldownUntilMs - nowMs
        assertTrue("Cooldown $cooldown should be in 45..90s", cooldown in 45_000L..90_000L)

        // During cooldown -> cannot start another follow walk
        nowMs += 10_000L
        val blockedByCooldown = coordinator.tick(
            listOf(
                cat("xiaohui", "walk_left", x = 520f, walkStart = nowMs - 2000L),
                cat("xiaomi", "stand", x = 800f),
            ),
            lowDisturbanceMode = false,
        )
        assertTrue(blockedByCooldown.isEmpty())

        // After cooldown -> role swap! xiaohui leads left, xiaomi follows left
        nowMs = coordinator.cooldownUntilMs + 500L
        val reverseStart = coordinator.tick(
            listOf(
                cat("xiaohui", "walk_left", x = 520f, walkStart = nowMs - 1500L),
                cat("xiaomi", "stand", x = 800f),
            ),
            lowDisturbanceMode = false,
        )
        val reverseCmd = reverseStart.filterIsInstance<SocialCommand.WalkTo>().single()
        assertEquals("xiaomi", reverseCmd.petId)
        assertEquals("walk_left", reverseCmd.walkState)

        // Instant cancel when leader turns around or is dragged or 0% or DND
        nowMs += 300L
        val cancelled = coordinator.tick(
            listOf(
                cat("xiaohui", "walk_right", x = 500f, walkStart = nowMs),
                cat("xiaomi", "walk_left", x = 760f),
            ),
            lowDisturbanceMode = false,
        )
        assertTrue(cancelled.any { it is SocialCommand.CancelSocial && it.petId == "xiaomi" })
        assertNull(coordinator.activeScene)
    }

    @Test
    fun feedingSpectateApproachesWatchesKeepsApproachOnRepeatAndYieldsOnInterrupt() {
        var nowMs = 1_000L
        val coordinator = SocialCoordinator(nowMs = { nowMs }, rng = Random(7))

        val xiaomi = CatSocialSnapshot(
            petId = "xiaomi", visible = true, scalePercent = 72, state = "feed",
            x = 600f, y = 1700f, widthPx = 200f, heightPx = 200f, groundY = 1700f,
            screenLeft = 0f, screenRight = 1080f,
        )
        val xiaohuiFar = CatSocialSnapshot(
            petId = "xiaohui", visible = true, scalePercent = 72, state = "stand",
            x = 100f, y = 1700f, widthPx = 200f, heightPx = 200f, groundY = 1700f,
            screenLeft = 0f, screenRight = 1080f,
        )

        val cmds = coordinator.onPetFed("xiaomi", listOf(xiaomi, xiaohuiFar), lowDisturbanceMode = false)
        val approach = cmds.filterIsInstance<SocialCommand.WalkTo>().single()
        assertEquals("xiaohui", approach.petId)
        assertEquals("walk_right", approach.walkState)
        assertTrue("Spectator stops outside fed cat body", approach.targetX + 200f * 0.82f < xiaomi.bodyLeftX)

        // Repeated feed while xiaohui is still approaching -> keeps current approach untouched!
        val repeatCmds = coordinator.onPetFed("xiaomi", listOf(xiaomi, xiaohuiFar.copy(x = 240f)), lowDisturbanceMode = false)
        assertTrue(repeatCmds.isEmpty())
        val scene = coordinator.activeScene as SocialScene.FeedingSpectate
        assertEquals(SocialScene.SpectatePhase.APPROACHING, scene.phase)
        assertEquals(approach.targetX, scene.stopX, 0.01f)

        // Arrives at stopX -> transitions to WATCHING for ~4s
        nowMs = 3_000L
        val arrived = coordinator.tick(
            listOf(xiaomi, xiaohuiFar.copy(x = approach.targetX)),
            lowDisturbanceMode = false,
        )
        assertTrue(arrived.any { it is SocialCommand.StopAndPose && it.petId == "xiaohui" })
        assertEquals(SocialScene.SpectatePhase.WATCHING, (coordinator.activeScene as SocialScene.FeedingSpectate).phase)

        // User taps/drags spectator -> immediately hands control to user (resumeAutonomous = false)
        val interrupt = coordinator.onUserInterrupt("xiaohui")
        val cancel = interrupt.filterIsInstance<SocialCommand.CancelSocial>().single()
        assertEquals("xiaohui", cancel.petId)
        assertFalse(cancel.resumeAutonomous)
        assertNull(coordinator.activeScene)

        // Insufficient space on a tiny screen -> abandons spectate cleanly
        val crampedFed = xiaomi.copy(x = 10f, screenLeft = 0f, screenRight = 240f)
        val crampedPartner = xiaohuiFar.copy(x = 20f, screenLeft = 0f, screenRight = 240f)
        val abandoned = coordinator.onPetFed("xiaomi", listOf(crampedFed, crampedPartner), lowDisturbanceMode = false)
        assertTrue(abandoned.isEmpty())
        assertNull(coordinator.activeScene)
    }

    @Test
    fun edgeAndCornerHideComputesClippedExposedBoundsPreservesAnchorsAndAvoidsStacking() {
        val portraitSafe = EdgeHideController.computeSafeBounds(
            screenLeft = 0, screenTop = 0, screenRight = 1080, screenBottom = 2400,
            insetLeft = 36, insetTop = 96, insetRight = 36, insetBottom = 120,
        )
        assertEquals(36, portraitSafe.left)
        assertEquals(96, portraitSafe.top)
        assertEquals(1044, portraitSafe.right)
        assertEquals(2280, portraitSafe.bottom)

        val leftHidden = EdgeHideController.computeLayout(
            anchor = HideAnchor.LEFT_EDGE,
            stage = HideStage.HIDDEN,
            fullWidth = 220,
            fullHeight = 220,
            currentY = 1200,
            safeBounds = portraitSafe,
            minExposedPx = 48,
        )
        assertEquals(portraitSafe.left, leftHidden.windowX)
        assertTrue("Exposed width should shrink for touch pass-through", leftHidden.windowWidth < 220)
        assertTrue("Left edge clipOffsetX should shift sprite left", leftHidden.clipOffsetX < 0f)

        val leftPeek = EdgeHideController.computeLayout(
            anchor = HideAnchor.LEFT_EDGE,
            stage = HideStage.PEEKING,
            fullWidth = 220,
            fullHeight = 220,
            currentY = 1200,
            safeBounds = portraitSafe,
            minExposedPx = 48,
        )
        assertTrue("Peeking exposes more width than hidden", leftPeek.windowWidth > leftHidden.windowWidth)

        // Tap-to-peek, tap-again-to-recall, and drag-inward-to-recall
        assertEquals(HideTapAction.PEEK, EdgeHideController.onTapExposed(HideStage.HIDDEN))
        assertEquals(HideTapAction.RECALL, EdgeHideController.onTapExposed(HideStage.PEEKING))
        assertTrue(EdgeHideController.shouldRecallOnDrag(HideAnchor.LEFT_EDGE, dragDeltaX = 80f, thresholdPx = 48f))
        assertFalse(EdgeHideController.shouldRecallOnDrag(HideAnchor.LEFT_EDGE, dragDeltaX = -80f, thresholdPx = 48f))
        assertTrue(EdgeHideController.shouldRecallOnDrag(HideAnchor.RIGHT_EDGE, dragDeltaX = -80f, thresholdPx = 48f))

        // Orientation change (landscape) preserves logical RIGHT_EDGE anchor
        val landscapeSafe = EdgeHideController.computeSafeBounds(
            screenLeft = 0, screenTop = 0, screenRight = 2400, screenBottom = 1080,
            insetLeft = 96, insetTop = 48, insetRight = 96, insetBottom = 72,
        )
        val rightLandscape = EdgeHideController.computeLayout(
            anchor = HideAnchor.RIGHT_EDGE,
            stage = HideStage.HIDDEN,
            fullWidth = 220,
            fullHeight = 220,
            currentY = 600,
            safeBounds = landscapeSafe,
            minExposedPx = 48,
        )
        assertEquals(landscapeSafe.right - rightLandscape.windowWidth, rightLandscape.windowX)
        assertEquals(0f, rightLandscape.clipOffsetX, 0.01f)

        // Multi-cat free corner avoidance: second cat never stacks on first cat's corner
        val first = EdgeHideController.chooseFreeAnchor(
            preferredAnchor = HideAnchor.BOTTOM_RIGHT_CORNER,
            x = 800f,
            fullWidth = 200,
            safeBounds = portraitSafe,
            occupiedAnchors = emptySet(),
            preferCorner = true,
        )
        val second = EdgeHideController.chooseFreeAnchor(
            preferredAnchor = HideAnchor.BOTTOM_RIGHT_CORNER,
            x = 800f,
            fullWidth = 200,
            safeBounds = portraitSafe,
            occupiedAnchors = setOf(first),
            preferCorner = true,
        )
        assertEquals(HideAnchor.BOTTOM_RIGHT_CORNER, first)
        assertNotEquals(first, second)
        assertEquals(HideAnchor.BOTTOM_LEFT_CORNER, second)
    }

    @Test
    fun dndModeSettlesVisibleCatsDefersDraggingSkipsZeroOrHiddenAndPersistsAcrossRestart() {
        val bounds = ScreenBounds(0, 80, 1080, 2200)
        val decisions = EdgeHideController.planDndSettle(
            cats = listOf(
                DndCatInput("xiaomi", visible = true, scalePercent = 72, isDragging = false, x = 750f, widthPx = 200),
                DndCatInput("xiaohui", visible = true, scalePercent = 72, isDragging = false, x = 720f, widthPx = 200),
                DndCatInput("dragged_cat", visible = true, scalePercent = 72, isDragging = true, x = 400f, widthPx = 200),
                DndCatInput("zero_cat", visible = true, scalePercent = 0, isDragging = false, x = 100f, widthPx = 200),
                DndCatInput("hidden_cat", visible = false, scalePercent = 80, isDragging = false, x = 100f, widthPx = 200),
            ),
            safeBounds = bounds,
        ).associateBy { it.petId }

        assertEquals(DndSettleAction.SETTLE_TO_ANCHOR, decisions.getValue("xiaomi").action)
        assertEquals(DndSettleAction.SETTLE_TO_ANCHOR, decisions.getValue("xiaohui").action)
        assertNotNull(decisions.getValue("xiaomi").anchor)
        assertNotNull(decisions.getValue("xiaohui").anchor)
        assertNotEquals(decisions.getValue("xiaomi").anchor, decisions.getValue("xiaohui").anchor)
        assertEquals(DndSettleAction.DEFER_UNTIL_DRAG_END, decisions.getValue("dragged_cat").action)
        assertEquals(DndSettleAction.SKIP_HIDDEN, decisions.getValue("zero_cat").action)
        assertEquals(DndSettleAction.SKIP_HIDDEN, decisions.getValue("hidden_cat").action)

        // DND pauses social matching and cancels active social scenes
        val coordinator = SocialCoordinator(nowMs = { 50_000L })
        val dndTick = coordinator.tick(
            listOf(
                CatSocialSnapshot(
                    "xiaomi", true, 72, "walk_right", 500f, 1700f, 200f, 200f, 1700f,
                    walkStartMs = 45_000L,
                ),
                CatSocialSnapshot(
                    "xiaohui", true, 72, "stand", 160f, 1700f, 200f, 200f, 1700f,
                ),
            ),
            lowDisturbanceMode = true,
        )
        assertTrue(dndTick.isEmpty())
        assertNull(coordinator.activeScene)

        // Persistence across restart preserves DND + hidden/0% preferences
        val store = InMemoryPetKeyValueStore()
        val repo = PetPreferencesRepository(store)
        val saved = repo.loadAppConfig(listOf("xiaomi", "xiaohui"))
            .copy(lowDisturbanceMode = true)
            .withPet(repo.loadAppConfig(listOf("xiaomi", "xiaohui")).petConfig("xiaohui").copy(visible = false, scalePercent = 0))
        repo.saveAppConfig(saved)

        val afterRestart = PetPreferencesRepository(store).loadAppConfig(listOf("xiaomi", "xiaohui"))
        assertTrue(afterRestart.lowDisturbanceMode)
        assertFalse(afterRestart.petConfig("xiaohui").visible)
        assertEquals(0, afterRestart.petConfig("xiaohui").scalePercent)
    }
}
