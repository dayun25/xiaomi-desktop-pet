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
import com.xiaomi.desktoppet.engine.HeartParticle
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
        fun onDragMove(rawX: Float, rawY: Float)
        fun onDragEnd()
    }

    private val bitmapPaint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
    private val heartPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val heartPath = Path()
    private val srcRect = Rect()
    private val dstRect = RectF()

    private var currentBitmap: Bitmap? = null
    private var anchorOffsetX: Float = 0f
    private var anchorOffsetY: Float = 0f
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

    fun updateFrame(
        bitmap: Bitmap?,
        anchorOffsetXPx: Float,
        anchorOffsetYPx: Float,
        heartParticles: List<HeartParticle>,
    ) {
        currentBitmap = bitmap
        anchorOffsetX = anchorOffsetXPx
        anchorOffsetY = anchorOffsetYPx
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
            val scale = minOf(viewW / bmp.width.toFloat(), viewH / bmp.height.toFloat())
            val drawW = bmp.width * scale
            val drawH = bmp.height * scale
            val left = (viewW - drawW) * 0.5f + anchorOffsetX
            val top = (viewH - drawH) + anchorOffsetY
            srcRect.set(0, 0, bmp.width, bmp.height)
            dstRect.set(left, top, left + drawW, top + drawH)
            canvas.drawBitmap(bmp, srcRect, dstRect, bitmapPaint)
        }

        for (p in hearts) {
            drawHeart(canvas, p.x, p.y, p.sizePx, p.alpha)
        }
    }

    private fun drawHeart(canvas: Canvas, cx: Float, cy: Float, size: Float, alpha: Int) {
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
        heartPaint.color = Color.argb(alpha, 248, 128, 146)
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
                val dist = hypot(
                    (event.rawX - downRawX).toDouble(),
                    (event.rawY - downRawY).toDouble(),
                ).toFloat()
                if (!isDragging && dist > touchSlop) {
                    isDragging = true
                    handler.removeCallbacks(longPressRunnable)
                    handler.removeCallbacks(singleTapRunnable)
                    lastTapUpTimeMs = 0L
                    performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
                    listener.onDragStart(event.rawX, event.rawY)
                }
                if (isDragging) {
                    listener.onDragMove(event.rawX, event.rawY)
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
    }
}
