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
import com.xiaomi.desktoppet.engine.DuoSplitScaleMeshSpec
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
    private var splitScaleMesh: DuoSplitScaleMeshSpec? = null
    private var scaledMeshVerts: FloatArray? = null
    private var hearts: List<HeartParticle> = emptyList()
    private var fadeGeneration: Long = 0L

    fun setSplitScaleMesh(mesh: DuoSplitScaleMeshSpec?) {
        splitScaleMesh = mesh
        scaledMeshVerts = null
        invalidate()
    }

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
            val mesh = splitScaleMesh
            if (mesh != null && !mesh.isIdentity && mesh.winWidthPx > 0 && mesh.winHeightPx > 0) {
                val sx = viewW / mesh.winWidthPx.toFloat()
                val sy = viewH / mesh.winHeightPx.toFloat()
                val vertsToDraw = if (kotlin.math.abs(sx - 1f) < 0.005f && kotlin.math.abs(sy - 1f) < 0.005f) {
                    mesh.verts
                } else {
                    val buf = scaledMeshVerts?.takeIf { it.size == mesh.verts.size }
                        ?: FloatArray(mesh.verts.size).also { scaledMeshVerts = it }
                    var i = 0
                    while (i < mesh.verts.size) {
                        buf[i] = mesh.verts[i] * sx
                        buf[i + 1] = mesh.verts[i + 1] * sy
                        i += 2
                    }
                    buf
                }
                canvas.drawBitmapMesh(bmp, mesh.meshCols, 1, vertsToDraw, 0, null, 0, bitmapPaint)
            } else {
                val scale = minOf(viewW / bmp.width.toFloat(), viewH / bmp.height.toFloat())
                val drawW = bmp.width * scale
                val drawH = bmp.height * scale
                val left = (viewW - drawW) * 0.5f
                val top = viewH - drawH

                srcRect.set(0, 0, bmp.width, bmp.height)
                dstRect.set(left, top, left + drawW, top + drawH)
                canvas.drawBitmap(bmp, srcRect, dstRect, bitmapPaint)
            }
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
        if (event.actionMasked == MotionEvent.ACTION_DOWN) {
            onInterrupted()
            return true
        }
        return super.onTouchEvent(event)
    }
}
