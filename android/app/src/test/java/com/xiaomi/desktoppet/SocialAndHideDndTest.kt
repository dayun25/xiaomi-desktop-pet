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
        val coordinator = SocialCoordinator(nowMs = { nowMs }, rng = Random(42), hourProvider = { 14 })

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

        // Leader stops -> once follower reaches gap, stops cleanly and starts 20-45s cooldown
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
        assertTrue("Cooldown $cooldown should be in 120..240s", cooldown in 120_000L..240_000L)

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
        val spectatorBodyRight = approach.targetX + 200f * 0.82f
        val overlapPx = spectatorBodyRight - xiaomi.bodyLeftX
        assertTrue(
            "Spectator should sit closely beside fed cat with gentle overlap, got overlap=$overlapPx",
            overlapPx in 0f..(xiaomi.bodyWidthPx * 0.25f),
        )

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

    @Test
    fun feedingSpectateSupportsOccasionalStealLickWhilePrimaryEats() {
        var nowMs = 2_000L
        val coordinator = SocialCoordinator(
            nowMs = { nowMs },
            rng = Random(1),
            feedStealLickChance = 1.0f,
        )

        val xiaomi = CatSocialSnapshot(
            petId = "xiaomi", visible = true, scalePercent = 72, state = "feed",
            x = 600f, y = 1700f, widthPx = 200f, heightPx = 200f, groundY = 1700f,
        )
        val xiaohui = CatSocialSnapshot(
            petId = "xiaohui", visible = true, scalePercent = 72, state = "stand",
            x = 120f, y = 1700f, widthPx = 200f, heightPx = 200f, groundY = 1700f,
        )

        val startCmds = coordinator.onPetFed("xiaomi", listOf(xiaomi, xiaohui), lowDisturbanceMode = false)
        val approach = startCmds.filterIsInstance<SocialCommand.WalkTo>().single()

        // Arrive while xiaomi is still eating -> spectator does brief "feed" steal lick!
        nowMs = 3_500L
        val arrived = coordinator.tick(
            listOf(xiaomi, xiaohui.copy(x = approach.targetX)),
            lowDisturbanceMode = false,
        )
        val lickPose = arrived.filterIsInstance<SocialCommand.StopAndPose>().single()
        assertEquals("xiaohui", lickPose.petId)
        assertEquals("feed", lickPose.poseState)
        val watchingScene = coordinator.activeScene as SocialScene.FeedingSpectate
        assertTrue(watchingScene.didStealLick)

        // After brief lick window (~1.5s), spectator returns to watching stand pose
        nowMs = 5_100L
        val afterLick = coordinator.tick(
            listOf(xiaomi, xiaohui.copy(x = approach.targetX, state = "feed")),
            lowDisturbanceMode = false,
        )
        val standPose = afterLick.filterIsInstance<SocialCommand.StopAndPose>().single()
        assertEquals("stand", standPose.poseState)

        // After full watch duration, scene ends cleanly
        nowMs = 7_600L
        val done = coordinator.tick(
            listOf(xiaomi, xiaohui.copy(x = approach.targetX, state = "stand")),
            lowDisturbanceMode = false,
        )
        assertTrue(done.any { it is SocialCommand.CancelSocial && it.petId == "xiaohui" && it.resumeAutonomous })
        assertNull(coordinator.activeScene)
    }

    @Test
    fun nuzzleApproachesPlaysPatpatSpawnsHeartsAndCancelsOnDndOrDrag() {
        var nowMs = 5_000L
        val coordinator = SocialCoordinator(nowMs = { nowMs }, rng = Random(11), hourProvider = { 14 })

        fun cat(id: String, x: Float, state: String = "stand", dragging: Boolean = false, scale: Int = 72) =
            CatSocialSnapshot(
                petId = id, visible = true, scalePercent = scale, state = state,
                x = x, y = 1700f, widthPx = 160f, heightPx = 160f, groundY = 1700f,
                mood = 70, density = 1f, isDragging = dragging,
            )

        // Too far apart (> 220dp) -> must NOT start Nuzzle
        val tooFar = coordinator.tick(listOf(cat("xiaomi", 100f), cat("xiaohui", 500f)), lowDisturbanceMode = false)
        assertTrue(tooFar.isEmpty())
        assertNull(coordinator.activeScene)

        // Within 220dp on same ground band -> starts Nuzzle approach
        nowMs = 5_300L
        val started = coordinator.tick(listOf(cat("xiaomi", 300f), cat("xiaohui", 480f)), lowDisturbanceMode = false)
        val nuzzleScene = coordinator.activeScene as? SocialScene.Nuzzle
        assertNotNull("Expected Nuzzle scene when within 220dp", nuzzleScene)
        val walkCmd = started.filterIsInstance<SocialCommand.WalkTo>().single()
        assertEquals(nuzzleScene!!.approacherId, walkCmd.petId)

        // Upon reaching nose-to-nose stopX -> BOTH play patpat for 3.0s and spawn hearts!
        nowMs = 6_000L
        val arrived = coordinator.tick(
            listOf(cat("xiaomi", nuzzleScene.stopX), cat("xiaohui", 480f)),
            lowDisturbanceMode = false,
        )
        val poses = arrived.filterIsInstance<SocialCommand.StopAndPose>()
        assertEquals(2, poses.size)
        assertTrue(poses.all { it.poseState == "patpat" && it.durationSec == 4.5f })
        val hearts = arrived.filterIsInstance<SocialCommand.SpawnHearts>()
        assertEquals(2, hearts.size)
        assertEquals(setOf("xiaomi", "xiaohui"), hearts.map { it.petId }.toSet())

        // After 4.5s -> completes cleanly and enters 120..240s cooldown
        nowMs = 10_600L
        val finished = coordinator.tick(
            listOf(cat("xiaomi", nuzzleScene.stopX, "patpat"), cat("xiaohui", 480f, "patpat")),
            lowDisturbanceMode = false,
        )
        assertEquals(2, finished.filterIsInstance<SocialCommand.CancelSocial>().size)
        assertNull(coordinator.activeScene)
        val cooldown = coordinator.cooldownUntilMs - nowMs
        assertTrue("Cooldown $cooldown should be in 120..240s", cooldown in 120_000L..240_000L)

        // DND suppresses Nuzzle & immediately cancels active Nuzzle without spawning hearts
        nowMs = coordinator.cooldownUntilMs + 500L
        coordinator.tick(listOf(cat("xiaomi", 300f), cat("xiaohui", 480f)), lowDisturbanceMode = false)
        assertTrue(coordinator.activeScene is SocialScene.Nuzzle)
        val dndCancel = coordinator.tick(listOf(cat("xiaomi", 300f), cat("xiaohui", 480f)), lowDisturbanceMode = true)
        assertTrue(dndCancel.none { it is SocialCommand.SpawnHearts })
        assertEquals(2, dndCancel.filterIsInstance<SocialCommand.CancelSocial>().size)
        assertNull(coordinator.activeScene)
    }

    @Test
    fun groupNapWalksNextToSleeperCurlsUpFor20To35sAndCancelsOnZeroScaleOrWake() {
        var nowMs = 10_000L
        val coordinator = SocialCoordinator(nowMs = { nowMs }, rng = Random(23), hourProvider = { 14 })

        val sleeper = CatSocialSnapshot(
            petId = "xiaomi", visible = true, scalePercent = 72, state = "sleep",
            x = 620f, y = 1700f, widthPx = 200f, heightPx = 200f, groundY = 1700f,
        )
        val partner = CatSocialSnapshot(
            petId = "xiaohui", visible = true, scalePercent = 72, state = "stand",
            x = 120f, y = 1700f, widthPx = 200f, heightPx = 200f, groundY = 1700f,
        )

        val cmds = coordinator.onPetEnteredSleep("xiaomi", "sleep", listOf(sleeper, partner), lowDisturbanceMode = false)
        val scene = coordinator.activeScene as? SocialScene.GroupNap
        assertNotNull("Expected GroupNap when cat enters sleep", scene)
        assertTrue("Nap duration should be 90..180s", scene!!.napDurationMs in 90_000L..180_000L)
        val walk = cmds.filterIsInstance<SocialCommand.WalkTo>().single()
        assertEquals("xiaohui", walk.petId)
        val partnerBodyRight = walk.targetX + 200f * 0.82f
        val napOverlapPx = partnerBodyRight - sleeper.bodyLeftX
        assertTrue(
            "Partner should snuggle gently against sleeper body, got overlap=$napOverlapPx",
            napOverlapPx in 0f..(sleeper.bodyWidthPx * 0.30f),
        )

        // Partner arrives -> curls up into sleep together
        nowMs = 12_000L
        val curled = coordinator.tick(
            listOf(sleeper, partner.copy(x = walk.targetX)),
            lowDisturbanceMode = false,
        )
        val napPose = curled.filterIsInstance<SocialCommand.StopAndPose>().single()
        assertEquals("xiaohui", napPose.petId)
        assertEquals("sleep", napPose.poseState)
        val nappingScene = coordinator.activeScene as SocialScene.GroupNap
        assertEquals(SocialScene.GroupNapPhase.NAPPING, nappingScene.phase)

        // Still napping before end
        nowMs = nappingScene.napEndMs - 1000L
        assertTrue(coordinator.tick(listOf(sleeper, partner.copy(x = walk.targetX, state = "sleep")), false).isEmpty())

        // Finishes after napDurationMs -> enters 20..45s cooldown
        nowMs = nappingScene.napEndMs + 100L
        val woke = coordinator.tick(listOf(sleeper, partner.copy(x = walk.targetX, state = "sleep")), false)
        assertTrue(woke.any { it is SocialCommand.CancelSocial && it.petId == "xiaohui" })
        assertNull(coordinator.activeScene)
        val cooldown = coordinator.cooldownUntilMs - nowMs
        assertTrue("Cooldown $cooldown should be in 120..240s", cooldown in 120_000L..240_000L)

        // Also supports easter_sploot trigger and instant cancel on 0% scale
        nowMs = coordinator.cooldownUntilMs + 500L
        val splootSleeper = sleeper.copy(state = "easter_sploot")
        coordinator.onPetEnteredSleep("xiaomi", "easter_sploot", listOf(splootSleeper, partner), false)
        assertTrue(coordinator.activeScene is SocialScene.GroupNap)
        val cancelledZero = coordinator.tick(listOf(splootSleeper.copy(scalePercent = 0), partner), false)
        assertTrue(cancelledZero.any { it is SocialCommand.CancelSocial && it.petId == "xiaohui" })
        assertNull(coordinator.activeScene)
    }

    @Test
    fun jealousyTriggersAfterThreePatsIn8sAndTappingSulkerCheersItUpImmediately() {
        var nowMs = 1_000L
        val coordinator = SocialCoordinator(nowMs = { nowMs }, rng = Random(5))
        val cats = listOf(
            CatSocialSnapshot("xiaomi", true, 72, "stand", 200f, 1700f, 180f, 180f, 1700f),
            CatSocialSnapshot("xiaohui", true, 72, "stand", 680f, 1700f, 180f, 180f, 1700f),
        )

        // Pats spaced outside 8s window -> must NOT trigger
        assertTrue(coordinator.onPetPatted("xiaomi", cats, false, nowMsOverride = 1_000L).isEmpty())
        assertTrue(coordinator.onPetPatted("xiaomi", cats, false, nowMsOverride = 5_000L).isEmpty())
        assertTrue(coordinator.onPetPatted("xiaomi", cats, false, nowMsOverride = 10_000L).isEmpty())
        assertNull(coordinator.activeScene)

        // Third pat within 8s of the 5_000L & 10_000L pats -> triggers JEALOUSY!
        val triggered = coordinator.onPetPatted("xiaomi", cats, false, nowMsOverride = 12_000L)
        val jealousy = coordinator.activeScene as? SocialScene.Jealousy
        assertNotNull("Expected Jealousy after >=3 pats within 8.0s", jealousy)
        assertEquals("xiaohui", jealousy!!.sulkerId)
        assertEquals(2_500L, jealousy.endsAtMs - jealousy.startedAtMs)
        val sulkCmd = triggered.filterIsInstance<SocialCommand.StopAndPose>().single()
        assertEquals("xiaohui", sulkCmd.petId)
        assertEquals("sulk", sulkCmd.poseState)

        // Tapping the sulking cat immediately cheers it up!
        val cheered = coordinator.onPetPatted("xiaohui", cats, false, nowMsOverride = 12_800L)
        assertNull("Tapping sulker should clear Jealousy immediately", coordinator.activeScene)
        assertTrue(cheered.any { it is SocialCommand.CancelSocial && it.petId == "xiaohui" && !it.resumeAutonomous })
        assertTrue(cheered.any { it is SocialCommand.StopAndPose && it.petId == "xiaohui" && it.poseState == "patpat" })
        assertTrue(cheered.any { it is SocialCommand.SpawnHearts && it.petId == "xiaohui" })

        // If NOT tapped, sulk completes naturally after 2.5s
        assertTrue(coordinator.onPetPatted("xiaomi", cats, false, nowMsOverride = 20_000L).isEmpty())
        assertTrue(coordinator.onPetPatted("xiaomi", cats, false, nowMsOverride = 21_000L).isEmpty())
        coordinator.onPetPatted("xiaomi", cats, false, nowMsOverride = 22_000L)
        assertTrue(coordinator.activeScene is SocialScene.Jealousy)
        nowMs = 24_600L
        val ended = coordinator.tick(cats, lowDisturbanceMode = false)
        assertTrue(ended.any { it is SocialCommand.CancelSocial && it.petId == "xiaohui" && it.resumeAutonomous })
        assertNull(coordinator.activeScene)
    }

    @Test
    fun playChaseSprintsAtHighMoodFlipsAtEdgeFinishesInEasterPoseAndCancelsOnDrag() {
        var nowMs = 2_000L
        val coordinator = SocialCoordinator(nowMs = { nowMs }, rng = Random(31), hourProvider = { 14 })

        fun happyCat(id: String, x: Float, mood: Int = 88, dragging: Boolean = false, screenRight: Float = 1080f) =
            CatSocialSnapshot(
                petId = id, visible = true, scalePercent = 72, state = "stand",
                x = x, y = 1700f, widthPx = 180f, heightPx = 180f, groundY = 1700f,
                mood = mood, isDragging = dragging, screenLeft = 0f, screenRight = screenRight,
            )

        // Low mood -> does NOT start PlayChase (and > 220dp so no Nuzzle)
        assertTrue(coordinator.tick(listOf(happyCat("xiaomi", 120f, mood = 65), happyCat("xiaohui", 500f, mood = 88)), false).isEmpty())
        // Cramped screen (< 1.6x combined width, and > 220dp apart so no Nuzzle) -> does NOT start PlayChase
        nowMs = 2_500L
        assertTrue(
            coordinator.tick(
                listOf(happyCat("xiaomi", 10f, screenRight = 500f), happyCat("xiaohui", 300f, screenRight = 500f)),
                false,
            ).isEmpty(),
        )
        assertNull(coordinator.activeScene)

        // Both mood >= 80 with room -> starts PlayChase!
        nowMs = 3_000L
        val started = coordinator.tick(
            listOf(happyCat("xiaomi", 120f, mood = 85), happyCat("xiaohui", 460f, mood = 90)),
            lowDisturbanceMode = false,
        )
        val chase = coordinator.activeScene as? SocialScene.PlayChase
        assertNotNull("Expected PlayChase when both cats have mood >= 80", chase)
        val duration = chase!!.sprintEndMs - chase.startedAtMs
        assertTrue("Sprint duration $duration should be 4..6s", duration in 4_000L..6_000L)
        val sprintWalks = started.filterIsInstance<SocialCommand.WalkTo>()
        assertEquals(2, sprintWalks.size)
        assertTrue(sprintWalks.all { it.speedFactor == SocialCoordinator.PLAY_CHASE_SPEED_FACTOR })

        // Runner reaches edge mid-sprint -> flips direction playfully!
        nowMs = 4_000L
        val runnerAtEdge = if (chase.direction > 0) 900f else 0f
        val flipped = coordinator.tick(
            listOf(
                happyCat(chase.runnerId, runnerAtEdge),
                happyCat(chase.chaserId, 540f),
            ),
            lowDisturbanceMode = false,
        )
        val updatedChase = coordinator.activeScene as SocialScene.PlayChase
        assertEquals(-chase.direction, updatedChase.direction)
        assertEquals(2, flipped.filterIsInstance<SocialCommand.WalkTo>().size)

        // After sprintEndMs -> both finish in easter_sploot / easter_belly and enter 20..45s cooldown!
        nowMs = updatedChase.sprintEndMs + 100L
        val finished = coordinator.tick(
            listOf(happyCat("xiaomi", 360f), happyCat("xiaohui", 520f)),
            lowDisturbanceMode = false,
        )
        val finishPoses = finished.filterIsInstance<SocialCommand.StopAndPose>()
        assertEquals(2, finishPoses.size)
        assertTrue(finishPoses.all { it.poseState == "easter_sploot" || it.poseState == "easter_belly" })
        assertNull(coordinator.activeScene)
        val cooldown = coordinator.cooldownUntilMs - nowMs
        assertTrue("Cooldown $cooldown should be in 120..240s", cooldown in 120_000L..240_000L)

        // Dragging one cat cancels PlayChase immediately for both
        nowMs = coordinator.cooldownUntilMs + 500L
        coordinator.tick(listOf(happyCat("xiaomi", 120f), happyCat("xiaohui", 460f)), false)
        assertTrue(coordinator.activeScene is SocialScene.PlayChase)
        val dragCancel = coordinator.tick(
            listOf(happyCat("xiaomi", 120f, dragging = true), happyCat("xiaohui", 460f)),
            false,
        )
        assertEquals(2, dragCancel.filterIsInstance<SocialCommand.CancelSocial>().size)
        assertNull(coordinator.activeScene)
    }

    @Test
    fun peekPlayWalksNearHiddenEdgeTriggersPeekThenRecallsOutAndRespectsDndOrZeroScale() {
        var nowMs = 4_000L
        val coordinator = SocialCoordinator(nowMs = { nowMs }, rng = Random(17), hourProvider = { 14 })

        val hiddenLeft = CatSocialSnapshot(
            petId = "xiaomi", visible = true, scalePercent = 72, state = "stand",
            x = 0f, y = 1700f, widthPx = 96f, heightPx = 200f, groundY = 1700f,
            isHiddenAtEdge = true, hideAnchor = HideAnchor.LEFT_EDGE, hideStage = HideStage.HIDDEN,
        )
        val watcher = CatSocialSnapshot(
            petId = "xiaohui", visible = true, scalePercent = 72, state = "stand",
            x = 760f, y = 1700f, widthPx = 200f, heightPx = 200f, groundY = 1700f,
        )

        // 0% scale hidden cat -> must NOT trigger PeekPlay
        assertTrue(coordinator.tick(listOf(hiddenLeft.copy(scalePercent = 0), watcher), false).isEmpty())
        // DND -> must NOT trigger PeekPlay
        nowMs = 4_300L
        assertTrue(coordinator.tick(listOf(hiddenLeft, watcher), lowDisturbanceMode = true).isEmpty())

        // Normal visible hidden cat + idle partner -> watcher approaches edge!
        nowMs = 4_600L
        val started = coordinator.tick(listOf(hiddenLeft, watcher), lowDisturbanceMode = false)
        val scene = coordinator.activeScene as? SocialScene.PeekPlay
        assertNotNull("Expected PeekPlay scene", scene)
        val approachCmd = started.filterIsInstance<SocialCommand.WalkTo>().single()
        assertEquals("xiaohui", approachCmd.petId)
        assertEquals("walk_left", approachCmd.walkState)

        // Watcher arrives near left edge -> triggers PeekFromEdge on hidden cat!
        nowMs = 6_000L
        val peeking = coordinator.tick(
            listOf(hiddenLeft, watcher.copy(x = scene!!.watchX)),
            lowDisturbanceMode = false,
        )
        assertTrue(peeking.any { it is SocialCommand.StopAndPose && it.petId == "xiaohui" })
        assertTrue(peeking.any { it is SocialCommand.PeekFromEdge && it.petId == "xiaomi" })
        val peekScene = coordinator.activeScene as SocialScene.PeekPlay
        assertEquals(SocialScene.PeekPlayPhase.PEEKING, peekScene.phase)
        assertEquals(1_800L, peekScene.recallAtMs - nowMs)

        // After ~1.8s -> hidden cat playfully recalls out onto screen!
        nowMs = 7_900L
        val recalled = coordinator.tick(
            listOf(hiddenLeft.copy(hideStage = HideStage.PEEKING), watcher.copy(x = scene.watchX)),
            lowDisturbanceMode = false,
        )
        assertTrue(recalled.any { it is SocialCommand.RecallFromHide && it.petId == "xiaomi" })
        assertTrue(recalled.any { it is SocialCommand.CancelSocial && it.petId == "xiaohui" && it.resumeAutonomous })
        assertNull(coordinator.activeScene)
        val cooldown = coordinator.cooldownUntilMs - nowMs
        assertTrue("Cooldown $cooldown should be in 120..240s", cooldown in 120_000L..240_000L)
    }

    @Test
    fun edgeHideEasingPeekTiltAndEdgePeekRecommendedPoseMath() {
        // easeOutCubic
        assertEquals(0f, EdgeHideController.easeOutCubic(-0.2f), 0.0001f)
        assertEquals(0f, EdgeHideController.easeOutCubic(0f), 0.0001f)
        assertEquals(0.875f, EdgeHideController.easeOutCubic(0.5f), 0.0001f)
        assertEquals(1f, EdgeHideController.easeOutCubic(1f), 0.0001f)
        assertEquals(1f, EdgeHideController.easeOutCubic(1.5f), 0.0001f)

        // easeInOutCubic
        assertEquals(0f, EdgeHideController.easeInOutCubic(0f), 0.0001f)
        assertEquals(0.5f, EdgeHideController.easeInOutCubic(0.5f), 0.0001f)
        assertEquals(1f, EdgeHideController.easeInOutCubic(1f), 0.0001f)
        assertEquals(
            1f,
            EdgeHideController.easeInOutCubic(0.25f) + EdgeHideController.easeInOutCubic(0.75f),
            0.0001f,
        )

        // peekTiltDegrees: ±4.5f toward screen center
        assertEquals(0f, EdgeHideController.peekTiltDegrees(HideAnchor.LEFT_EDGE, 0f), 0.0001f)
        assertEquals(0f, EdgeHideController.peekTiltDegrees(HideAnchor.RIGHT_EDGE, 0f), 0.0001f)
        assertEquals(4.5f, EdgeHideController.peekTiltDegrees(HideAnchor.LEFT_EDGE, 1f), 0.0001f)
        assertEquals(-4.5f, EdgeHideController.peekTiltDegrees(HideAnchor.RIGHT_EDGE, 1f), 0.0001f)
        assertEquals(4.5f * 0.875f, EdgeHideController.peekTiltDegrees(HideAnchor.LEFT_EDGE, 0.5f), 0.001f)
        assertEquals(-4.5f * 0.875f, EdgeHideController.peekTiltDegrees(HideAnchor.RIGHT_EDGE, 0.5f), 0.001f)

        // Recommended poses for LEFT_EDGE / RIGHT_EDGE with and without edge_peek sprites
        val withPeeks = setOf("stand", "sleep", "edge_peek_left", "edge_peek_right")
        val withoutPeeks = setOf("stand", "sleep")
        assertEquals("edge_peek_right", EdgeHideController.recommendedPoseState(HideAnchor.LEFT_EDGE, withPeeks))
        assertEquals("edge_peek_left", EdgeHideController.recommendedPoseState(HideAnchor.RIGHT_EDGE, withPeeks))
        assertEquals("stand", EdgeHideController.recommendedPoseState(HideAnchor.LEFT_EDGE, withoutPeeks))
        assertEquals("stand", EdgeHideController.recommendedPoseState(HideAnchor.RIGHT_EDGE, withoutPeeks))
        assertEquals("sleep", EdgeHideController.recommendedPoseState(HideAnchor.BOTTOM_LEFT_CORNER, withPeeks))

        val safe = ScreenBounds(0, 80, 1080, 2200)
        val leftLayout = EdgeHideController.computeLayout(
            anchor = HideAnchor.LEFT_EDGE,
            stage = HideStage.PEEKING,
            fullWidth = 220,
            fullHeight = 220,
            currentY = 1000,
            safeBounds = safe,
            minExposedPx = 48,
            availableStates = withPeeks,
        )
        assertEquals("edge_peek_right", leftLayout.poseState)

        val rightLayout = EdgeHideController.computeLayout(
            anchor = HideAnchor.RIGHT_EDGE,
            stage = HideStage.PEEKING,
            fullWidth = 220,
            fullHeight = 220,
            currentY = 1000,
            safeBounds = safe,
            minExposedPx = 48,
            availableStates = withPeeks,
        )
        assertEquals("edge_peek_left", rightLayout.poseState)
    }
}
