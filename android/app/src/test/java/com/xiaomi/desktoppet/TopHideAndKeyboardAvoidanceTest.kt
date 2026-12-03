package com.xiaomi.desktoppet

import com.xiaomi.desktoppet.data.InMemoryPetKeyValueStore
import com.xiaomi.desktoppet.data.PetPreferencesRepository
import com.xiaomi.desktoppet.engine.EdgeHideController
import com.xiaomi.desktoppet.engine.ForegroundSceneClassifier
import com.xiaomi.desktoppet.engine.ForegroundSceneMode
import com.xiaomi.desktoppet.engine.ForegroundSceneState
import com.xiaomi.desktoppet.engine.HideStage
import com.xiaomi.desktoppet.engine.KeyboardAvoidanceController
import com.xiaomi.desktoppet.engine.KeyboardSource
import com.xiaomi.desktoppet.engine.KeyboardState
import com.xiaomi.desktoppet.engine.ScreenBounds
import com.xiaomi.desktoppet.model.AppPetConfig
import com.xiaomi.desktoppet.model.HideAnchor
import com.xiaomi.desktoppet.model.PetInstanceConfig
import com.xiaomi.desktoppet.overlay.PetKeyboardBus
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TopHideAndKeyboardAvoidanceTest {

    private val portraitSafe = ScreenBounds(left = 36, top = 96, right = 1044, bottom = 2280)

    @Test
    fun dragDropNearTopSnapsToTopEdgeAndSupportsDualCatCoexistence() {
        // Drop near top middle -> TOP_EDGE
        val topSnap = EdgeHideController.detectSnapAnchorOnDrop(
            x = 420f,
            y = 118f,
            fullWidth = 220,
            fullHeight = 220,
            safeBounds = portraitSafe,
            edgeThresholdPx = 84f,
            occupiedAnchors = emptySet(),
        )
        assertEquals(HideAnchor.TOP_EDGE, topSnap)

        // Second cat also dragged to top edge -> still allowed side-by-side at TOP_EDGE
        val secondTopSnap = EdgeHideController.detectSnapAnchorOnDrop(
            x = 700f,
            y = 104f,
            fullWidth = 220,
            fullHeight = 220,
            safeBounds = portraitSafe,
            edgeThresholdPx = 84f,
            occupiedAnchors = setOf(HideAnchor.TOP_EDGE),
        )
        assertEquals(HideAnchor.TOP_EDGE, secondTopSnap)

        // Drop in middle of screen -> null (should fall normally)
        val midDrop = EdgeHideController.detectSnapAnchorOnDrop(
            x = 420f,
            y = 1000f,
            fullWidth = 220,
            fullHeight = 220,
            safeBounds = portraitSafe,
            edgeThresholdPx = 84f,
        )
        assertNull(midDrop)

        // Drop at bottom-left -> still BOTTOM_LEFT_CORNER
        val cornerSnap = EdgeHideController.detectSnapAnchorOnDrop(
            x = 40f,
            y = 2050f,
            fullWidth = 220,
            fullHeight = 220,
            safeBounds = portraitSafe,
            edgeThresholdPx = 84f,
        )
        assertEquals(HideAnchor.BOTTOM_LEFT_CORNER, cornerSnap)

        // Second cat dragged to the SAME right edge -> stays on RIGHT_EDGE (never kicked to LEFT_EDGE!)
        val sameSideRight = EdgeHideController.detectSnapAnchorOnDrop(
            x = portraitSafe.right - 220f,
            y = 1100f,
            fullWidth = 220,
            fullHeight = 220,
            safeBounds = portraitSafe,
            edgeThresholdPx = 84f,
            occupiedAnchors = setOf(HideAnchor.RIGHT_EDGE),
        )
        assertEquals(HideAnchor.RIGHT_EDGE, sameSideRight)

        // Second cat dragged to the SAME left edge -> stays on LEFT_EDGE
        val sameSideLeft = EdgeHideController.detectSnapAnchorOnDrop(
            x = portraitSafe.left.toFloat(),
            y = 900f,
            fullWidth = 220,
            fullHeight = 220,
            safeBounds = portraitSafe,
            edgeThresholdPx = 84f,
            occupiedAnchors = setOf(HideAnchor.LEFT_EDGE),
        )
        assertEquals(HideAnchor.LEFT_EDGE, sameSideLeft)

        // Vertical anti-overlap stacks second cat cleanly above/below first cat on the same edge
        val firstRange = 1000..1220
        val resolvedY = EdgeHideController.resolveNonOverlappingSideY(
            desiredY = 1050,
            fullHeight = 220,
            safeBounds = portraitSafe,
            occupiedVerticalRanges = listOf(firstRange),
            gapPx = 24,
        )
        assertTrue(
            "Resolved Y ($resolvedY..${resolvedY + 220}) must not overlap $firstRange with 24px gap",
            resolvedY + 220 <= firstRange.first - 24 || resolvedY >= firstRange.last + 24,
        )
    }

    @Test
    fun topEdgeLayoutClipsVerticallyRotates180AndRecallsOnDownwardDrag() {
        val hidden = EdgeHideController.computeLayout(
            anchor = HideAnchor.TOP_EDGE,
            stage = HideStage.HIDDEN,
            fullWidth = 220,
            fullHeight = 220,
            currentY = 120,
            safeBounds = portraitSafe,
            minExposedPx = 48,
            currentX = 410,
        )
        assertEquals(portraitSafe.top, hidden.windowY)
        assertEquals(410, hidden.windowX)
        assertEquals(220, hidden.windowWidth)
        assertTrue("Top hide shrinks window height to expose head", hidden.windowHeight in 48 until 220)
        assertTrue("Top hide clips sprite upward off status bar", hidden.clipOffsetY < 0f)
        assertEquals(0f, hidden.clipOffsetX, 0.01f)
        assertEquals(180f, hidden.baseRotationDegrees, 0.01f)

        val peeking = EdgeHideController.computeLayout(
            anchor = HideAnchor.TOP_EDGE,
            stage = HideStage.PEEKING,
            fullWidth = 220,
            fullHeight = 220,
            currentY = 120,
            safeBounds = portraitSafe,
            minExposedPx = 48,
            currentX = 410,
        )
        assertTrue("Peeking from top exposes more height", peeking.windowHeight > hidden.windowHeight)
        assertEquals(180f, peeking.baseRotationDegrees, 0.01f)

        // Dragging downward recalls from TOP_EDGE; upward or sideways alone does not
        assertTrue(
            EdgeHideController.shouldRecallOnDrag(
                anchor = HideAnchor.TOP_EDGE,
                dragDeltaX = 0f,
                dragDeltaY = 80f,
                thresholdPx = 48f,
            ),
        )
        assertFalse(
            EdgeHideController.shouldRecallOnDrag(
                anchor = HideAnchor.TOP_EDGE,
                dragDeltaX = 120f,
                dragDeltaY = 10f,
                thresholdPx = 48f,
            ),
        )
        assertFalse(
            EdgeHideController.shouldRecallOnDrag(
                anchor = HideAnchor.TOP_EDGE,
                dragDeltaX = 0f,
                dragDeltaY = -80f,
                thresholdPx = 48f,
            ),
        )

        val (rx, ry) = EdgeHideController.computeRecallPosition(
            anchor = HideAnchor.TOP_EDGE,
            fullWidth = 220,
            fullHeight = 220,
            safeBounds = portraitSafe,
            marginPx = 54,
            currentX = 410,
        )
        assertEquals(410, rx)
        assertEquals(portraitSafe.groundYFor(220), ry)
    }

    @Test
    fun keyboardAvoidanceClampsBoundsDetectsOverlapAndSelectsUpperAnchors() {
        val kbOpen = KeyboardState(
            visible = true,
            topPx = 1480,
            heightPx = 920,
            source = KeyboardSource.ACCESSIBILITY,
        )
        val aboveKb = KeyboardAvoidanceController.effectiveBoundsForKeyboard(
            baseSafeBounds = portraitSafe,
            keyboardState = kbOpen,
            screenBottomPx = 2400,
            minUsableHeightPx = 420,
            gapPx = 30,
        )
        assertEquals(portraitSafe.top, aboveKb.top)
        assertEquals(1450, aboveKb.bottom)

        // Hidden keyboard keeps full safe bounds
        val unchanged = KeyboardAvoidanceController.effectiveBoundsForKeyboard(
            baseSafeBounds = portraitSafe,
            keyboardState = KeyboardState(visible = false),
            screenBottomPx = 2400,
            minUsableHeightPx = 420,
            gapPx = 30,
        )
        assertEquals(portraitSafe, unchanged)

        // Overlap check: cat sitting on bottom floor overlaps keyboard; cat at TOP_EDGE does not
        assertTrue(
            KeyboardAvoidanceController.overlapsKeyboard(
                windowY = 2060,
                windowHeight = 220,
                keyboardTopPx = 1480,
                gapPx = 30,
            ),
        )
        assertFalse(
            KeyboardAvoidanceController.overlapsKeyboard(
                windowY = 96,
                windowHeight = 130,
                keyboardTopPx = 1480,
                gapPx = 30,
            ),
        )

        // Dodge anchors strictly use LEFT_EDGE / RIGHT_EDGE (never TOP_EDGE or bottom corners!)
        val firstAnchor = KeyboardAvoidanceController.chooseKeyboardDodgeAnchor(
            petX = 200f,
            fullWidth = 220,
            safeBoundsAboveKeyboard = aboveKb,
            occupiedAnchors = emptySet(),
        )
        assertEquals(HideAnchor.LEFT_EDGE, firstAnchor)

        val secondAnchor = KeyboardAvoidanceController.chooseKeyboardDodgeAnchor(
            petX = 760f,
            fullWidth = 220,
            safeBoundsAboveKeyboard = aboveKb,
            occupiedAnchors = setOf(firstAnchor),
        )
        assertEquals(HideAnchor.RIGHT_EDGE, secondAnchor)
        assertFalse(secondAnchor.isCorner)
        assertFalse(secondAnchor.isTopEdge)

        // Two cats assigned purely by each cat's own nearest side edge:
        // One left + one right -> LEFT_EDGE + RIGHT_EDGE
        val splitAssigned = KeyboardAvoidanceController.assignKeyboardSideAnchors(
            catsByX = listOf("xiaohui" to 780f, "xiaomi" to 240f),
            safeBoundsAboveKeyboard = aboveKb,
        )
        assertEquals(HideAnchor.LEFT_EDGE, splitAssigned["xiaomi"])
        assertEquals(HideAnchor.RIGHT_EDGE, splitAssigned["xiaohui"])

        // Both cats on the right half -> BOTH stay on RIGHT_EDGE (stacked vertically, never crossing!)
        val sameRightAssigned = KeyboardAvoidanceController.assignKeyboardSideAnchors(
            catsByX = listOf("xiaomi" to 700f, "xiaohui" to 860f),
            safeBoundsAboveKeyboard = aboveKb,
        )
        assertEquals(HideAnchor.RIGHT_EDGE, sameRightAssigned["xiaomi"])
        assertEquals(HideAnchor.RIGHT_EDGE, sameRightAssigned["xiaohui"])

        // Both cats on the left half -> BOTH stay on LEFT_EDGE
        val sameLeftAssigned = KeyboardAvoidanceController.assignKeyboardSideAnchors(
            catsByX = listOf("xiaomi" to 180f, "xiaohui" to 320f),
            safeBoundsAboveKeyboard = aboveKb,
        )
        assertEquals(HideAnchor.LEFT_EDGE, sameLeftAssigned["xiaomi"])
        assertEquals(HideAnchor.LEFT_EDGE, sameLeftAssigned["xiaohui"])

        // Side Y sits cleanly ABOVE the input bar (keyboardTopPx - inputBarClearance)
        val inputBarClearance = 204
        val dodgeSideY = KeyboardAvoidanceController.computeKeyboardDodgeSideY(
            safeBoundsAboveKeyboard = aboveKb,
            keyboardTopPx = 1480,
            fullHeight = 220,
            inputBarClearancePx = inputBarClearance,
            topAppBarClearancePx = 168,
            slotIndex = 0,
        )
        assertTrue(
            "Dodged side Y ($dodgeSideY) must stay above keyboard + input bar",
            dodgeSideY + 220 <= 1480 - inputBarClearance,
        )
        assertTrue("Dodged side Y stays below top app bar", dodgeSideY >= portraitSafe.top + 168)

        // Post-keyboard linger keeps cats peacefully on the edges (>= 5s, staggered)
        val linger0 = KeyboardAvoidanceController.computePostKeyboardLingerMs(0)
        val linger1 = KeyboardAvoidanceController.computePostKeyboardLingerMs(1)
        assertTrue(linger0 >= 5_000L)
        assertTrue(linger1 > linger0)
    }

    @Test
    fun dedicatedEdgePeekSpritesStayVisibleOnBothLeftAndRightWalls() {
        val fullBounds = ScreenBounds(left = 0, top = 96, right = 1080, bottom = 2280)
        val states = setOf("stand", "edge_peek_right", "edge_peek_left")

        // Left wall: edge_peek_right opaque pixels live in x = [0 .. 0.35 * fullW]
        val leftLayout = EdgeHideController.computeLayout(
            anchor = HideAnchor.LEFT_EDGE,
            stage = HideStage.HIDDEN,
            fullWidth = 256,
            fullHeight = 256,
            currentY = 1000,
            safeBounds = fullBounds,
            minExposedPx = 48,
            availableStates = states,
        )
        assertEquals("edge_peek_right", leftLayout.poseState)
        assertEquals(0, leftLayout.windowX)
        val leftHeadTipScreenX = leftLayout.clipOffsetX + 88f
        assertTrue(
            "Left peeking cat head ($leftHeadTipScreenX) must be clearly visible inside [0..${leftLayout.windowWidth}]",
            leftHeadTipScreenX > 40f && leftHeadTipScreenX <= leftLayout.windowWidth.toFloat(),
        )

        // Right wall: edge_peek_left opaque pixels live in x = [0.65 * fullW .. fullW] = [166..256]
        val rightLayout = EdgeHideController.computeLayout(
            anchor = HideAnchor.RIGHT_EDGE,
            stage = HideStage.HIDDEN,
            fullWidth = 256,
            fullHeight = 256,
            currentY = 1000,
            safeBounds = fullBounds,
            minExposedPx = 48,
            availableStates = states,
        )
        assertEquals("edge_peek_left", rightLayout.poseState)
        assertEquals(1080 - rightLayout.windowWidth, rightLayout.windowX)
        val rightHeadTipLocalX = rightLayout.clipOffsetX + 166f
        val rightTorsoLocalX = rightLayout.clipOffsetX + 256f
        assertTrue(
            "Right peeking cat head ($rightHeadTipLocalX) must be inside [0..${rightLayout.windowWidth}]",
            rightHeadTipLocalX >= 0f && rightHeadTipLocalX < rightLayout.windowWidth - 40f,
        )
        assertTrue(
            "Right peeking cat torso ($rightTorsoLocalX) must sit flush at right edge (${rightLayout.windowWidth})",
            rightTorsoLocalX >= rightLayout.windowWidth.toFloat(),
        )
    }

    @Test
    fun dedicatedEdgePeekPreservesBothEarsAndZeroWallGapUnderTilt() {
        val fullBounds = ScreenBounds(left = 0, top = 96, right = 1080, bottom = 2280)
        val states = setOf("stand", "edge_peek_right", "edge_peek_left")
        val fullW = 256
        val fullH = 256

        // 1. HIDDEN tuck shift must never slice XiaoMi's innermost ear back (x=244/256 on right, 11/256 on left)
        val leftHidden = EdgeHideController.computeLayout(
            anchor = HideAnchor.LEFT_EDGE,
            stage = HideStage.HIDDEN,
            fullWidth = fullW,
            fullHeight = fullH,
            currentY = 1000,
            safeBounds = fullBounds,
            minExposedPx = 48,
            availableStates = states,
        )
        val rightHidden = EdgeHideController.computeLayout(
            anchor = HideAnchor.RIGHT_EDGE,
            stage = HideStage.HIDDEN,
            fullWidth = fullW,
            fullHeight = fullH,
            currentY = 1000,
            safeBounds = fullBounds,
            minExposedPx = 48,
            availableStates = states,
        )
        assertTrue(
            "Left hidden inner ear (x=11) must stay strictly inside [0..${leftHidden.windowWidth}]",
            leftHidden.clipOffsetX + 11f >= 0f,
        )
        assertTrue(
            "Right hidden inner ear (x=244) must stay strictly inside [0..${rightHidden.windowWidth}]",
            rightHidden.clipOffsetX + 244f <= rightHidden.windowWidth.toFloat(),
        )

        // 2. PEEKING rotates around wall-top pivot (0f or 1f, 0.3125f): zero ear clip AND zero wall gap
        val leftPeek = EdgeHideController.computeLayout(
            anchor = HideAnchor.LEFT_EDGE,
            stage = HideStage.PEEKING,
            fullWidth = fullW,
            fullHeight = fullH,
            currentY = 1000,
            safeBounds = fullBounds,
            minExposedPx = 48,
            availableStates = states,
        )
        val rightPeek = EdgeHideController.computeLayout(
            anchor = HideAnchor.RIGHT_EDGE,
            stage = HideStage.PEEKING,
            fullWidth = fullW,
            fullHeight = fullH,
            currentY = 1000,
            safeBounds = fullBounds,
            minExposedPx = 48,
            availableStates = states,
        )
        assertEquals(0f, leftPeek.pivotFractionX, 0.0001f)
        assertEquals(EdgeHideController.DEDICATED_EDGE_PIVOT_Y_FRACTION, leftPeek.pivotFractionY, 0.0001f)
        assertEquals(1f, rightPeek.pivotFractionX, 0.0001f)
        assertEquals(EdgeHideController.DEDICATED_EDGE_PIVOT_Y_FRACTION, rightPeek.pivotFractionY, 0.0001f)

        fun rotatePoint(x: Float, y: Float, px: Float, py: Float, deg: Float): Pair<Float, Float> {
            val rad = Math.toRadians(deg.toDouble())
            val c = kotlin.math.cos(rad).toFloat()
            val s = kotlin.math.sin(rad).toFloat()
            val dx = x - px
            val dy = y - py
            return (px + dx * c - dy * s) to (py + dx * s + dy * c)
        }

        // Right edge tilted -4.5°: upper wall paw (x=255, y=80..255) stays flush at right edge, ear tip (236, 80) stays inside window
        val rPivotX = rightPeek.clipOffsetX + fullW * rightPeek.pivotFractionX
        val rPivotY = fullH * rightPeek.pivotFractionY
        val rTilt = EdgeHideController.peekTiltDegrees(HideAnchor.RIGHT_EDGE, 1f)
        val (rEarX, rEarY) = rotatePoint(rightPeek.clipOffsetX + 236f, 80f, rPivotX, rPivotY, rTilt)
        assertTrue("Right tilted ear tip ($rEarX, $rEarY) stays inside window", rEarX in 0f..rightPeek.windowWidth.toFloat() && rEarY in 0f..fullH.toFloat())
        val (rTopWallX, _) = rotatePoint(rightPeek.clipOffsetX + 255f, 80f, rPivotX, rPivotY, rTilt)
        val (rBotWallX, _) = rotatePoint(rightPeek.clipOffsetX + 255f, 255f, rPivotX, rPivotY, rTilt)
        assertTrue("Right top wall paw ($rTopWallX) stays flush at wall (${rightPeek.windowWidth})", rTopWallX >= rightPeek.windowWidth - 1.5f)
        assertTrue("Right bottom wall body ($rBotWallX) stays flush at wall (${rightPeek.windowWidth})", rBotWallX >= rightPeek.windowWidth - 1.5f)

        // Left edge tilted +4.5°: upper wall paw (x=0, y=80..255) stays flush at left edge, ear tip (20, 80) stays inside window
        val lPivotX = leftPeek.clipOffsetX + fullW * leftPeek.pivotFractionX
        val lPivotY = fullH * leftPeek.pivotFractionY
        val lTilt = EdgeHideController.peekTiltDegrees(HideAnchor.LEFT_EDGE, 1f)
        val (lEarX, lEarY) = rotatePoint(leftPeek.clipOffsetX + 20f, 80f, lPivotX, lPivotY, lTilt)
        assertTrue("Left tilted ear tip ($lEarX, $lEarY) stays inside window", lEarX in 0f..leftPeek.windowWidth.toFloat() && lEarY in 0f..fullH.toFloat())
        val (lTopWallX, _) = rotatePoint(leftPeek.clipOffsetX + 0f, 80f, lPivotX, lPivotY, lTilt)
        val (lBotWallX, _) = rotatePoint(leftPeek.clipOffsetX + 0f, 255f, lPivotX, lPivotY, lTilt)
        assertTrue("Left top wall paw ($lTopWallX) stays flush at wall (0)", lTopWallX <= 1.5f)
        assertTrue("Left bottom wall body ($lBotWallX) stays flush at wall (0)", lBotWallX <= 1.5f)
    }

    @Test
    fun operationalSceneClassifierHidesPhotoPickersCameraPaymentAndPreservesChat() {
        // WeChat photo picker (Image #2) & preview / camera / scan / wallet -> HIDE_COMPLETELY
        assertEquals(
            ForegroundSceneMode.HIDE_COMPLETELY,
            ForegroundSceneClassifier.classify("com.tencent.mm", "com.tencent.mm.plugin.gallery.ui.AlbumPreviewUI").mode,
        )
        assertEquals(
            ForegroundSceneMode.HIDE_COMPLETELY,
            ForegroundSceneClassifier.classify("com.tencent.mm", "com.tencent.mm.plugin.gallery.ui.ImagePreviewUI").mode,
        )
        assertEquals(
            ForegroundSceneMode.HIDE_COMPLETELY,
            ForegroundSceneClassifier.classify("com.tencent.mm", "com.tencent.mm.plugin.mmsight.ui.SightCaptureUI").mode,
        )
        assertEquals(
            ForegroundSceneMode.HIDE_COMPLETELY,
            ForegroundSceneClassifier.classify("com.tencent.mm", "com.tencent.mm.plugin.scanner.ui.BaseScanUI").mode,
        )
        assertEquals(
            ForegroundSceneMode.HIDE_COMPLETELY,
            ForegroundSceneClassifier.classify("com.tencent.mm", "com.tencent.mm.plugin.wallet_core.ui.WalletPayUI").mode,
        )
        // Android system photo picker & gallery -> HIDE_COMPLETELY
        assertEquals(
            ForegroundSceneMode.HIDE_COMPLETELY,
            ForegroundSceneClassifier.classify(
                "com.google.android.providers.media.module",
                "com.android.providers.media.photopicker.PhotoPickerActivity",
            ).mode,
        )
        assertEquals(
            ForegroundSceneMode.HIDE_COMPLETELY,
            ForegroundSceneClassifier.classify("com.miui.gallery", "com.miui.gallery.activity.HomePageActivity").mode,
        )
        // Immersive fullscreen video/game -> HIDE_COMPLETELY
        assertEquals(
            ForegroundSceneMode.HIDE_COMPLETELY,
            ForegroundSceneClassifier.classify("tv.danmaku.bili", "tv.danmaku.bili.MainActivityV2", isImmersiveFullscreen = true).mode,
        )
        // Normal WeChat chat & home launcher -> NORMAL
        assertEquals(
            ForegroundSceneMode.NORMAL,
            ForegroundSceneClassifier.classify("com.tencent.mm", "com.tencent.mm.ui.LauncherUI").mode,
        )
        assertEquals(
            ForegroundSceneMode.NORMAL,
            ForegroundSceneClassifier.classify("com.miui.home", "com.miui.home.launcher.Launcher").mode,
        )
        // Transient overlays / own app ignored by trackable filter
        assertFalse(ForegroundSceneClassifier.isTrackableWindowEvent("com.xiaomi.desktoppet", "com.xiaomi.desktoppet.ui.MainActivity"))
        assertFalse(ForegroundSceneClassifier.isTrackableWindowEvent("com.tencent.mm", "android.widget.Toast"))
        assertTrue(ForegroundSceneClassifier.isTrackableWindowEvent("com.tencent.mm", "com.tencent.mm.plugin.gallery.ui.AlbumPreviewUI"))

        // Bus resets scene state back to NORMAL if accessibility disconnects
        PetKeyboardBus.resetForTest()
        PetKeyboardBus.setAccessibilityConnected(true)
        PetKeyboardBus.updateSceneState(ForegroundSceneState(ForegroundSceneMode.HIDE_COMPLETELY, "com.tencent.mm", "AlbumPreviewUI"))
        assertEquals(ForegroundSceneMode.HIDE_COMPLETELY, PetKeyboardBus.currentSceneState.mode)
        PetKeyboardBus.setAccessibilityConnected(false)
        assertEquals(ForegroundSceneMode.NORMAL, PetKeyboardBus.currentSceneState.mode)
        PetKeyboardBus.resetForTest()
    }

    @Test
    fun probeHeuristicsIgnoreNavBarAndDetectRealIme() {
        // Just navigation bar (120px) -> must NOT report keyboard visible
        val navOnly = KeyboardAvoidanceController.detectProbeKeyboardState(
            screenHeightPx = 2400,
            imeInsetBottomPx = 0,
            imeInsetVisible = false,
            visibleFrameBottomPx = 2280,
            probeViewHeightPx = 2184,
            navBarInsetPx = 120,
            statusBarInsetPx = 96,
            minKeyboardHeightPx = 330,
        )
        assertFalse(navOnly.visible)

        // API 30+ WindowInsets.Type.ime() reports 840px keyboard -> visible!
        val viaInsets = KeyboardAvoidanceController.detectProbeKeyboardState(
            screenHeightPx = 2400,
            imeInsetBottomPx = 840,
            imeInsetVisible = true,
            visibleFrameBottomPx = 2280,
            probeViewHeightPx = 2184,
            navBarInsetPx = 120,
            statusBarInsetPx = 96,
            minKeyboardHeightPx = 330,
        )
        assertTrue(viaInsets.visible)
        assertEquals(1560, viaInsets.topPx)
        assertEquals(840, viaInsets.heightPx)

        // Legacy getWindowVisibleDisplayFrame shrinks to 1500 -> visible!
        val viaDisplayFrame = KeyboardAvoidanceController.detectProbeKeyboardState(
            screenHeightPx = 2400,
            imeInsetBottomPx = 0,
            imeInsetVisible = false,
            visibleFrameBottomPx = 1500,
            probeViewHeightPx = 2184,
            navBarInsetPx = 120,
            statusBarInsetPx = 96,
            minKeyboardHeightPx = 330,
        )
        assertTrue(viaDisplayFrame.visible)
        assertEquals(1500, viaDisplayFrame.topPx)
        assertEquals(900, viaDisplayFrame.heightPx)
    }

    @Test
    fun keyboardBusPrioritizesAccessibilityOverProbeAndFallsBackCleanly() {
        PetKeyboardBus.resetForTest()
        val observed = ArrayList<KeyboardState>()
        val listener: (KeyboardState) -> Unit = { observed.add(it) }
        PetKeyboardBus.subscribe(listener)

        // Without accessibility, probe updates drive state
        PetKeyboardBus.updateFromOverlayProbe(KeyboardState(visible = true, topPx = 1500, heightPx = 900))
        assertTrue(PetKeyboardBus.currentState.visible)
        assertEquals(KeyboardSource.OVERLAY_PROBE, PetKeyboardBus.currentState.source)

        // Accessibility connects with keyboard closed -> authoritative!
        PetKeyboardBus.setAccessibilityConnected(true)
        assertFalse(PetKeyboardBus.currentState.visible)

        // Accessibility sees keyboard open -> overrides probe
        PetKeyboardBus.updateFromAccessibility(KeyboardState(visible = true, topPx = 1460, heightPx = 940))
        assertTrue(PetKeyboardBus.currentState.visible)
        assertEquals(1460, PetKeyboardBus.currentState.topPx)
        assertEquals(KeyboardSource.ACCESSIBILITY, PetKeyboardBus.currentState.source)

        // Probe reporting hidden while accessibility is connected does NOT override accessibility
        PetKeyboardBus.updateFromOverlayProbe(KeyboardState(visible = false))
        assertTrue(PetKeyboardBus.currentState.visible)
        assertEquals(KeyboardSource.ACCESSIBILITY, PetKeyboardBus.currentState.source)

        // Accessibility disconnects -> falls back to probe (which is hidden)
        PetKeyboardBus.setAccessibilityConnected(false)
        assertFalse(PetKeyboardBus.currentState.visible)

        PetKeyboardBus.unsubscribe(listener)
        PetKeyboardBus.resetForTest()
    }

    @Test
    fun preferencesPersistTopEdgeAnchorAndAvoidKeyboardFlag() {
        val store = InMemoryPetKeyValueStore()
        val repo = PetPreferencesRepository(store)

        // Default avoidKeyboard is true
        val initial = repo.loadAppConfig(listOf("xiaomi"))
        assertTrue(initial.avoidKeyboard)

        val updated = AppPetConfig(
            avoidKeyboard = false,
            pets = linkedMapOf(
                "xiaomi" to PetInstanceConfig(
                    petId = "xiaomi",
                    visible = true,
                    scalePercent = 80,
                    lastPosX = 360,
                    lastPosY = 96,
                    hideAnchor = HideAnchor.TOP_EDGE,
                ),
            ),
        )
        repo.saveAppConfig(updated)

        val reloaded = repo.loadAppConfig(listOf("xiaomi"))
        assertFalse(reloaded.avoidKeyboard)
        assertEquals(HideAnchor.TOP_EDGE, reloaded.petConfig("xiaomi").hideAnchor)
    }

    @Test
    fun preferencesPersistTouchInteractiveFlagAndDefaultTrue() {
        val store = InMemoryPetKeyValueStore()
        val repo = PetPreferencesRepository(store)

        val initial = repo.loadAppConfig(listOf("xiaomi", "xiaohui"))
        assertTrue(initial.touchInteractive)

        repo.saveAppConfig(initial.copy(touchInteractive = false))
        val reloaded = repo.loadAppConfig(listOf("xiaomi", "xiaohui"))
        assertFalse(reloaded.touchInteractive)

        repo.saveAppConfig(reloaded.copy(touchInteractive = true))
        val restored = repo.loadAppConfig(listOf("xiaomi", "xiaohui"))
        assertTrue(restored.touchInteractive)
    }
}
