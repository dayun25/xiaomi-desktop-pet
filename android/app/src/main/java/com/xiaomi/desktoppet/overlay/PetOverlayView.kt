package com.xiaomi.desktoppet.overlay

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Rect
import android.graphics.RectF
import android.os.Handler
import android.os.Looper
import android.view.HapticFeedbackConstants
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import com.xiaomi.desktoppet.engine.CompanionStatsEngine
import com.xiaomi.desktoppet.engine.HeartParticle
import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.roundToInt

class PetOverlayView(
    context: Context,
    private val listener: GestureListener,
) : View(context) {

    interface GestureListener {
        fun onSingleTap()
        fun onDoubleTap()
        fun onLongPress()
        fun onDragStart(rawX: Float, rawY: Float)
        fun onDragMove(rawX: Float, rawY: Float, totalDeltaX: Float, totalDeltaY: Float)
        fun onDragEnd()
    }

    private val bitmapPaint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
    private val heartPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val heartPath = Path()
    private val srcRect = Rect()
    private val dstRect = RectF()
    private val accessoryRenderer = AccessoryRenderer()

    var accessoryId: String = "none"
        set(value) {
            val normalized = CompanionStatsEngine.getAccessorySpec(value).id
            if (field != normalized) {
                field = normalized
                invalidate()
            }
        }

    private var currentBitmap: Bitmap? = null
    private var currentPoseName: String = "stand"
    private var isFacingRight: Boolean = true
    private var fadeGeneration: Long = 0L
    private var anchorOffsetX: Float = 0f
    private var anchorOffsetY: Float = 0f
    private var drawWidthPx: Int = 0
    private var drawHeightPx: Int = 0
    private var clipOffsetX: Float = 0f
    private var clipOffsetY: Float = 0f
    private var isEdgeClipped: Boolean = false
    private var baseRotationDegrees: Float = 0f
    private var tiltDegrees: Float = 0f
    private var rotationPivotFractionX: Float = 0.5f
    private var rotationPivotFractionY: Float = 0.5f
    private var hideClipProgress: Float = 0f
    private var flipHorizontal: Boolean = false
    private var hearts: List<HeartParticle> = emptyList()

    private val handler = Handler(Looper.getMainLooper())
    private val touchSlop = ViewConfiguration.get(context).scaledTouchSlop.toFloat().coerceAtLeast(10f)
    private val longPressTimeoutMs = ViewConfiguration.getLongPressTimeout().toLong().coerceIn(380L, 650L)

    private var isPressedDown = false
    private var isDragging = false
    private var longPressFired = false
    private var downRawX = 0f
    private var downRawY = 0f
    private var lastTapUpTimeMs = 0L

    private val longPressRunnable = Runnable {
        if (isPressedDown && !isDragging) {
            longPressFired = true
            performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
            listener.onLongPress()
        }
    }

    private val singleTapRunnable = Runnable {
        listener.onSingleTap()
    }

    fun setAccessory(id: String) {
        accessoryId = id
    }

    fun fadeIn(durationMs: Long = 150L) {
        val safeDuration = durationMs.coerceAtLeast(0L)
        val token = ++fadeGeneration
        animate().cancel()
        animate().setListener(null)
        if (visibility != VISIBLE) {
            visibility = VISIBLE
            alpha = 0f
        } else if (alpha >= 0.99f) {
            alpha = 0f
        }
        if (safeDuration == 0L) {
            alpha = 1f
            return
        }
        animate()
            .alpha(1f)
            .setDuration(safeDuration)
            .withEndAction {
                if (fadeGeneration == token) {
                    alpha = 1f
                }
            }
            .start()
    }

    fun fadeOut(durationMs: Long = 150L, onEnd: (() -> Unit)? = null) {
        val safeDuration = durationMs.coerceAtLeast(0L)
        val token = ++fadeGeneration
        animate().cancel()
        animate().setListener(null)
        if (safeDuration == 0L || alpha <= 0.01f) {
            alpha = 0f
            onEnd?.invoke()
            return
        }
        var invoked = false
        animate()
            .alpha(0f)
            .setDuration(safeDuration)
            .withEndAction {
                if (!invoked && fadeGeneration == token) {
                    invoked = true
                    alpha = 0f
                    onEnd?.invoke()
                }
            }
            .start()
    }

    override fun onDetachedFromWindow() {
        fadeGeneration++
        animate().cancel()
        animate().setListener(null)
        super.onDetachedFromWindow()
    }

    fun updateFrame(
        bitmap: Bitmap?,
        anchorOffsetXPx: Float,
        anchorOffsetYPx: Float,
        heartParticles: List<HeartParticle>,
        targetDrawWidthPx: Int = 0,
        targetDrawHeightPx: Int = 0,
        edgeClipOffsetX: Float = 0f,
        edgeClipOffsetY: Float = 0f,
        edgeClipped: Boolean = false,
        baseRotationDegrees: Float = 0f,
        tiltDegrees: Float = 0f,
        pivotFractionX: Float = 0.5f,
        pivotFractionY: Float = 0.5f,
        hideClipProgress: Float = if (edgeClipped) 1f else 0f,
        flipHorizontal: Boolean = false,
        poseName: String = currentPoseName,
        facingRight: Boolean = isFacingRight,
    ) {
        currentBitmap = bitmap
        currentPoseName = poseName
        isFacingRight = facingRight
        anchorOffsetX = anchorOffsetXPx
        anchorOffsetY = anchorOffsetYPx
        drawWidthPx = targetDrawWidthPx
        drawHeightPx = targetDrawHeightPx
        clipOffsetX = edgeClipOffsetX
        clipOffsetY = edgeClipOffsetY
        isEdgeClipped = edgeClipped
        this.baseRotationDegrees = if (baseRotationDegrees.isFinite()) baseRotationDegrees else 0f
        this.tiltDegrees = if (tiltDegrees.isFinite()) tiltDegrees else 0f
        this.rotationPivotFractionX = if (pivotFractionX.isFinite()) pivotFractionX.coerceIn(0f, 1f) else 0.5f
        this.rotationPivotFractionY = if (pivotFractionY.isFinite()) pivotFractionY.coerceIn(0f, 1f) else 0.5f
        this.hideClipProgress = hideClipProgress.coerceIn(0f, 1f)
        this.flipHorizontal = flipHorizontal
        hearts = heartParticles
        invalidate()
    }

    fun updateHearts(heartParticles: List<HeartParticle>) {
        hearts = heartParticles
        invalidate()
    }

    fun cancelPendingGestures() {
        handler.removeCallbacks(longPressRunnable)
        handler.removeCallbacks(singleTapRunnable)
        isPressedDown = false
        isDragging = false
        longPressFired = false
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val bmp = currentBitmap
        if (bmp != null && !bmp.isRecycled && bmp.width > 0 && bmp.height > 0) {
            val viewW = width.toFloat()
            val viewH = height.toFloat()
            val targetW = if (drawWidthPx > 0) drawWidthPx.toFloat() else viewW
            val targetH = if (drawHeightPx > 0) drawHeightPx.toFloat() else viewH
            val scale = minOf(targetW / bmp.width.toFloat(), targetH / bmp.height.toFloat())
            val drawW = bmp.width * scale
            val drawH = bmp.height * scale

            val unclippedLeft = (viewW - drawW) * 0.5f + anchorOffsetX
            val clippedLeft = clipOffsetX + (targetW - drawW) * 0.5f + anchorOffsetX
            val unclippedTop = (viewH - drawH) + anchorOffsetY
            val clippedTop = clipOffsetY + (targetH - drawH) + anchorOffsetY
            val clipBlend = if (isEdgeClipped) hideClipProgress else 0f

            val left = unclippedLeft + (clippedLeft - unclippedLeft) * clipBlend
            val top = unclippedTop + (clippedTop - unclippedTop) * clipBlend

            srcRect.set(0, 0, bmp.width, bmp.height)
            dstRect.set(left, top, left + drawW, top + drawH)
            val totalRotation = baseRotationDegrees + tiltDegrees
            val needsTransform = flipHorizontal || abs(totalRotation) > 0.01f
            if (needsTransform) {
                canvas.save()
                if (flipHorizontal) {
                    canvas.scale(-1f, 1f, width * 0.5f, height * 0.5f)
                }
                if (abs(totalRotation) > 0.01f) {
                    val pivotX = dstRect.left + dstRect.width() * rotationPivotFractionX
                    val pivotY = dstRect.top + dstRect.height() * rotationPivotFractionY
                    canvas.rotate(totalRotation, pivotX, pivotY)
                }
                canvas.drawBitmap(bmp, srcRect, dstRect, bitmapPaint)
                canvas.restore()
            } else {
                canvas.drawBitmap(bmp, srcRect, dstRect, bitmapPaint)
            }
        }

        for (p in hearts) {
            when {
                p.isSpark || p.fxStyle == "gold_stars" -> drawSpark(canvas, p.x, p.y, p.sizePx, p.alpha)
                p.fxStyle == "sakura_petals" -> {
                    val progress = (p.age / p.lifetime.coerceAtLeast(0.05f)).coerceIn(0f, 1f)
                    drawPetal(canvas, p.x, p.y, p.sizePx, p.alpha, p.angleDeg + progress * 48f)
                }
                p.fxStyle == "rainbow_hearts" -> {
                    val rgb = RAINBOW_COLORS[p.colorIndex % RAINBOW_COLORS.size]
                    drawHeart(canvas, p.x, p.y, p.sizePx, p.alpha, rgb)
                }
                else -> drawHeart(canvas, p.x, p.y, p.sizePx, p.alpha)
            }
        }
    }

    private fun drawPetal(
        canvas: Canvas,
        cx: Float,
        cy: Float,
        size: Float,
        alpha: Int,
        angleDeg: Float,
    ) {
        val r = size * 0.56f
        canvas.save()
        canvas.translate(cx, cy)
        canvas.rotate(angleDeg)
        heartPath.reset()
        heartPath.moveTo(0f, -r)
        heartPath.cubicTo(r * 0.85f, -r * 0.55f, r * 0.80f, r * 0.65f, 0f, r)
        heartPath.cubicTo(-r * 0.80f, r * 0.65f, -r * 0.85f, -r * 0.55f, 0f, -r)
        heartPaint.color = Color.argb(alpha, 255, 183, 197)
        canvas.drawPath(heartPath, heartPaint)
        canvas.restore()
    }

    private fun drawSpark(canvas: Canvas, cx: Float, cy: Float, size: Float, alpha: Int) {
        val r = size * 0.58f
        val inner = r * 0.30f
        heartPath.reset()
        heartPath.moveTo(cx, cy - r)
        heartPath.lineTo(cx + inner, cy - inner)
        heartPath.lineTo(cx + r, cy)
        heartPath.lineTo(cx + inner, cy + inner)
        heartPath.lineTo(cx, cy + r)
        heartPath.lineTo(cx - inner, cy + inner)
        heartPath.lineTo(cx - r, cy)
        heartPath.lineTo(cx - inner, cy - inner)
        heartPath.close()
        heartPaint.color = Color.argb(alpha, 255, 198, 72)
        canvas.drawPath(heartPath, heartPaint)
    }

    private fun drawHeart(
        canvas: Canvas,
        cx: Float,
        cy: Float,
        size: Float,
        alpha: Int,
        rgb: Triple<Int, Int, Int> = DEFAULT_HEART_RGB,
    ) {
        val s = size * 0.5f
        heartPath.reset()
        heartPath.moveTo(cx, cy + s * 0.75f)
        heartPath.cubicTo(
            cx - s * 1.4f,
            cy - s * 0.1f,
            cx - s * 0.9f,
            cy - s * 1.15f,
            cx,
            cy - s * 0.35f,
        )
        heartPath.cubicTo(
            cx + s * 0.9f,
            cy - s * 1.15f,
            cx + s * 1.4f,
            cy - s * 0.1f,
            cx,
            cy + s * 0.75f,
        )
        heartPaint.color = Color.argb(alpha, rgb.first, rgb.second, rgb.third)
        canvas.drawPath(heartPath, heartPaint)
    }

    @SuppressLint("ClickableViewAccessibility")
    override fun onTouchEvent(event: MotionEvent): Boolean {
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                isPressedDown = true
                isDragging = false
                longPressFired = false
                downRawX = event.rawX
                downRawY = event.rawY
                handler.removeCallbacks(longPressRunnable)
                handler.postDelayed(longPressRunnable, longPressTimeoutMs)
                return true
            }

            MotionEvent.ACTION_MOVE -> {
                if (!isPressedDown || longPressFired) return true
                val dx = event.rawX - downRawX
                val dy = event.rawY - downRawY
                val dist = hypot(dx.toDouble(), dy.toDouble()).toFloat()
                if (!isDragging && dist > touchSlop) {
                    isDragging = true
                    handler.removeCallbacks(longPressRunnable)
                    handler.removeCallbacks(singleTapRunnable)
                    lastTapUpTimeMs = 0L
                    performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
                    listener.onDragStart(event.rawX, event.rawY)
                }
                if (isDragging) {
                    listener.onDragMove(event.rawX, event.rawY, dx, dy)
                }
                return true
            }

            MotionEvent.ACTION_UP -> {
                handler.removeCallbacks(longPressRunnable)
                if (!isPressedDown) return true
                isPressedDown = false
                if (longPressFired) {
                    longPressFired = false
                    return true
                }
                if (isDragging) {
                    isDragging = false
                    listener.onDragEnd()
                    return true
                }

                val now = event.eventTime
                if (lastTapUpTimeMs > 0L && (now - lastTapUpTimeMs) <= DOUBLE_TAP_WINDOW_MS) {
                    handler.removeCallbacks(singleTapRunnable)
                    lastTapUpTimeMs = 0L
                    performHapticFeedback(HapticFeedbackConstants.KEYBOARD_TAP)
                    listener.onDoubleTap()
                } else {
                    lastTapUpTimeMs = now
                    handler.removeCallbacks(singleTapRunnable)
                    handler.postDelayed(singleTapRunnable, DOUBLE_TAP_WINDOW_MS)
                }
                return true
            }

            MotionEvent.ACTION_CANCEL -> {
                handler.removeCallbacks(longPressRunnable)
                val wasDragging = isDragging
                isPressedDown = false
                isDragging = false
                longPressFired = false
                if (wasDragging) {
                    listener.onDragEnd()
                }
                return true
            }
        }
        return super.onTouchEvent(event)
    }

    fun computeDragAnchorOffset(): Pair<Int, Int> =
        (width * 0.5f).roundToInt() to (height * 0.28f).roundToInt()

    companion object {
        private const val DOUBLE_TAP_WINDOW_MS = 230L
        private val DEFAULT_HEART_RGB = Triple(248, 128, 146)
        private val RAINBOW_COLORS = arrayOf(
            Triple(248, 128, 146),
            Triple(255, 168, 102),
            Triple(247, 206, 86),
            Triple(118, 206, 152),
            Triple(114, 182, 245),
            Triple(184, 142, 238),
        )
    }
}
