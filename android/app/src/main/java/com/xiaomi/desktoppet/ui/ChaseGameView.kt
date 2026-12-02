package com.xiaomi.desktoppet.ui

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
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
import kotlin.math.roundToInt

class ChaseGameView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
) : View(context, attrs) {

    var onCatchCountChanged: ((Int) -> Unit)? = null

    private val density = resources.displayMetrics.density.coerceAtLeast(1f)
    private val engine = TouchChaseEngine(density = density)
    private val spriteCache = SpriteCache(context.assets)
    private val handler = Handler(Looper.getMainLooper())

    private var manifest: PetManifest? = null
    private var scalePercent: Int = 72
    private var currentPose: String = "stand"
    private var frameIndex: Int = 0
    private var lastFrameSwitchMs: Long = 0L
    private var lastCatchCount: Int = 0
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
    private val bitmapPaint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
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
        color = Color.argb(90, 242, 139, 156)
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
    private val hintPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#7A6B62")
        textSize = 13f * density
        textAlign = Paint.Align.CENTER
    }

    private val srcRect = Rect()
    private val dstRect = RectF()
    private val markerPath = Path()
    private val heartPath = Path()

    private var latestState: TouchChaseState = engine.snapshot()

    private val tickRunnable = object : Runnable {
        override fun run() {
            if (!running) return
            val state = engine.step(TICK_INTERVAL_MS / 1000f)
            latestState = state
            if (state.catchCount != lastCatchCount) {
                lastCatchCount = state.catchCount
                onCatchCountChanged?.invoke(lastCatchCount)
            }
            advanceAnimationIfNeeded(state.poseState)
            invalidate()
            handler.postDelayed(this, TICK_INTERVAL_MS)
        }
    }

    fun configurePet(petManifest: PetManifest, petScalePercent: Int) {
        manifest = petManifest
        // If cat is currently 0% on desktop, render at 72% inside the play arena so it's playable.
        scalePercent = if (petScalePercent > 0) petScalePercent.coerceIn(1, 200) else 72
        pawFurPaint.color = if (petManifest.petId.contains("hui", ignoreCase = true)) {
            Color.parseColor("#AEB6BF")
        } else {
            Color.parseColor("#E9D2BA")
        }
        reconfigureArena(resetCat = true)
        invalidate()
    }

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
            bottomPaddingPx = 36f * density,
            resetCatPosition = resetCat,
        )
        latestState = engine.snapshot()
    }

    private fun advanceAnimationIfNeeded(targetPose: String) {
        val m = manifest ?: return
        val now = System.currentTimeMillis()
        if (targetPose != currentPose) {
            currentPose = targetPose
            frameIndex = 0
            lastFrameSwitchMs = now
            reconfigureArena(resetCat = false)
            return
        }
        val spec = m.resolveState(currentPose)
        val intervalMs = (1000.0 / spec.fps.coerceAtLeast(1f)).roundToInt().coerceAtLeast(24)
        if (now - lastFrameSwitchMs >= intervalMs) {
            lastFrameSwitchMs = now
            val count = spec.frames.size.coerceAtLeast(1)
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
        canvas.drawRect(0f, 0f, w, h, bgPaint)

        // Floor mat band
        val floorY = engine.floorY
        canvas.drawRect(0f, floorY, w, h, floorPaint)
        canvas.drawLine(0f, floorY, w, floorY, floorLinePaint)

        val state = latestState
        val statusHint = when (state.phase) {
            TouchChasePhase.HOLDING -> "抓到啦！猫爪轻轻按住指尖~"
            TouchChasePhase.WAITING -> "指尖举得太高啦，${manifest?.petName ?: "小咪"}在下面仰头等你放低~"
            TouchChasePhase.CHASING -> "快跑快跑，${manifest?.petName ?: "小咪"}追过来啦！"
            TouchChasePhase.RELEASED -> "松爪放行~ 飘出一颗小心心"
            TouchChasePhase.IDLE -> "在游戏区内按住并滑动指尖，逗${manifest?.petName ?: "小咪"}来抓你吧"
        }
        canvas.drawText(statusHint, w * 0.5f, 34f * density, hintPaint)

        // 1. Draw Cat Sprite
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
                    canvas.drawBitmap(bmp, srcRect, dstRect, bitmapPaint)
                }
            }
        }

        // 2. Draw Fingertip Target Marker (fixed at holdX/holdY during HOLDING, otherwise at targetX/targetY)
        val markerX = if (state.phase == TouchChasePhase.HOLDING) state.holdX else state.targetX
        val markerY = if (state.phase == TouchChasePhase.HOLDING) state.holdY else state.targetY
        if (markerX != null && markerY != null) {
            drawTargetMarker(canvas, markerX, markerY)
        }

        // 3. During HOLDING (0.35s): draw front paw OVER the rear half of the marker while tip stays visible!
        if (state.phase == TouchChasePhase.HOLDING && state.holdX != null && state.holdY != null) {
            drawFrontPawOverRearHalf(canvas, state.holdX, state.holdY, state.facingRight)
        }

        // 4. Draw release heart particles
        for (p in state.hearts) {
            drawHeart(canvas, p.x, p.y, p.sizePx, p.alpha)
        }
    }

    private fun drawTargetMarker(canvas: Canvas, tipX: Float, tipY: Float) {
        val d = density
        canvas.drawCircle(tipX, tipY, 14f * d, markerRingPaint)
        // Pointer arrow whose tip is at (tipX, tipY) and rear half extends down-right.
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
        // Cover the rear half of the pointer marker (+10dp..+28dp) while keeping the tip at (holdX, holdY) uncovered!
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

        // Subtle toe beans / front toes pressing down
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
