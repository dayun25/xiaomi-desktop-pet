package com.xiaomi.desktoppet.ui

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.DashPathEffect
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Rect
import android.graphics.RectF
import android.os.Handler
import android.os.Looper
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.View
import com.xiaomi.desktoppet.engine.EdgeHideController
import com.xiaomi.desktoppet.engine.TouchChaseEngine
import com.xiaomi.desktoppet.engine.TouchChasePhase
import com.xiaomi.desktoppet.engine.TouchChaseState
import com.xiaomi.desktoppet.model.PetManifest
import com.xiaomi.desktoppet.overlay.SpriteCache
import kotlin.math.abs
import kotlin.math.roundToInt

class ChaseGameView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
) : View(context, attrs) {

    var transparentMode: Boolean = true
    var topSafeInsetPx: Float = 84f * resources.displayMetrics.density.coerceAtLeast(1f)
    var bottomSafeInsetPx: Float = 36f * resources.displayMetrics.density.coerceAtLeast(1f)
    var onCatchCountChanged: ((Int) -> Unit)? = null
    var onStatsChanged: ((catchCount: Int, missCount: Int, phase: TouchChasePhase) -> Unit)? = null

    private val density = resources.displayMetrics.density.coerceAtLeast(1f)
    private val engine = TouchChaseEngine(density = density)
    private val spriteCache = SpriteCache(context.assets)
    private val handler = Handler(Looper.getMainLooper())

    private var manifest: PetManifest? = null
    private var scalePercent: Int = 72
    private var pendingInitialCatX: Float? = null
    private var currentPose: String = "stand"
    private var frameIndex: Int = 0
    private var lastFrameSwitchMs: Long = 0L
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
        color = Color.argb(185, 245, 132, 108)
        style = Paint.Style.STROKE
        strokeWidth = 2.4f * density
        pathEffect = DashPathEffect(floatArrayOf(8f * density, 6f * density), 0f)
    }
    private val markerFillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#FFFFFF")
        style = Paint.Style.FILL
    }
    private val markerStrokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#3A2E28")
        style = Paint.Style.STROKE
        strokeWidth = 2.4f * density
        strokeJoin = Paint.Join.ROUND
    }
    private val markerRingPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(95, 242, 139, 156)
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
    private val markerPath = Path()
    private val heartPath = Path()
    private val sweatPath = Path()

    private var latestState: TouchChaseState = engine.snapshot()

    private val tickRunnable = object : Runnable {
        override fun run() {
            if (!running) return
            val state = engine.step(TICK_INTERVAL_MS / 1000f)
            latestState = state
            var statsChanged = false
            if (state.catchCount != lastCatchCount) {
                lastCatchCount = state.catchCount
                onCatchCountChanged?.invoke(lastCatchCount)
                statsChanged = true
            }
            if (state.missCount != lastMissCount) {
                lastMissCount = state.missCount
                statsChanged = true
            }
            if (state.phase != lastReportedPhase) {
                lastReportedPhase = state.phase
                statsChanged = true
            }
            if (statsChanged) {
                onStatsChanged?.invoke(state.catchCount, state.missCount, state.phase)
            }
            advanceAnimationIfNeeded(state)
            invalidate()
            handler.postDelayed(this, TICK_INTERVAL_MS)
        }
    }

    fun configurePet(
        petManifest: PetManifest,
        petScalePercent: Int,
        initialCatX: Float? = null,
    ) {
        manifest = petManifest
        scalePercent = if (petScalePercent > 0) petScalePercent.coerceIn(1, 200) else 72
        pendingInitialCatX = initialCatX
        val pounceStyles = buildList {
            if (petManifest.hasState("pounce_leap_right") && petManifest.hasState("pounce_leap_left")) {
                add("pounce_leap")
            }
            if (petManifest.hasState("pounce_reach_right") && petManifest.hasState("pounce_reach_left")) {
                add("pounce_reach")
            }
            if (petManifest.hasState("play_fight")) {
                add("play_fight")
            }
            if (isEmpty()) add("fall")
        }
        engine.configurePounceStyles(pounceStyles)
        pawFurPaint.color = if (petManifest.petId.contains("hui", ignoreCase = true)) {
            Color.parseColor("#AEB6BF")
        } else {
            Color.parseColor("#E9D2BA")
        }
        reconfigureArena(resetCat = true)
        invalidate()
    }

    fun currentCatX(): Float = latestState.catX

    fun startLoop() {
        if (running) return
        running = true
        lastFrameSwitchMs = System.currentTimeMillis()
        handler.removeCallbacks(tickRunnable)
        handler.post(tickRunnable)
    }

    fun cancelImmediately() {
        running = false
        handler.removeCallbacks(tickRunnable)
        engine.onCancelOrBackground()
        latestState = engine.snapshot()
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

    private fun reconfigureArena(resetCat: Boolean) {
        val m = manifest ?: return
        if (width <= 0 || height <= 0) return
        val spec = m.resolveState(currentPose)
        val metrics = EdgeHideController.computePetSizeMetrics(
            canvasWidth = m.canvasWidth,
            canvasHeight = m.canvasHeight,
            displayScale = spec.displayScale,
            scalePercent = scalePercent,
            density = density,
        )
        val catW = metrics.drawWidthPx.toFloat().coerceIn(36f * density, width * 0.72f)
        val catH = metrics.drawHeightPx.toFloat().coerceIn(36f * density, height * 0.60f)
        engine.configureArena(
            arenaWidthPx = width.toFloat(),
            arenaHeightPx = height.toFloat(),
            catWidthPx = catW,
            catHeightPx = catH,
            bottomPaddingPx = bottomSafeInsetPx,
            resetCatPosition = resetCat,
            topPaddingPx = topSafeInsetPx,
        )
        if (resetCat) {
            pendingInitialCatX?.let { initX ->
                engine.setCatX(initX)
                pendingInitialCatX = null
            }
        }
        latestState = engine.snapshot()
    }

    private fun advanceAnimationIfNeeded(state: TouchChaseState) {
        val m = manifest ?: return
        val now = System.currentTimeMillis()
        val targetPose = state.poseState
        if (targetPose != currentPose) {
            currentPose = targetPose
            frameIndex = 0
            lastFrameSwitchMs = now
            reconfigureArena(resetCat = false)
        }
        val spec = m.resolveState(currentPose)
        val count = spec.frames.size.coerceAtLeast(1)
        val progress = state.frameProgress
        if (progress != null) {
            frameIndex = (progress.coerceIn(0f, 1f) * (count - 1)).roundToInt().coerceIn(0, count - 1)
            lastFrameSwitchMs = now
            return
        }
        val intervalMs = (1000.0 / spec.fps.coerceAtLeast(1f)).roundToInt().coerceAtLeast(24)
        if (now - lastFrameSwitchMs >= intervalMs) {
            lastFrameSwitchMs = now
            frameIndex = (frameIndex + 1) % count
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    override fun onTouchEvent(event: MotionEvent): Boolean {
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN, MotionEvent.ACTION_MOVE -> {
                engine.onFingerDownOrMove(event.x, event.y)
                latestState = engine.snapshot()
                invalidate()
                return true
            }

            MotionEvent.ACTION_UP -> {
                engine.onFingerUp()
                latestState = engine.snapshot()
                invalidate()
                return true
            }

            MotionEvent.ACTION_CANCEL -> {
                engine.onCancelOrBackground()
                latestState = engine.snapshot()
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
        val state = latestState
        val floorY = engine.floorY

        if (!transparentMode) {
            canvas.drawRect(0f, 0f, w, h, bgPaint)
            canvas.drawRect(0f, floorY, w, h, floorPaint)
            canvas.drawLine(0f, floorY, w, floorY, floorLinePaint)
            val statusHint = when (state.phase) {
                TouchChasePhase.HOLDING -> "抓到啦！猫爪轻轻按住指尖~"
                TouchChasePhase.CROUCHING -> "${manifest?.petName ?: "小咪"}蓄力准备起跳，快躲！"
                TouchChasePhase.POUNCING -> "扑过来啦！"
                TouchChasePhase.MISSED -> "躲掉啦~ ${manifest?.petName ?: "小咪"}扑空生闷气中"
                TouchChasePhase.FALLING -> "稳稳落地中~"
                TouchChasePhase.CHASING, TouchChasePhase.WAITING -> "快跑快跑，${manifest?.petName ?: "小咪"}追过来啦！"
                TouchChasePhase.RELEASED -> "松爪放行~ 飘出小心心"
                TouchChasePhase.IDLE -> "按住屏幕任意位置滑动指尖逗猫，起跳时可以躲开哦"
            }
            canvas.drawText(statusHint, w * 0.5f, 34f * density, hintPaint)
        }

        // Dynamic ground contact shadow directly below cat (shrinks/fades with jump altitude).
        val altitude = (engine.groundCatY - state.catY).coerceAtLeast(0f)
        val altFactor = (1f - altitude / (state.catHeight * 3.2f).coerceAtLeast(1f)).coerceIn(0.28f, 1f)
        val shadowRx = state.catWidth * 0.28f * altFactor
        val shadowRy = 5f * density * altFactor
        val shadowCx = state.catX + state.catWidth * 0.5f
        shadowPaint.alpha = (72f * altFactor).roundToInt().coerceIn(16, 80)
        shadowRect.set(shadowCx - shadowRx, floorY - shadowRy, shadowCx + shadowRx, floorY + shadowRy)
        canvas.drawOval(shadowRect, shadowPaint)

        // Telegraph dashed aim ring during crouch so player knows a pounce is coming and can dodge!
        if (state.phase == TouchChasePhase.CROUCHING && state.aimX != null && state.aimY != null) {
            canvas.drawCircle(state.aimX, state.aimY, 22f * density, aimRingPaint)
        }

        // 1. Draw Cat Sprite with squash/stretch & pounce pitch rotation anchored at bottom-center.
        val m = manifest
        if (m != null) {
            val spec = m.resolveState(state.poseState)
            if (spec.frames.isNotEmpty()) {
                val framePath = m.resolveAssetPath(spec.frames[frameIndex % spec.frames.size])
                val bmp = spriteCache.loadFrame(framePath)
                if (bmp != null && !bmp.isRecycled) {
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
            }
        }

        // 2. Cute embarrassed sweat-drop when player dodges the pounce (MISSED).
        if (state.phase == TouchChasePhase.MISSED && state.missedAlpha > 0.05f) {
            drawMissedSweatDrop(canvas, state)
        }

        // 3. Draw Fingertip Target Marker (fixed at holdX/holdY during HOLDING, otherwise at targetX/targetY).
        val markerX = if (state.phase == TouchChasePhase.HOLDING) state.holdX else state.targetX
        val markerY = if (state.phase == TouchChasePhase.HOLDING) state.holdY else state.targetY
        if (markerX != null && markerY != null) {
            drawTargetMarker(canvas, markerX, markerY)
        }

        // 4. During HOLDING (0.35s): draw front paw OVER the rear half of the marker while tip stays visible!
        if (state.phase == TouchChasePhase.HOLDING && state.holdX != null && state.holdY != null) {
            drawFrontPawOverRearHalf(canvas, state.holdX, state.holdY, state.facingRight)
        }

        // 5. Draw release heart particles.
        for (p in state.hearts) {
            drawHeart(canvas, p.x, p.y, p.sizePx, p.alpha)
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

    private fun drawTargetMarker(canvas: Canvas, tipX: Float, tipY: Float) {
        val d = density
        canvas.drawCircle(tipX, tipY, 14f * d, markerRingPaint)
        markerPath.reset()
        markerPath.moveTo(tipX, tipY)
        markerPath.lineTo(tipX, tipY + 26f * d)
        markerPath.lineTo(tipX + 7f * d, tipY + 20f * d)
        markerPath.lineTo(tipX + 12f * d, tipY + 30f * d)
        markerPath.lineTo(tipX + 16f * d, tipY + 28f * d)
        markerPath.lineTo(tipX + 11f * d, tipY + 18f * d)
        markerPath.lineTo(tipX + 20f * d, tipY + 18f * d)
        markerPath.close()
        canvas.drawPath(markerPath, markerFillPaint)
        canvas.drawPath(markerPath, markerStrokePaint)
    }

    private fun drawFrontPawOverRearHalf(
        canvas: Canvas,
        holdX: Float,
        holdY: Float,
        facingRight: Boolean,
    ) {
        val d = density
        val pawCenterX = holdX + (if (facingRight) 9f else 7f) * d
        val pawCenterY = holdY + 21f * d
        val pawW = 24f * d
        val pawH = 18f * d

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
    }
}
