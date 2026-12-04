package com.xiaomi.desktoppet

import com.xiaomi.desktoppet.engine.CatSocialSnapshot
import com.xiaomi.desktoppet.engine.ScreenBounds
import com.xiaomi.desktoppet.engine.SocialCommand
import com.xiaomi.desktoppet.engine.SocialCoordinator
import com.xiaomi.desktoppet.engine.SocialScene
import com.xiaomi.desktoppet.model.DuoManifestParser
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.random.Random

class V130ContactAndDuoTest {

    private val richStates: Set<String> = SocialCoordinator.DEFAULT_AVAILABLE_STATES + setOf(
        "groom",
        "play_fight",
        "beg",
    )

    private fun cat(
        id: String,
        scalePercent: Int = 100,
        state: String = "stand",
        x: Float = 200f,
        widthPx: Float = 200f,
        heightPx: Float = 200f,
        groundY: Float = 1700f,
        mood: Int = 85,
        visible: Boolean = true,
        isDragging: Boolean = false,
        isHiddenAtEdge: Boolean = false,
        screenLeft: Float = 0f,
        screenRight: Float = 1080f,
        availableStates: Set<String> = richStates,
    ) = CatSocialSnapshot(
        petId = id,
        visible = visible,
        scalePercent = scalePercent,
        state = state,
        x = x,
        y = groundY,
        widthPx = widthPx,
        heightPx = heightPx,
        groundY = groundY,
        mood = mood,
        isDragging = isDragging,
        isHiddenAtEdge = isHiddenAtEdge,
        screenLeft = screenLeft,
        screenRight = screenRight,
        availableStates = availableStates,
    )

    @Test
    fun canTriggerDuoEasterEnforcesStrictRatioBoundsAndAverageScale() {
        assertTrue(SocialCoordinator.canTriggerDuoEaster(100, 100))
        assertTrue(SocialCoordinator.canTriggerDuoEaster(70, 60))
        assertTrue(SocialCoordinator.canTriggerDuoEaster(75, 100))
        assertTrue(SocialCoordinator.canTriggerDuoEaster(135, 100))

        assertFalse(SocialCoordinator.canTriggerDuoEaster(74, 100))
        assertFalse(SocialCoordinator.canTriggerDuoEaster(136, 100))
        assertFalse(SocialCoordinator.canTriggerDuoEaster(60, 160))
        assertFalse(SocialCoordinator.canTriggerDuoEaster(0, 100))
        assertFalse(SocialCoordinator.canTriggerDuoEaster(100, 0))
        assertFalse(SocialCoordinator.canTriggerDuoEaster(-10, 100))

        assertEquals(1.0f, SocialCoordinator.duoAverageScale(100, 100), 0.0001f)
        assertEquals(0.925f, SocialCoordinator.duoAverageScale(85, 100), 0.0001f)
        assertEquals(1.075f, SocialCoordinator.duoAverageScale(115, 100), 0.0001f)
    }

    @Test
    fun computeContactAlignedXHandlesMismatchedScales55Vs170AndEdgeFallback() {
        val baseWidth = 200f
        val smallW = baseWidth * 0.55f // 110px
        val largeW = baseWidth * 1.70f // 340px
        val overlapFrac = SocialCoordinator.NUZZLE_OVERLAP_FRAC // 0.12f
        val expectedOverlap = minOf(smallW, largeW) * overlapFrac // 13.2px

        // 55% mover approaching 170% anchor from the left
        val smallLeftX = SocialCoordinator.computeContactAlignedX(
            moverWidthPx = smallW,
            anchorX = 500f,
            anchorWidthPx = largeW,
            placeOnLeft = true,
            overlapFrac = overlapFrac,
            minX = 0f,
            maxX = 1080f,
        )
        assertNotNull(smallLeftX)
        assertEquals(500f - smallW + expectedOverlap, smallLeftX!!, 0.01f)
        assertTrue(smallLeftX >= 0f && smallLeftX + smallW <= 1080f)

        // 170% mover approaching 55% anchor from the left -> overlap still bounded by smaller 110px!
        val largeLeftX = SocialCoordinator.computeContactAlignedX(
            moverWidthPx = largeW,
            anchorX = 500f,
            anchorWidthPx = smallW,
            placeOnLeft = true,
            overlapFrac = overlapFrac,
            minX = 0f,
            maxX = 1080f,
        )
        assertNotNull(largeLeftX)
        assertEquals(500f - largeW + expectedOverlap, largeLeftX!!, 0.01f)
        assertTrue(largeLeftX >= 0f && largeLeftX + largeW <= 1080f)

        // 170% mover prefers left of anchor near left edge -> automatically falls back to right side
        val flippedRightX = SocialCoordinator.computeContactAlignedX(
            moverWidthPx = largeW,
            anchorX = 40f,
            anchorWidthPx = smallW,
            placeOnLeft = true,
            overlapFrac = overlapFrac,
            minX = 0f,
            maxX = 1080f,
        )
        assertNotNull(flippedRightX)
        assertEquals(40f + smallW - expectedOverlap, flippedRightX!!, 0.01f)
        assertTrue(flippedRightX + largeW <= 1080f)

        // Too cramped on both sides -> null (never clips off-screen)
        val noRoom = SocialCoordinator.computeContactAlignedX(
            moverWidthPx = largeW,
            anchorX = 100f,
            anchorWidthPx = smallW,
            placeOnLeft = true,
            overlapFrac = overlapFrac,
            minX = 0f,
            maxX = 360f,
        )
        assertNull(noRoom)
    }

    @Test
    fun plan1NuzzlePlayFightGroupNapAndFeedSpectateUseContactOverlapFacingFlipAndZOrderWithoutDuoEaster() {
        var nowMs = 1_000L
        val coordinator = SocialCoordinator(
            nowMs = { nowMs },
            rng = Random(9),
            feedStealLickChance = 0f,
            availableDuoScenes = setOf("duo_groom", "duo_wrestle", "duo_meal"),
            duoEasterProbability = 1.0f,
        )

        // 1) NUZZLE with mismatched scales (60% vs 160%) -> strictly Plan 1 (NO StartDuoEaster!)
        val smallCat = cat("xiaomi", scalePercent = 60, x = 360f, widthPx = 120f, mood = 70)
        val largeCat = cat("xiaohui", scalePercent = 160, x = 480f, widthPx = 320f, mood = 70)
        val nuzzleStart = coordinator.tick(listOf(smallCat, largeCat), lowDisturbanceMode = false)
        val nuzzleScene = coordinator.activeScene as? SocialScene.Nuzzle
        assertNotNull("Mismatched scales must stay on Plan 1 Nuzzle", nuzzleScene)
        assertTrue(nuzzleStart.none { it is SocialCommand.StartDuoEaster })

        // Arrive at contact-aligned stopX -> groomer plays "groom", partner plays "patpat", facing mirrored, Z-order front!
        nowMs = 2_000L
        val nuzzleArrive = coordinator.tick(
            listOf(smallCat.copy(x = nuzzleScene!!.stopX), largeCat),
            lowDisturbanceMode = false,
        )
        assertTrue(nuzzleArrive.none { it is SocialCommand.StartDuoEaster })
        val flips = nuzzleArrive.filterIsInstance<SocialCommand.SetFacingFlip>().associate { it.petId to it.flipHorizontal }
        assertEquals(2, flips.size)
        assertNotEquals("Cats should face opposite directions toward each other", flips["xiaomi"], flips["xiaohui"])
        assertTrue(nuzzleArrive.any { it is SocialCommand.BringToFront && it.petId == nuzzleScene.approacherId })
        assertTrue(nuzzleArrive.any { it is SocialCommand.StopAndPose && it.petId == "xiaomi" && it.poseState == "groom" })
        assertTrue(nuzzleArrive.any { it is SocialCommand.StopAndPose && it.petId == "xiaohui" && it.poseState == "groom" })
        assertEquals(2, nuzzleArrive.filterIsInstance<SocialCommand.SpawnHearts>().size)

        // Cancel clears facing flip for both cats!
        val cancelCmds = coordinator.cancelAll(applyCooldown = false)
        val clearedFlips = cancelCmds.filterIsInstance<SocialCommand.SetFacingFlip>()
        assertEquals(2, clearedFlips.size)
        assertTrue(clearedFlips.all { !it.flipHorizontal })

        // 2) PLAY_FIGHT with mismatched scales (60% vs 160%, high mood, >220dp apart so Nuzzle skipped)
        nowMs = 3_000L
        val fightA = cat("xiaomi", scalePercent = 60, x = 100f, widthPx = 120f, mood = 90)
        val fightB = cat("xiaohui", scalePercent = 160, x = 520f, widthPx = 320f, mood = 90)
        val fightStart = coordinator.tick(listOf(fightA, fightB), lowDisturbanceMode = false)
        assertTrue(fightStart.none { it is SocialCommand.StartDuoEaster })
        val fightScene = coordinator.activeScene as? SocialScene.PlayFight
        assertNotNull("Expected Plan 1 PlayFight for mismatched high-mood cats", fightScene)

        nowMs = 4_000L
        val fightArrive = coordinator.tick(
            listOf(fightA.copy(x = fightScene!!.stopX), fightB),
            lowDisturbanceMode = false,
        )
        assertTrue(fightArrive.none { it is SocialCommand.StartDuoEaster })
        val fightFlips = fightArrive.filterIsInstance<SocialCommand.SetFacingFlip>().associate { it.petId to it.flipHorizontal }
        assertNotEquals(fightFlips["xiaomi"], fightFlips["xiaohui"])
        assertEquals(2, fightArrive.filterIsInstance<SocialCommand.StopAndPose>().count { it.poseState == "play_fight" })
        val firstFront = fightArrive.filterIsInstance<SocialCommand.BringToFront>().single().petId

        // Next Z-order swap tick alternates BringToFront to the other cat!
        nowMs += SocialCoordinator.PLAY_FIGHT_Z_SWAP_MS + 10L
        val swapCmds = coordinator.tick(
            listOf(fightA.copy(x = fightScene.stopX, state = "play_fight"), fightB.copy(state = "play_fight")),
            lowDisturbanceMode = false,
        )
        val secondFront = swapCmds.filterIsInstance<SocialCommand.BringToFront>().single().petId
        assertNotEquals("PlayFight should alternate BringToFront between cats", firstFront, secondFront)
        coordinator.cancelAll(applyCooldown = false)

        // 3) GROUP_NAP places smaller cat snuggled in front of larger cat
        nowMs = 6_000L
        val bigSleeper = cat("xiaohui", scalePercent = 160, state = "sleep", x = 560f, widthPx = 320f)
        val tinyPartner = cat("xiaomi", scalePercent = 60, state = "stand", x = 440f, widthPx = 120f)
        val napStart = coordinator.onPetEnteredSleep("xiaohui", "sleep", listOf(bigSleeper, tinyPartner), false)
        val napScene = coordinator.activeScene as? SocialScene.GroupNap
        assertNotNull(napScene)
        val napCmds = if (napScene!!.phase == SocialScene.GroupNapPhase.NAPPING) {
            napStart
        } else {
            nowMs = 7_000L
            coordinator.tick(listOf(bigSleeper, tinyPartner.copy(x = napScene.stopX)), false)
        }
        assertTrue(napCmds.any { it is SocialCommand.BringToFront && it.petId == "xiaomi" })
        coordinator.cancelAll(applyCooldown = false)

        // 4) FEED_SPECTATE with mismatched scales -> Plan 1 shoulder-to-shoulder + face feeder + "beg"
        nowMs = 9_000L
        val fedBig = cat("xiaohui", scalePercent = 160, state = "feed", x = 560f, widthPx = 320f)
        val watcherSmall = cat("xiaomi", scalePercent = 60, state = "stand", x = 200f, widthPx = 120f)
        val feedStart = coordinator.onPetFed("xiaohui", listOf(fedBig, watcherSmall), false)
        assertTrue(feedStart.none { it is SocialCommand.StartDuoEaster })
        val feedScene = coordinator.activeScene as SocialScene.FeedingSpectate
        nowMs = 10_000L
        val feedArrive = coordinator.tick(listOf(fedBig, watcherSmall.copy(x = feedScene.stopX)), false)
        assertTrue(feedArrive.none { it is SocialCommand.StartDuoEaster })
        assertTrue(feedArrive.any { it is SocialCommand.SetFacingFlip && it.petId == "xiaomi" && !it.flipHorizontal })
        assertTrue(feedArrive.any { it is SocialCommand.StopAndPose && it.petId == "xiaomi" && it.poseState == "beg" })
        coordinator.cancelAll(applyCooldown = false)

        // 5) Manual duo trigger with mismatched scales -> falls back to Plan 1, never StartDuoEaster
        val manualFallback = coordinator.triggerManualDuoInteraction(
            snapshots = listOf(smallCat, largeCat),
            bounds = ScreenBounds(0, 0, 1080, 1920),
            density = 1f,
            nowMs = 12_000L,
        )
        assertTrue(manualFallback.none { it is SocialCommand.StartDuoEaster })
        assertTrue(coordinator.activeScene is SocialScene.Nuzzle || coordinator.activeScene is SocialScene.PlayFight)
    }

    @Test
    fun plan2DuoEasterTriggersAllThreeScenesWithinRatioAndEndsOnDndDragHideAndTimeout() {
        var nowMs = 2_000L
        val coordinator = SocialCoordinator(
            nowMs = { nowMs },
            rng = Random(3),
            cooldownMinMs = 0L,
            cooldownMaxMs = 0L,
            availableDuoScenes = setOf("duo_groom", "duo_wrestle", "duo_meal"),
            duoEasterProbability = 1.0f,
        )

        // 1) duo_groom via NUZZLE when scales are 90% vs 100% (ratio 0.90 in 0.85..1.15)
        val aGroom = cat("xiaomi", scalePercent = 90, x = 320f, widthPx = 180f, mood = 70)
        val bGroom = cat("xiaohui", scalePercent = 100, x = 480f, widthPx = 200f, mood = 70)
        val groomInit = coordinator.tick(listOf(aGroom, bGroom), false)
        val groomCmds = if (groomInit.any { it is SocialCommand.StartDuoEaster }) {
            groomInit
        } else {
            val nuzzle = coordinator.activeScene as SocialScene.Nuzzle
            nowMs += 500L
            coordinator.tick(listOf(aGroom.copy(x = nuzzle.stopX), bGroom), false)
        }
        val groomStart = groomCmds.filterIsInstance<SocialCommand.StartDuoEaster>().single()
        assertEquals("duo_groom", groomStart.sceneKey)
        assertEquals(0.95f, groomStart.avgScale, 0.001f)
        assertTrue(coordinator.activeScene is SocialScene.DuoEaster)

        // DND immediately emits EndDuoEaster("dnd")
        nowMs += 500L
        val dndEnd = coordinator.tick(listOf(aGroom, bGroom), lowDisturbanceMode = true)
        assertTrue(dndEnd.any { it is SocialCommand.EndDuoEaster && it.reason == "dnd" })
        assertNull(coordinator.activeScene)

        // 2) duo_wrestle via PLAY_CHASE/PLAY_FIGHT (high mood, >220dp apart, scales 100% vs 110%)
        nowMs += 500L
        val aWrestle = cat("xiaomi", scalePercent = 100, x = 100f, widthPx = 200f, mood = 92)
        val bWrestle = cat("xiaohui", scalePercent = 110, x = 560f, widthPx = 220f, mood = 95)
        val wrestleCmds = coordinator.tick(listOf(aWrestle, bWrestle), false)
        val wrestleStart = wrestleCmds.filterIsInstance<SocialCommand.StartDuoEaster>().single()
        assertEquals("duo_wrestle", wrestleStart.sceneKey)
        assertEquals(1.05f, wrestleStart.avgScale, 0.001f)

        // Dragging one cat immediately emits EndDuoEaster("drag")
        nowMs += 500L
        val dragEnd = coordinator.tick(listOf(aWrestle.copy(isDragging = true), bWrestle), false)
        assertTrue(dragEnd.any { it is SocialCommand.EndDuoEaster && it.reason == "drag" })
        assertNull(coordinator.activeScene)

        // 3) duo_meal via FEED_SPECTATE (probability = 1.0 * 0.6 = 0.6; use deterministic rng seed that rolls < 0.6)
        val mealCoordinator = SocialCoordinator(
            nowMs = { nowMs },
            rng = Random(1),
            cooldownMinMs = 0L,
            cooldownMaxMs = 0L,
            availableDuoScenes = setOf("duo_meal"),
            duoEasterProbability = 2.0f, // 2.0 * 0.6 -> coerced to 1.0 for deterministic test
        )
        val fedCat = cat("xiaomi", scalePercent = 100, state = "feed", x = 500f, widthPx = 200f)
        val hungryCat = cat("xiaohui", scalePercent = 95, state = "stand", x = 310f, widthPx = 190f)
        val mealInit = mealCoordinator.onPetFed("xiaomi", listOf(fedCat, hungryCat), false)
        val mealCmds = if (mealInit.any { it is SocialCommand.StartDuoEaster }) {
            mealInit
        } else {
            val sp = mealCoordinator.activeScene as SocialScene.FeedingSpectate
            nowMs += 500L
            mealCoordinator.tick(listOf(fedCat, hungryCat.copy(x = sp.stopX)), false)
        }
        val mealStart = mealCmds.filterIsInstance<SocialCommand.StartDuoEaster>().single()
        assertEquals("duo_meal", mealStart.sceneKey)

        // Hiding a cat immediately emits EndDuoEaster("hidden")
        nowMs += 500L
        val hideEnd = mealCoordinator.tick(listOf(fedCat.copy(visible = false), hungryCat), false)
        assertTrue(hideEnd.any { it is SocialCommand.EndDuoEaster && it.reason == "hidden" })
        assertNull(mealCoordinator.activeScene)

        // 4) Manual trigger with matching scales launches DuoEaster and completes cleanly on timeout
        nowMs += 500L
        val manualCmds = coordinator.triggerManualDuoInteraction(
            snapshots = listOf(aGroom, bGroom),
            bounds = ScreenBounds(0, 0, 1080, 1920),
            density = 1f,
            nowMs = nowMs,
        )
        assertEquals(1, manualCmds.filterIsInstance<SocialCommand.StartDuoEaster>().size)
        val duoScene = coordinator.activeScene as SocialScene.DuoEaster

        nowMs = duoScene.endsAtMs + 50L
        val timeoutEnd = coordinator.tick(listOf(aGroom, bGroom), false)
        assertTrue(timeoutEnd.any { it is SocialCommand.EndDuoEaster && it.reason == "timeout" })
        assertNull(coordinator.activeScene)
    }

    @Test
    fun duoManifestParserParsesValidManifestResolvesDuoPrefixAndHandlesMissingOrInvalid() {
        val validJson = """
            {
              "version": 1,
              "canvas_size": [384, 256],
              "min_scale_ratio": 0.85,
              "max_scale_ratio": 1.15,
              "scenes": {
                "duo_groom": {
                  "label": "互相舔毛",
                  "fps": 6,
                  "loop": true,
                  "display_scale": 1.05,
                  "frames": [
                    "duo_groom/duo_groom_0.png",
                    "duo/duo_groom/duo_groom_1.png",
                    "duo_groom/missing.png"
                  ]
                },
                "empty_scene": {
                  "label": "空场景",
                  "frames": ["duo_empty/none.png"]
                }
              }
            }
        """.trimIndent()

        val existing = setOf(
            "duo/duo_groom/duo_groom_0.png",
            "duo/duo_groom/duo_groom_1.png",
        )
        val parsed = DuoManifestParser.parse(validJson) { path -> path in existing }
        assertNotNull(parsed)
        assertEquals(1, parsed!!.version)
        assertEquals(384, parsed.canvasWidth)
        assertEquals(256, parsed.canvasHeight)
        assertEquals(0.85f, parsed.minScaleRatio, 0.0001f)
        assertEquals(1.15f, parsed.maxScaleRatio, 0.0001f)
        assertEquals(setOf("duo_groom"), parsed.availableSceneKeys)

        val groom = parsed.scene("duo_groom")!!
        assertEquals("互相舔毛", groom.label)
        assertEquals(6f, groom.fps, 0.001f)
        assertTrue(groom.loop)
        assertEquals(1.05f, groom.displayScale, 0.001f)
        assertEquals(
            listOf("duo/duo_groom/duo_groom_0.png", "duo/duo_groom/duo_groom_1.png"),
            groom.frames,
        )

        // Missing / empty / malformed / no-existing-frames all gracefully return null
        assertNull(DuoManifestParser.parse("") { true })
        assertNull(DuoManifestParser.parse("not valid json {") { true })
        assertNull(DuoManifestParser.parse("""{"version":1,"scenes":{}}""") { true })
        assertNull(DuoManifestParser.parse(validJson) { false })
    }

    @Test
    fun silhouetteContactAlignedXRemovesTransparentGapAndNotificationLabelsMatchUx() {
        val anchorX = 500f
        val width = 200f
        val leftX = SocialCoordinator.computeContactAlignedX(
            moverWidthPx = width,
            anchorX = anchorX,
            anchorWidthPx = width,
            placeOnLeft = true,
            overlapFrac = SocialCoordinator.PLAY_FIGHT_OVERLAP_FRAC,
            minX = 0f,
            maxX = 1080f,
            moverBodyLeftRatio = 0.16f,
            moverBodyRightRatio = 0.80f,
            anchorBodyLeftRatio = 0.16f,
            anchorBodyRightRatio = 0.80f,
        )!!
        val moverBodyRight = leftX + width * 0.80f
        val anchorBodyLeft = anchorX + width * 0.16f
        val expectedOverlap = (width * 0.64f) * SocialCoordinator.PLAY_FIGHT_OVERLAP_FRAC
        assertEquals(expectedOverlap, moverBodyRight - anchorBodyLeft, 0.5f)
        assertEquals("隐藏", com.xiaomi.desktoppet.overlay.PetOverlayService.notificationVisibilityActionLabel(true))
        assertEquals("显示", com.xiaomi.desktoppet.overlay.PetOverlayService.notificationVisibilityActionLabel(false))
        assertEquals("关闭互动", com.xiaomi.desktoppet.overlay.PetOverlayService.notificationInteractiveActionLabel(true))
        assertEquals("开启互动", com.xiaomi.desktoppet.overlay.PetOverlayService.notificationInteractiveActionLabel(false))
        assertEquals("🐾 关闭互动", com.xiaomi.desktoppet.overlay.PetOverlayService.mainPanelInteractiveButtonLabel(true))
        assertEquals("🐾 允许互动", com.xiaomi.desktoppet.overlay.PetOverlayService.mainPanelInteractiveButtonLabel(false))
    }

    @Test
    fun extremeRatioFallbackEmitsSharedBowlAndHideCommands() {
        // Extreme ratio (160% vs 50%) blocks duo_meal and emits ShowSharedBowl / HideSharedBowl
        val coord = SocialCoordinator(
            nowMs = { 1_000L },
            rng = Random(7),
            availableDuoScenes = setOf("duo_groom", "duo_wrestle", "duo_meal"),
        )
        val giant = cat(id = "xiaomi", scalePercent = 160, state = "feed", x = 300f, widthPx = 280f)
        val tiny = cat(id = "xiaohui", scalePercent = 50, state = "stand", x = 540f, widthPx = 100f)
        val cmds = coord.onPetFed("xiaomi", listOf(giant, tiny), lowDisturbanceMode = false)
        val watchCmds = if (cmds.any { it is SocialCommand.ShowSharedBowl }) {
            cmds
        } else {
            val walkTo = cmds.filterIsInstance<SocialCommand.WalkTo>().first()
            coord.tick(listOf(giant, tiny.copy(x = walkTo.targetX)), lowDisturbanceMode = false)
        }
        assertTrue(watchCmds.none { it is SocialCommand.StartDuoEaster })
        assertTrue(watchCmds.any { it is SocialCommand.ShowSharedBowl })
        val cancelCmds = coord.cancelAll()
        assertTrue(cancelCmds.any { it is SocialCommand.HideSharedBowl })

        // Verify Android 12+ safe pass-through alpha keeps non-overlapping cats crisp (~0.78)
        // while keeping combined overlapping opacity strictly < system max (0.80f)
        val singleAlpha = com.xiaomi.desktoppet.overlay.PetOverlayService.computeSafePassThroughAlpha(0.8f, false)
        val dualAlpha = com.xiaomi.desktoppet.overlay.PetOverlayService.computeSafePassThroughAlpha(0.8f, true)
        assertEquals(0.78f, singleAlpha, 0.001f)
        assertTrue(singleAlpha < 0.8f)
        val combinedDualOpacity = 1.0 - (1.0 - dualAlpha) * (1.0 - dualAlpha)
        assertTrue("Combined dual opacity $combinedDualOpacity must be < 0.80", combinedDualOpacity < 0.80)
        assertTrue(com.xiaomi.desktoppet.overlay.PetOverlayService.rectsOverlap(0, 0, 100, 100, 50, 50, 100, 100))
        assertFalse(com.xiaomi.desktoppet.overlay.PetOverlayService.rectsOverlap(0, 0, 100, 100, 100, 0, 100, 100))
        // Verify interaction FX catalog has all 4 styles unlocked
        assertEquals(4, com.xiaomi.desktoppet.engine.CompanionStatsEngine.INTERACTION_FX_CATALOG.size)
        assertEquals("sakura_petals", com.xiaomi.desktoppet.engine.CompanionStatsEngine.normalizeInteractionFx("sakura_petals"))
        assertEquals("pink_hearts", com.xiaomi.desktoppet.engine.CompanionStatsEngine.normalizeInteractionFx("unknown"))

        // Verify minute-scale dual-cat pacing, initial quiet period, and late-night quiet rules
        assertEquals(120_000L, SocialCoordinator.COOLDOWN_MIN_MS)
        assertEquals(240_000L, SocialCoordinator.COOLDOWN_MAX_MS)
        assertEquals(7_000L, SocialCoordinator.DUO_EASTER_DURATION_MS)
        assertEquals(90_000L, SocialCoordinator.GROUP_NAP_MIN_MS)
        val nightCoord = SocialCoordinator(nowMs = { 10_000L }, rng = Random(3), hourProvider = { 23 })
        assertTrue(nightCoord.isLateNight())
        nightCoord.armInitialQuietPeriod(10_000L)
        assertTrue(nightCoord.cooldownUntilMs in 55_000L..100_000L)
    }
}
