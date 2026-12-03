package com.xiaomi.desktoppet.ui

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.DashPathEffect
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RadialGradient
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.Shader
import android.os.Handler
import android.os.Looper
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.View
import com.xiaomi.desktoppet.engine.CatChaseSlot
import com.xiaomi.desktoppet.engine.DualChaseCoordinator
import com.xiaomi.desktoppet.engine.DualChaseMode
import com.xiaomi.desktoppet.engine.DualChaseSnapshot
import com.xiaomi.desktoppet.engine.EdgeHideController
import com.xiaomi.desktoppet.engine.FeatherParticle
import com.xiaomi.desktoppet.engine.FeatherWandPhysics
import com.xiaomi.desktoppet.engine.FeatherWandSnapshot
import com.xiaomi.desktoppet.engine.TouchChaseEngine
import com.xiaomi.desktoppet.engine.TouchChasePhase
import com.xiaomi.desktoppet.engine.TouchChaseState
import com.xiaomi.desktoppet.model.PetManifest
import com.xiaomi.desktoppet.overlay.SpriteCache
import kotlin.math.abs
import kotlin.math.roundToInt

/**
 * Configuration entry for a cat participating in [ChaseGameView].
 */
data class ChasePetEntry(
    val manifest: PetManifest,
    val scalePercent: Int,
    val initialCatX: Float? = null,
    val isPrimary: Boolean = true,
)

class ChaseGameView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
) : View(context, attrs) {

    var transparentMode: Boolean = true
    var topSafeInsetPx: Float = 84f * resources.displayMetrics.density.coerceAtLeast(1f)
    var bottomSafeInsetPx: Float = 36f * resources.displayMetrics.density.coerceAtLeast(1f)
    var onCatchCountChanged: ((Int) -> Unit)? = null
    var onStatsChanged: ((catchCount: Int, missCount: Int, phase: TouchChasePhase) -> Unit)? = null
    var onCatchEvent: ((petId: String, x: Float, y: Float) -> Unit)? = null
    var onDualModeChanged: ((mode: DualChaseMode, spectatorPetId: String?) -> Unit)? = null

    private data class PetRenderState(
        val entry: ChasePetEntry,
        val engine: TouchChaseEngine,
        var pendingInitialCatX: Float?,
        var currentPose: String = "stand",
        var frameIndex: Int = 0,
        var lastFrameSwitchMs: Long = 0L,
        val pawFurColor: Int,
    )

    private val density = resources.displayMetrics.density.coerceAtLeast(1f)
    private val coordinator = DualChaseCoordinator(density = density)
    private val featherWand = FeatherWandPhysics(density = density)
    private val spriteCache = SpriteCache(context.assets)
    private val handler = Handler(Looper.getMainLooper())

    private val petStates = LinkedHashMap<String, PetRenderState>()
    private var primaryPetId: String? = null
    private var lastCatchCount: Int = 0
    private var lastMissCount: Int = 0
    private var lastReportedPhase: TouchChasePhase = TouchChasePhase.IDLE
    private var running: Boolean = false

    private val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#FAF6F1")
        style = Paint.Style.FILL
    }
    private val floorPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#EFE5D8")
        style = Paint.Style.FILL
    }
    private val floorLinePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#DFCBB8")
        strokeWidth = 2f * density
    }
    private val shadowPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(65, 30, 24, 20)
        style = Paint.Style.FILL
    }
    private val bitmapPaint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
    private val aimRingPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(150, 245, 146, 108)
        style = Paint.Style.STROKE
        strokeWidth = 2.0f * density
        pathEffect = DashPathEffect(floatArrayOf(7f * density, 6f * density), 0f)
    }

    // Feather wand paints
    private val wandStringPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(225, 238, 226, 208)
        style = Paint.Style.STROKE
        strokeWidth = 1.8f * density
        strokeCap = Paint.Cap.ROUND
    }
    private val wandRodShadowPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(65, 48, 30, 18)
        style = Paint.Style.STROKE
        strokeWidth = 5.0f * density
        strokeCap = Paint.Cap.ROUND
    }
    private val wandRodPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#C28A54")
        style = Paint.Style.STROKE
        strokeWidth = 3.8f * density
        strokeCap = Paint.Cap.ROUND
    }
    private val wandRodHighlightPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(135, 255, 240, 214)
        style = Paint.Style.STROKE
        strokeWidth = 1.2f * density
        strokeCap = Paint.Cap.ROUND
    }
    private val wandCollarPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#DA7A52")
        style = Paint.Style.FILL
    }
    private val featherFillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val featherStrokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 1.0f * density
    }
    private val featherQuillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(175, 255, 250, 242)
        style = Paint.Style.STROKE
        strokeWidth = 1.0f * density
        strokeCap = Paint.Cap.ROUND
    }
    private val bellFillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val bellStrokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(220, 138, 92, 24)
        style = Paint.Style.STROKE
        strokeWidth = 1.1f * density
    }
    private val bellSlitPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(205, 110, 68, 16)
        style = Paint.Style.STROKE
        strokeWidth = 1.2f * density
        strokeCap = Paint.Cap.ROUND
    }
    private val bellGlintPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(240, 255, 254, 240)
        style = Paint.Style.FILL
    }
    private val fluffPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }

    private val pawFurPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val pawStrokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#6E5A4F")
        style = Paint.Style.STROKE
        strokeWidth = 1.6f * density
    }
    private val pawPadPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#F5A5B4")
        style = Paint.Style.FILL
    }
    private val heartPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val sweatFillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val sweatStrokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 1.6f * density
    }
    private val hintPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#7A6B62")
        textSize = 13f * density
        textAlign = Paint.Align.CENTER
    }

    private val srcRect = Rect()
    private val dstRect = RectF()
    private val shadowRect = RectF()
    private val stringPath = Path()
    private val featherPath = Path()
    private val fluffRect = RectF()
    private val heartPath = Path()
    private val sweatPath = Path()

    private var latestSnapshot: DualChaseSnapshot = coordinator.snapshot()
    private var latestWand: FeatherWandSnapshot = featherWand.snapshot()

    init {
        coordinator.onSpectatorModeChanged = { mode, spectatorId ->
            onDualModeChanged?.invoke(mode, spectatorId)
        }
    }

    private val tickRunnable = object : Runnable {
        override fun run() {
            if (!running) return
            val dtSec = TICK_INTERVAL_MS / 1000f
            latestWand = featherWand.stepCurrent(dtSec)
            if (latestWand.active) {
                coordinator.onTargetDownOrMove(latestWand.tipX, latestWand.tipY)
            }
            val snap = coordinator.step(dtSec)
            latestSnapshot = snap

            if (snap.recentCatches.isNotEmpty()) {
                for (ev in snap.recentCatches) {
                    featherWand.burstCatch(ev.x, ev.y)
                    onCatchEvent?.invoke(ev.petId, ev.x, ev.y)
                }
                latestWand = featherWand.snapshot()
            }

            var statsChanged = false
            if (snap.totalCatchCount != lastCatchCount) {
                lastCatchCount = snap.totalCatchCount
                onCatchCountChanged?.invoke(lastCatchCount)
                statsChanged = true
            }
            if (snap.totalMissCount != lastMissCount) {
                lastMissCount = snap.totalMissCount
                statsChanged = true
            }
            if (snap.dominantPhase != lastReportedPhase) {
                lastReportedPhase = snap.dominantPhase
                statsChanged = true
            }
            if (statsChanged) {
                onStatsChanged?.invoke(snap.totalCatchCount, snap.totalMissCount, snap.dominantPhase)
            }

            advanceAnimationsIfNeeded(snap)
            invalidate()
            handler.postDelayed(this, TICK_INTERVAL_MS)
        }
    }

    /**
     * Backward-compatible single-cat setup.
     */
    fun configurePet(
        petManifest: PetManifest,
        petScalePercent: Int,
        initialCatX: Float? = null,
    ) {
        configurePets(
            pets = listOf(
                ChasePetEntry(
                    manifest = petManifest,
                    scalePercent = petScalePercent,
                    initialCatX = initialCatX,
                    isPrimary = true,
                ),
            ),
            mode = DualChaseMode.CO_POUNCE,
        )
    }

    /**
     * Configure 1~2 cats participating in the feather-wand chase arena.
     */
    fun configurePets(
        pets: List<ChasePetEntry>,
        mode: DualChaseMode = DualChaseMode.CO_POUNCE,
    ) {
        petStates.clear()
        val slots = ArrayList<CatChaseSlot>(2)
        val clampedPets = pets.take(2)
        primaryPetId = clampedPets.firstOrNull { it.isPrimary }?.manifest?.petId
            ?: clampedPets.firstOrNull()?.manifest?.petId

        for ((idx, rawEntry) in clampedPets.withIndex()) {
            val m = rawEntry.manifest
            val clampedScale = if (rawEntry.scalePercent > 0) rawEntry.scalePercent.coerceIn(1, 200) else 72
            val entry = rawEntry.copy(
                scalePercent = clampedScale,
                isPrimary = if (clampedPets.none { it.isPrimary }) idx == 0 else rawEntry.isPrimary,
            )
            val engine = TouchChaseEngine(density = density)
            engine.configurePounceStyles(resolvePounceStyles(m))
            val furColor = if (m.petId.contains("hui", ignoreCase = true)) {
                Color.parseColor("#AEB6BF")
            } else {
                Color.parseColor("#E9D2BA")
            }
            petStates[m.petId] = PetRenderState(
                entry = entry,
                engine = engine,
                pendingInitialCatX = entry.initialCatX,
                pawFurColor = furColor,
            )
            slots.add(
                CatChaseSlot(
                    petId = m.petId,
                    isPrimary = entry.isPrimary,
                    engine = engine,
                ),
            )
        }

        lastCatchCount = 0
        lastMissCount = 0
        lastReportedPhase = TouchChasePhase.IDLE
        coordinator.configureSlots(slots, initialMode = mode)
        reconfigureArena(resetCat = true)
        invalidate()
    }

    fun setDualMode(mode: DualChaseMode) {
        coordinator.setMode(mode)
        latestSnapshot = coordinator.snapshot()
        invalidate()
    }

    fun currentDualMode(): DualChaseMode = coordinator.currentMode

    fun currentCatX(): Float {
        val pid = primaryPetId ?: return 0f
        return coordinator.finalCatXMap()[pid] ?: 0f
    }

    fun currentCatPositions(): Map<String, Float> = coordinator.finalCatXMap()

    fun startLoop() {
        if (running) return
        running = true
        val now = System.currentTimeMillis()
        for (ps in petStates.values) {
            ps.lastFrameSwitchMs = now
        }
        handler.removeCallbacks(tickRunnable)
        handler.post(tickRunnable)
    }

    fun cancelImmediately() {
        running = false
        handler.removeCallbacks(tickRunnable)
        featherWand.clear()
        coordinator.onCancelOrBackground()
        latestSnapshot = coordinator.snapshot()
        latestWand = featherWand.snapshot()
        invalidate()
    }

    override fun onDetachedFromWindow() {
        cancelImmediately()
        spriteCache.clear()
        super.onDetachedFromWindow()
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        reconfigureArena(resetCat = oldw == 0)
    }

    private fun resolvePounceStyles(manifest: PetManifest): List<String> = buildList {
        if (manifest.hasState("pounce_leap_right") && manifest.hasState("pounce_leap_left")) {
            add("pounce_leap")
        }
        if (manifest.hasState("pounce_reach_right") && manifest.hasState("pounce_reach_left")) {
            add("pounce_reach")
        }
        if (manifest.hasState("play_fight")) {
            add("play_fight")
        }
        if (isEmpty()) add("fall")
    }

    private fun reconfigureArena(resetCat: Boolean) {
        if (petStates.isEmpty() || width <= 0 || height <= 0) return
        val sizes = LinkedHashMap<String, Pair<Float, Float>>(petStates.size)
        for ((petId, ps) in petStates) {
            val m = ps.entry.manifest
            val spec = m.resolveState(ps.currentPose)
            val metrics = EdgeHideController.computePetSizeMetrics(
                canvasWidth = m.canvasWidth,
                canvasHeight = m.canvasHeight,
                displayScale = spec.displayScale,
                scalePercent = ps.entry.scalePercent,
                density = density,
            )
            val catW = metrics.drawWidthPx.toFloat().coerceIn(36f * density, width * 0.72f)
            val catH = metrics.drawHeightPx.toFloat().coerceIn(36f * density, height * 0.60f)
            sizes[petId] = catW to catH
        }

        coordinator.configureArena(
            arenaWidthPx = width.toFloat(),
            arenaHeightPx = height.toFloat(),
            sizesByPetId = sizes,
            bottomPaddingPx = bottomSafeInsetPx,
            resetCatPosition = resetCat,
            topPaddingPx = topSafeInsetPx,
        )

        if (resetCat) {
            for ((petId, ps) in petStates) {
                ps.pendingInitialCatX?.let { initX ->
                    coordinator.setPetX(petId, initX)
                    ps.pendingInitialCatX = null
                }
            }
        }
        latestSnapshot = coordinator.snapshot()
    }

    private fun advanceAnimationsIfNeeded(snap: DualChaseSnapshot) {
        val now = System.currentTimeMillis()
        var needsArenaRefresh = false

        for ((petId, state) in snap.states) {
            val ps = petStates[petId] ?: continue
            val m = ps.entry.manifest
            val targetPose = state.poseState
            if (targetPose != ps.currentPose) {
                ps.currentPose = targetPose
                ps.frameIndex = 0
                ps.lastFrameSwitchMs = now
                needsArenaRefresh = true
            }
            val spec = m.resolveState(ps.currentPose)
            val count = spec.frames.size.coerceAtLeast(1)
            val progress = state.frameProgress
            if (progress != null) {
                ps.frameIndex = (progress.coerceIn(0f, 1f) * (count - 1)).roundToInt().coerceIn(0, count - 1)
                ps.lastFrameSwitchMs = now
                continue
            }
            val intervalMs = (1000.0 / spec.fps.coerceAtLeast(1f)).roundToInt().coerceAtLeast(24)
            if (now - ps.lastFrameSwitchMs >= intervalMs) {
                ps.lastFrameSwitchMs = now
                ps.frameIndex = (ps.frameIndex + 1) % count
            }
        }

        if (needsArenaRefresh) {
            reconfigureArena(resetCat = false)
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    override fun onTouchEvent(event: MotionEvent): Boolean {
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                featherWand.start(event.x, event.y)
                latestWand = featherWand.snapshot()
                coordinator.onTargetDownOrMove(latestWand.tipX, latestWand.tipY)
                latestSnapshot = coordinator.snapshot()
                invalidate()
                return true
            }

            MotionEvent.ACTION_MOVE -> {
                featherWand.setTarget(event.x, event.y)
                latestWand = featherWand.snapshot()
                coordinator.onTargetDownOrMove(latestWand.tipX, latestWand.tipY)
                latestSnapshot = coordinator.snapshot()
                invalidate()
                return true
            }

            MotionEvent.ACTION_UP -> {
                featherWand.deactivate()
                latestWand = featherWand.snapshot()
                coordinator.onTargetUp()
                latestSnapshot = coordinator.snapshot()
                invalidate()
                return true
            }

            MotionEvent.ACTION_CANCEL -> {
                featherWand.clear()
                latestWand = featherWand.snapshot()
                coordinator.onCancelOrBackground()
                latestSnapshot = coordinator.snapshot()
                invalidate()
                return true
            }
        }
        return super.onTouchEvent(event)
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val w = width.toFloat()
        val h = height.toFloat()
        val snap = latestSnapshot
        val wand = latestWand
        val primaryEngine = coordinator.primarySlot()?.engine
        val floorY = primaryEngine?.floorY ?: (h - bottomSafeInsetPx).coerceAtLeast(100f)

        if (!transparentMode) {
            canvas.drawRect(0f, 0f, w, h, bgPaint)
            canvas.drawRect(0f, floorY, w, h, floorPaint)
            canvas.drawLine(0f, floorY, w, floorY, floorLinePaint)
            val label = if (snap.activePetIds.size >= 2) {
                "双猫"
            } else {
                petStates[primaryPetId]?.entry?.manifest?.petName ?: "小咪"
            }
            val statusHint = when (snap.dominantPhase) {
                TouchChasePhase.HOLDING -> "抓到啦！猫爪按住羽毛啦~"
                TouchChasePhase.CROUCHING -> "${label}蓄力准备起跳，快甩开逗猫棒！"
                TouchChasePhase.POUNCING -> "扑过来啦！"
                TouchChasePhase.MISSED -> "躲掉啦~ ${label}扑空生闷气中"
                TouchChasePhase.FALLING -> "稳稳落地中~"
                TouchChasePhase.CHASING, TouchChasePhase.WAITING -> "快晃动羽毛逗猫棒，${label}追过来啦！"
                TouchChasePhase.RELEASED -> "松爪放行~ 飘出小心心"
                TouchChasePhase.IDLE -> "按住屏幕任意位置晃动羽毛逗猫棒逗猫~"
            }
            canvas.drawText(statusHint, w * 0.5f, 34f * density, hintPaint)
        }

        // Depth-sort active cats: grounded behind, airborne & holding in front.
        val drawOrder = snap.states.entries.sortedBy { (_, st) ->
            val layerBias = when {
                st.phase == TouchChasePhase.HOLDING -> 20000f
                st.airborne -> 10000f
                else -> 0f
            }
            layerBias + st.catY + st.catHeight
        }

        // 1. Dynamic ground contact shadows & crouch telegraph rings
        for ((petId, state) in drawOrder) {
            val ps = petStates[petId] ?: continue
            val catFloorY = ps.engine.floorY
            val altitude = (ps.engine.groundCatY - state.catY).coerceAtLeast(0f)
            val altFactor = (1f - altitude / (state.catHeight * 3.2f).coerceAtLeast(1f)).coerceIn(0.28f, 1f)
            val shadowRx = state.catWidth * 0.28f * altFactor
            val shadowRy = 5f * density * altFactor
            val shadowCx = state.catX + state.catWidth * 0.5f
            shadowPaint.alpha = (72f * altFactor).roundToInt().coerceIn(16, 80)
            shadowRect.set(shadowCx - shadowRx, catFloorY - shadowRy, shadowCx + shadowRx, catFloorY + shadowRy)
            canvas.drawOval(shadowRect, shadowPaint)

            if (state.phase == TouchChasePhase.CROUCHING && state.aimX != null && state.aimY != null) {
                canvas.drawCircle(state.aimX, state.aimY, 18f * density, aimRingPaint)
            }
        }

        // 2. Draw each active cat with independent pose, animation frame, and squash/stretch transform
        for ((petId, state) in drawOrder) {
            val ps = petStates[petId] ?: continue
            drawCatSprite(canvas, ps, state)
            if (state.phase == TouchChasePhase.MISSED && state.missedAlpha > 0.05f) {
                drawMissedSweatDrop(canvas, state)
            }
        }

        // 3. Draw Feather Wand (wooden rod + elastic string + layered feathers + gold bell)
        if (wand.active) {
            drawFeatherWand(canvas, wand)
        }

        // 4. Draw fluff particles bursting on catch hits (even after finger lift)
        if (wand.particles.isNotEmpty()) {
            drawFluffParticles(canvas, wand.particles)
        }

        // 5. During HOLDING: draw catching cat's front paw gently pinning the feather catch spot
        for ((petId, state) in drawOrder) {
            val ps = petStates[petId] ?: continue
            if (state.phase == TouchChasePhase.HOLDING && state.holdX != null && state.holdY != null) {
                drawFrontPawOverCatch(canvas, state.holdX, state.holdY, state.facingRight, ps.pawFurColor)
            }
        }

        // 6. Draw floating release heart particles for all active cats
        for ((_, state) in drawOrder) {
            for (p in state.hearts) {
                drawHeart(canvas, p.x, p.y, p.sizePx, p.alpha)
            }
        }
    }

    private fun drawCatSprite(canvas: Canvas, ps: PetRenderState, state: TouchChaseState) {
        val m = ps.entry.manifest
        val spec = m.resolveState(state.poseState)
        if (spec.frames.isEmpty()) return
        val framePath = m.resolveAssetPath(spec.frames[ps.frameIndex % spec.frames.size])
        val bmp = spriteCache.loadFrame(framePath) ?: return
        if (bmp.isRecycled) return

        srcRect.set(0, 0, bmp.width, bmp.height)
        dstRect.set(
            state.catX,
            state.catY,
            state.catX + state.catWidth,
            state.catY + state.catHeight,
        )
        val needsTransform = abs(state.scaleX - 1f) > 0.005f ||
            abs(state.scaleY - 1f) > 0.005f ||
            abs(state.rotationDeg) > 0.05f
        if (needsTransform) {
            val pivotX = state.catX + state.catWidth * 0.5f
            val pivotY = state.catY + state.catHeight
            canvas.save()
            canvas.translate(pivotX, pivotY)
            if (abs(state.rotationDeg) > 0.05f) {
                canvas.rotate(state.rotationDeg)
            }
            canvas.scale(state.scaleX, state.scaleY)
            canvas.translate(-pivotX, -pivotY)
            canvas.drawBitmap(bmp, srcRect, dstRect, bitmapPaint)
            canvas.restore()
        } else {
            canvas.drawBitmap(bmp, srcRect, dstRect, bitmapPaint)
        }
    }

    private fun drawFeatherWand(canvas: Canvas, wand: FeatherWandSnapshot) {
        val d = density

        // Elastic curved string (rodTip -> stringCtrl -> tip)
        stringPath.reset()
        stringPath.moveTo(wand.rodTipX, wand.rodTipY)
        stringPath.quadTo(wand.stringCtrlX, wand.stringCtrlY, wand.tipX, wand.tipY)
        canvas.drawPath(stringPath, wandStringPaint)

        // Slender wooden rod with soft shadow + warm wood gradient + highlight
        canvas.drawLine(
            wand.rodBaseX + 1.2f * d,
            wand.rodBaseY + 1.6f * d,
            wand.rodTipX + 1.0f * d,
            wand.rodTipY + 1.4f * d,
            wandRodShadowPaint,
        )
        wandRodPaint.shader = LinearGradient(
            wand.rodBaseX,
            wand.rodBaseY,
            wand.rodTipX,
            wand.rodTipY,
            intArrayOf(
                Color.parseColor("#925E34"),
                Color.parseColor("#C48E58"),
                Color.parseColor("#E0B27E"),
            ),
            floatArrayOf(0f, 0.55f, 1f),
            Shader.TileMode.CLAMP,
        )
        canvas.drawLine(wand.rodBaseX, wand.rodBaseY, wand.rodTipX, wand.rodTipY, wandRodPaint)
        canvas.drawLine(
            wand.rodBaseX - 0.6f * d,
            wand.rodBaseY - 0.8f * d,
            wand.rodTipX - 0.5f * d,
            wand.rodTipY - 0.7f * d,
            wandRodHighlightPaint,
        )
        canvas.drawCircle(wand.rodTipX, wand.rodTipY, 2.7f * d, wandCollarPaint)

        // 3 layered feathers rotated around feather tip
        canvas.save()
        canvas.translate(wand.tipX, wand.tipY)
        canvas.rotate(wand.angleDeg)

        drawSingleFeather(canvas, -24f, paletteIdx = 2, length = 22f * d, width = 8.4f * d)
        drawSingleFeather(canvas, 22f, paletteIdx = 0, length = 24f * d, width = 9.0f * d)
        drawSingleFeather(canvas, -2f, paletteIdx = 1, length = 26f * d, width = 9.6f * d)

        // Metallic gold bell with specular glint
        val bellR = 4.4f * d
        bellFillPaint.shader = RadialGradient(
            -1.4f * d,
            -1.5f * d,
            bellR * 1.45f,
            intArrayOf(
                Color.parseColor("#FFFAF0"),
                Color.parseColor("#F4C24E"),
                Color.parseColor("#BA8022"),
            ),
            floatArrayOf(0f, 0.45f, 1f),
            Shader.TileMode.CLAMP,
        )
        canvas.drawCircle(0f, 0f, bellR, bellFillPaint)
        canvas.drawCircle(0f, 0f, bellR, bellStrokePaint)
        canvas.drawLine(-2.0f * d, 1.9f * d, 2.0f * d, 1.9f * d, bellSlitPaint)
        canvas.drawOval(
            -2.6f * d,
            -2.6f * d,
            -0.3f * d,
            -0.7f * d,
            bellGlintPaint,
        )
        canvas.restore()
    }

    private fun drawSingleFeather(
        canvas: Canvas,
        angleDeg: Float,
        paletteIdx: Int,
        length: Float,
        width: Float,
    ) {
        val mainColor = FEATHER_MAIN_COLORS[paletteIdx % FEATHER_MAIN_COLORS.size]
        val edgeColor = FEATHER_EDGE_COLORS[paletteIdx % FEATHER_EDGE_COLORS.size]
        canvas.save()
        canvas.rotate(angleDeg)

        featherPath.reset()
        featherPath.moveTo(0f, 0f)
        featherPath.cubicTo(
            -width * 0.85f,
            length * 0.28f,
            -width * 0.72f,
            length * 0.78f,
            0f,
            length,
        )
        featherPath.cubicTo(
            width * 0.72f,
            length * 0.78f,
            width * 0.85f,
            length * 0.28f,
            0f,
            0f,
        )
        featherPath.close()

        featherFillPaint.shader = LinearGradient(
            0f,
            0f,
            0f,
            length,
            mainColor,
            edgeColor,
            Shader.TileMode.CLAMP,
        )
        featherStrokePaint.color = Color.argb(185, Color.red(edgeColor), Color.green(edgeColor), Color.blue(edgeColor))
        canvas.drawPath(featherPath, featherFillPaint)
        canvas.drawPath(featherPath, featherStrokePaint)
        canvas.drawLine(0f, 1.5f * density, 0f, length * 0.86f, featherQuillPaint)
        canvas.restore()
    }

    private fun drawFluffParticles(canvas: Canvas, particles: List<FeatherParticle>) {
        for (p in particles) {
            val alphaInt = (p.alpha * 235f).roundToInt().coerceIn(0, 235)
            if (alphaInt <= 4) continue
            val baseColor = FEATHER_MAIN_COLORS[p.colorIndex % FEATHER_MAIN_COLORS.size]
            fluffPaint.color = Color.argb(alphaInt, Color.red(baseColor), Color.green(baseColor), Color.blue(baseColor))
            canvas.save()
            canvas.translate(p.x, p.y)
            canvas.rotate(p.rotationDeg)
            fluffRect.set(-p.size * 0.72f, -p.size * 0.36f, p.size * 0.72f, p.size * 0.36f)
            canvas.drawOval(fluffRect, fluffPaint)
            canvas.restore()
        }
    }

    private fun drawMissedSweatDrop(canvas: Canvas, state: TouchChaseState) {
        val d = density
        val alpha = (state.missedAlpha * 235f).roundToInt().coerceIn(0, 235)
        val dropX = state.catX + state.catWidth * (if (state.facingRight) 0.68f else 0.32f)
        val dropY = state.catY + state.catHeight * 0.24f + (1f - state.missedAlpha) * 14f * d
        sweatPath.reset()
        sweatPath.moveTo(dropX, dropY - 7f * d)
        sweatPath.cubicTo(
            dropX + 6f * d,
            dropY + 1f * d,
            dropX + 5f * d,
            dropY + 8f * d,
            dropX,
            dropY + 8f * d,
        )
        sweatPath.cubicTo(
            dropX - 5f * d,
            dropY + 8f * d,
            dropX - 6f * d,
            dropY + 1f * d,
            dropX,
            dropY - 7f * d,
        )
        sweatFillPaint.color = Color.argb(alpha, 156, 210, 255)
        sweatStrokePaint.color = Color.argb(alpha, 72, 134, 214)
        canvas.drawPath(sweatPath, sweatFillPaint)
        canvas.drawPath(sweatPath, sweatStrokePaint)
    }

    private fun drawFrontPawOverCatch(
        canvas: Canvas,
        holdX: Float,
        holdY: Float,
        facingRight: Boolean,
        furColor: Int,
    ) {
        val d = density
        val pawCenterX = holdX + (if (facingRight) 8f else -8f) * d
        val pawCenterY = holdY + 14f * d
        val pawW = 24f * d
        val pawH = 18f * d

        pawFurPaint.color = furColor
        val pawRect = RectF(
            pawCenterX - pawW * 0.5f,
            pawCenterY - pawH * 0.5f,
            pawCenterX + pawW * 0.5f,
            pawCenterY + pawH * 0.5f,
        )
        canvas.drawRoundRect(pawRect, 10f * d, 10f * d, pawFurPaint)
        canvas.drawRoundRect(pawRect, 10f * d, 10f * d, pawStrokePaint)

        val toeY = pawCenterY - 4f * d
        canvas.drawCircle(pawCenterX - 6f * d, toeY, 2.5f * d, pawPadPaint)
        canvas.drawCircle(pawCenterX, toeY - 1.5f * d, 2.6f * d, pawPadPaint)
        canvas.drawCircle(pawCenterX + 6f * d, toeY, 2.5f * d, pawPadPaint)
    }

    private fun drawHeart(canvas: Canvas, cx: Float, cy: Float, size: Float, alpha: Int) {
        val s = size * 0.5f
        heartPath.reset()
        heartPath.moveTo(cx, cy + s * 0.75f)
        heartPath.cubicTo(cx - s * 1.4f, cy - s * 0.1f, cx - s * 0.9f, cy - s * 1.15f, cx, cy - s * 0.35f)
        heartPath.cubicTo(cx + s * 0.9f, cy - s * 1.15f, cx + s * 1.4f, cy - s * 0.1f, cx, cy + s * 0.75f)
        heartPaint.color = Color.argb(alpha, 248, 128, 146)
        canvas.drawPath(heartPath, heartPaint)
    }

    companion object {
        private const val TICK_INTERVAL_MS = 20L
        private val FEATHER_MAIN_COLORS = intArrayOf(
            Color.parseColor("#F28B50"), // warm orange
            Color.parseColor("#FFF7EA"), // cream white
            Color.parseColor("#CC9A6C"), // light brown
        )
        private val FEATHER_EDGE_COLORS = intArrayOf(
            Color.parseColor("#D66634"),
            Color.parseColor("#E2D0BA"),
            Color.parseColor("#A6744A"),
        )
    }
}
