package com.xiaomi.desktoppet

import com.xiaomi.desktoppet.data.InMemoryPetKeyValueStore
import com.xiaomi.desktoppet.data.PetPreferencesRepository
import com.xiaomi.desktoppet.engine.EdgeHideController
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

        // Dodge anchors never choose bottom corners and avoid stacking
        val firstAnchor = KeyboardAvoidanceController.chooseKeyboardDodgeAnchor(
            petX = 200f,
            fullWidth = 220,
            safeBoundsAboveKeyboard = aboveKb,
            occupiedAnchors = emptySet(),
        )
        assertEquals(HideAnchor.TOP_EDGE, firstAnchor)

        val secondAnchor = KeyboardAvoidanceController.chooseKeyboardDodgeAnchor(
            petX = 760f,
            fullWidth = 220,
            safeBoundsAboveKeyboard = aboveKb,
            occupiedAnchors = setOf(firstAnchor),
        )
        assertEquals(HideAnchor.RIGHT_EDGE, secondAnchor)
        assertFalse(secondAnchor.isCorner)

        val dodgeSideY = KeyboardAvoidanceController.computeKeyboardDodgeSideY(
            safeBoundsAboveKeyboard = aboveKb,
            fullHeight = 220,
            slotIndex = 1,
        )
        assertTrue("Dodged side Y stays strictly above keyboard", dodgeSideY + 220 <= aboveKb.bottom)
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
}
