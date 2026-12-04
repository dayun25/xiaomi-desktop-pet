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
import android.view.MotionEvent
import android.view.View
import com.xiaomi.desktoppet.engine.HeartParticle

class DuoOverlayView(
    context: Context,
    private val onInterrupted: () -> Unit,
) : View(context) {

    private val bitmapPaint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
    private val heartPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val heartPath = Path()
    private val srcRect = Rect()
    private val dstRect = RectF()

    private var currentBitmap: Bitmap? = null
    private var hearts: List<HeartParticle> = emptyList()
    private var fadeGeneration: Long = 0L

    fun fadeIn(durationMs: Long = 150L) {
        val safeDuration = durationMs.coerceAtLeast(0L)
        val token = ++fadeGeneration
        animate().cancel()
        animate().setListener(null)
        if (safeDuration == 0L) {
            alpha = 1f
            return
        }
        if (alpha >= 0.99f) {
            alpha = 0f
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
        heartParticles: List<HeartParticle> = emptyList(),
    ) {
        currentBitmap = bitmap
        hearts = heartParticles
        invalidate()
    }

    fun updateHearts(heartParticles: List<HeartParticle>) {
        hearts = heartParticles
        invalidate()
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
            val left = (viewW - drawW) * 0.5f
            val top = viewH - drawH

            srcRect.set(0, 0, bmp.width, bmp.height)
            dstRect.set(left, top, left + drawW, top + drawH)
            canvas.drawBitmap(bmp, srcRect, dstRect, bitmapPaint)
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

    private fun drawPetal(canvas: Canvas, cx: Float, cy: Float, size: Float, alpha: Int, angleDeg: Float) {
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

    companion object {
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

    @SuppressLint("ClickableViewAccessibility")
    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (event.actionMasked == MotionEvent.ACTION_DOWN) {
            onInterrupted()
            return true
        }
        return super.onTouchEvent(event)
    }
}
