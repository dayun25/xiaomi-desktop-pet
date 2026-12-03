package com.xiaomi.desktoppet.overlay

import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import com.xiaomi.desktoppet.engine.CompanionStatsEngine

data class AccessoryAnchor(
    val headCx: Float,
    val headCy: Float,
    val eyeCx: Float,
    val eyeCy: Float,
    val neckCx: Float,
    val neckCy: Float,
    val unit: Float,
    val tiltDeg: Float,
)

/**
 * Pure pose & anchor math for sticker accessories, aligned 1:1 with desktop `app/accessories.py`.
 */
object AccessoryPlacement {
    private val VISIBLE_BASE_STATES = setOf(
        "stand",
        "patpat",
        "beg",
        "feed",
        "groom",
        "sleep",
    )

    private data class AnchorProfile(
        val xShift: Float,
        val headY: Float,
        val eyeY: Float,
        val neckY: Float,
        val tiltDeg: Float,
    )

    private val STATE_PROFILES: Map<String, AnchorProfile> = mapOf(
        "stand" to AnchorProfile(0.04f, 0.24f, 0.36f, 0.51f, 0.0f),
        "walk" to AnchorProfile(0.11f, 0.27f, 0.38f, 0.52f, 3.0f),
        "patpat" to AnchorProfile(0.03f, 0.25f, 0.37f, 0.52f, -2.0f),
        "beg" to AnchorProfile(0.04f, 0.21f, 0.33f, 0.48f, -3.0f),
        "feed" to AnchorProfile(0.09f, 0.36f, 0.47f, 0.58f, 7.0f),
        "groom" to AnchorProfile(0.07f, 0.33f, 0.44f, 0.56f, 6.0f),
        "sleep" to AnchorProfile(0.10f, 0.48f, 0.58f, 0.68f, 9.0f),
    )

    fun isVisibleForState(stateName: String?): Boolean {
        if (stateName.isNullOrBlank()) return false
        val normalized = stateName.trim().lowercase()
        return normalized in VISIBLE_BASE_STATES || normalized.startsWith("walk_")
    }

    fun computeAnchor(
        left: Float,
        top: Float,
        right: Float,
        bottom: Float,
        stateName: String,
        facingRight: Boolean = true,
    ): AccessoryAnchor? {
        if (!isVisibleForState(stateName)) return null
        val w = right - left
        val h = bottom - top
        if (!w.isFinite() || !h.isFinite() || w <= 4f || h <= 4f) return null

        val normalized = stateName.trim().lowercase()
        val key = if (normalized.startsWith("walk_")) "walk" else normalized
        val profile = STATE_PROFILES[key] ?: return null

        val direction = if (facingRight) 1f else -1f
        val cx = left + w * (0.5f + profile.xShift * direction)
        val neckCx = left + w * (0.5f + (profile.xShift * 0.65f) * direction)
        val unit = minOf(w, h)

        return AccessoryAnchor(
            headCx = cx,
            headCy = top + h * profile.headY,
            eyeCx = cx,
            eyeCy = top + h * profile.eyeY,
            neckCx = neckCx,
            neckCy = top + h * profile.neckY,
            unit = unit,
            tiltDeg = profile.tiltDeg * direction,
        )
    }
}

/**
 * Allocation-free Android Canvas vector renderer for the 4 unlockable sticker accessories
 * (`bow`, `sunglasses`, `crown`, `santa_hat`).
 */
class AccessoryRenderer {
    private val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val strokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
    }
    private val path = Path()
    private val tempRect = RectF()
    private val tempRect2 = RectF()

    fun draw(
        canvas: Canvas,
        accessoryId: String?,
        targetRect: RectF,
        stateName: String,
        facingRight: Boolean = true,
    ): Boolean {
        val spec = CompanionStatsEngine.getAccessorySpec(accessoryId)
        if (spec.id == "none") return false

        val anchor = AccessoryPlacement.computeAnchor(
            left = targetRect.left,
            top = targetRect.top,
            right = targetRect.right,
            bottom = targetRect.bottom,
            stateName = stateName,
            facingRight = facingRight,
        ) ?: return false

        when (spec.id) {
            "bow" -> drawBow(canvas, anchor)
            "sunglasses" -> drawSunglasses(canvas, anchor)
            "crown" -> drawCrown(canvas, anchor)
            "santa_hat" -> drawSantaHat(canvas, anchor, facingRight)
            else -> return false
        }
        return true
    }

    private fun drawBow(canvas: Canvas, anchor: AccessoryAnchor) {
        val u = anchor.unit
        val wingW = u * 0.135f
        val wingH = u * 0.075f
        val tailH = u * 0.085f
        val tailW = u * 0.045f

        canvas.save()
        canvas.translate(anchor.neckCx, anchor.neckCy)
        canvas.rotate(anchor.tiltDeg * 0.45f)

        fillPaint.color = COLOR_BOW_FILL
        strokePaint.color = COLOR_BOW_OUTLINE
        strokePaint.strokeWidth = maxOf(1.1f, u * 0.011f)

        // Left wing
        path.reset()
        path.moveTo(0f, 0f)
        path.cubicTo(-wingW * 0.55f, -wingH * 1.1f, -wingW * 1.15f, -wingH * 0.75f, -wingW, 0f)
        path.cubicTo(-wingW * 1.15f, wingH * 0.75f, -wingW * 0.55f, wingH * 1.1f, 0f, 0f)
        path.close()
        canvas.drawPath(path, fillPaint)
        canvas.drawPath(path, strokePaint)

        // Right wing
        path.reset()
        path.moveTo(0f, 0f)
        path.cubicTo(wingW * 0.55f, -wingH * 1.1f, wingW * 1.15f, -wingH * 0.75f, wingW, 0f)
        path.cubicTo(wingW * 1.15f, wingH * 0.75f, wingW * 0.55f, wingH * 1.1f, 0f, 0f)
        path.close()
        canvas.drawPath(path, fillPaint)
        canvas.drawPath(path, strokePaint)

        // Left tail
        path.reset()
        path.moveTo(-u * 0.012f, u * 0.015f)
        path.lineTo(-tailW * 1.25f, tailH)
        path.lineTo(-tailW * 0.35f, tailH * 0.85f)
        path.close()
        canvas.drawPath(path, fillPaint)
        canvas.drawPath(path, strokePaint)

        // Right tail
        path.reset()
        path.moveTo(u * 0.012f, u * 0.015f)
        path.lineTo(tailW * 1.25f, tailH)
        path.lineTo(tailW * 0.35f, tailH * 0.85f)
        path.close()
        canvas.drawPath(path, fillPaint)
        canvas.drawPath(path, strokePaint)

        // Center knot
        val knotR = u * 0.028f
        tempRect.set(-knotR, -knotR * 0.9f, knotR, knotR * 0.9f)
        fillPaint.color = COLOR_BOW_KNOT
        canvas.drawOval(tempRect, fillPaint)
        canvas.drawOval(tempRect, strokePaint)

        canvas.restore()
    }

    private fun drawSunglasses(canvas: Canvas, anchor: AccessoryAnchor) {
        val u = anchor.unit
        val lensW = u * 0.125f
        val lensH = u * 0.072f
        val gap = u * 0.032f
        val radius = u * 0.026f

        canvas.save()
        canvas.translate(anchor.eyeCx, anchor.eyeCy)
        canvas.rotate(anchor.tiltDeg * 0.6f)

        tempRect.set(-(gap * 0.5f + lensW), -lensH * 0.5f, -gap * 0.5f, lensH * 0.5f)
        tempRect2.set(gap * 0.5f, -lensH * 0.5f, gap * 0.5f + lensW, lensH * 0.5f)

        fillPaint.color = COLOR_LENS_FILL
        strokePaint.color = COLOR_LENS_FRAME
        strokePaint.strokeWidth = maxOf(1.3f, u * 0.014f)

        canvas.drawRoundRect(tempRect, radius, radius, fillPaint)
        canvas.drawRoundRect(tempRect, radius, radius, strokePaint)
        canvas.drawRoundRect(tempRect2, radius, radius, fillPaint)
        canvas.drawRoundRect(tempRect2, radius, radius, strokePaint)

        // Bridge and temples
        canvas.drawLine(-gap * 0.5f, -lensH * 0.12f, gap * 0.5f, -lensH * 0.12f, strokePaint)
        canvas.drawLine(tempRect.left, -lensH * 0.18f, tempRect.left - u * 0.028f, -lensH * 0.28f, strokePaint)
        canvas.drawLine(tempRect2.right, -lensH * 0.18f, tempRect2.right + u * 0.028f, -lensH * 0.28f, strokePaint)

        // Subtle diagonal sheen
        strokePaint.color = COLOR_LENS_SHEEN
        strokePaint.strokeWidth = maxOf(1.0f, u * 0.010f)
        canvas.drawLine(
            tempRect.left + tempRect.width() * 0.22f,
            tempRect.top + tempRect.height() * 0.25f,
            tempRect.left + tempRect.width() * 0.48f,
            tempRect.top + tempRect.height() * 0.68f,
            strokePaint,
        )
        canvas.drawLine(
            tempRect2.left + tempRect2.width() * 0.22f,
            tempRect2.top + tempRect2.height() * 0.25f,
            tempRect2.left + tempRect2.width() * 0.48f,
            tempRect2.top + tempRect2.height() * 0.68f,
            strokePaint,
        )

        canvas.restore()
    }

    private fun drawCrown(canvas: Canvas, anchor: AccessoryAnchor) {
        val u = anchor.unit
        val w = u * 0.20f
        val h = u * 0.125f

        canvas.save()
        canvas.translate(anchor.headCx, anchor.headCy - u * 0.025f)
        canvas.rotate(anchor.tiltDeg * 0.7f)

        fillPaint.color = COLOR_CROWN_GOLD
        strokePaint.color = COLOR_CROWN_OUTLINE
        strokePaint.strokeWidth = maxOf(1.2f, u * 0.012f)

        path.reset()
        path.moveTo(-w * 0.44f, h * 0.35f)
        path.lineTo(-w * 0.52f, -h * 0.35f)
        path.lineTo(-w * 0.20f, -h * 0.02f)
        path.lineTo(0f, -h * 0.55f)
        path.lineTo(w * 0.20f, -h * 0.02f)
        path.lineTo(w * 0.52f, -h * 0.35f)
        path.lineTo(w * 0.44f, h * 0.35f)
        path.close()
        canvas.drawPath(path, fillPaint)
        canvas.drawPath(path, strokePaint)

        // Base band
        tempRect.set(-w * 0.44f, h * 0.24f, w * 0.44f, h * 0.44f)
        fillPaint.color = COLOR_CROWN_BAND
        val bandR = u * 0.012f
        canvas.drawRoundRect(tempRect, bandR, bandR, fillPaint)
        canvas.drawRoundRect(tempRect, bandR, bandR, strokePaint)

        // Tip pearls
        val pearlR = u * 0.015f
        fillPaint.color = COLOR_CROWN_PEARL
        canvas.drawCircle(-w * 0.52f, -h * 0.38f, pearlR, fillPaint)
        canvas.drawCircle(-w * 0.52f, -h * 0.38f, pearlR, strokePaint)
        canvas.drawCircle(0f, -h * 0.58f, pearlR, fillPaint)
        canvas.drawCircle(0f, -h * 0.58f, pearlR, strokePaint)
        canvas.drawCircle(w * 0.52f, -h * 0.38f, pearlR, fillPaint)
        canvas.drawCircle(w * 0.52f, -h * 0.38f, pearlR, strokePaint)

        // Center ruby
        fillPaint.color = COLOR_CROWN_RUBY
        canvas.drawCircle(0f, h * 0.08f, u * 0.017f, fillPaint)

        canvas.restore()
    }

    private fun drawSantaHat(canvas: Canvas, anchor: AccessoryAnchor, facingRight: Boolean) {
        val u = anchor.unit
        val direction = if (facingRight) 1f else -1f
        val w = u * 0.25f
        val h = u * 0.18f

        canvas.save()
        canvas.translate(anchor.headCx, anchor.headCy - u * 0.015f)
        canvas.rotate(anchor.tiltDeg * 0.65f - 6f * direction)

        fillPaint.color = COLOR_SANTA_RED
        strokePaint.color = COLOR_SANTA_OUTLINE
        strokePaint.strokeWidth = maxOf(1.2f, u * 0.012f)

        path.reset()
        path.moveTo(-w * 0.48f, h * 0.22f)
        path.cubicTo(
            -w * 0.22f,
            -h * 0.72f,
            w * 0.25f * direction,
            -h * 0.88f,
            w * 0.58f * direction,
            -h * 0.22f,
        )
        path.quadTo(w * 0.34f * direction, -h * 0.16f, w * 0.48f, h * 0.22f)
        path.close()
        canvas.drawPath(path, fillPaint)
        canvas.drawPath(path, strokePaint)

        // White fluffy cuff
        tempRect.set(-w * 0.52f, h * 0.10f, w * 0.52f, h * 0.34f)
        fillPaint.color = COLOR_SANTA_WHITE
        strokePaint.color = COLOR_SANTA_TRIM_OUTLINE
        strokePaint.strokeWidth = maxOf(1.0f, u * 0.010f)
        val cuffR = h * 0.12f
        canvas.drawRoundRect(tempRect, cuffR, cuffR, fillPaint)
        canvas.drawRoundRect(tempRect, cuffR, cuffR, strokePaint)

        // Pom-pom
        val pomR = u * 0.032f
        canvas.drawCircle(w * 0.58f * direction, -h * 0.20f, pomR, fillPaint)
        canvas.drawCircle(w * 0.58f * direction, -h * 0.20f, pomR, strokePaint)

        canvas.restore()
    }

    companion object {
        private val COLOR_BOW_FILL = Color.parseColor("#FF6B8B")
        private val COLOR_BOW_KNOT = Color.parseColor("#FF8FA8")
        private val COLOR_BOW_OUTLINE = Color.parseColor("#A83354")

        private val COLOR_LENS_FILL = Color.argb(228, 24, 28, 36)
        private val COLOR_LENS_FRAME = Color.parseColor("#1A1D24")
        private val COLOR_LENS_SHEEN = Color.argb(130, 255, 255, 255)

        private val COLOR_CROWN_GOLD = Color.parseColor("#FFD24C")
        private val COLOR_CROWN_BAND = Color.parseColor("#F4B829")
        private val COLOR_CROWN_OUTLINE = Color.parseColor("#A36E08")
        private val COLOR_CROWN_PEARL = Color.parseColor("#FFF6C9")
        private val COLOR_CROWN_RUBY = Color.parseColor("#E84A5F")

        private val COLOR_SANTA_RED = Color.parseColor("#E03E47")
        private val COLOR_SANTA_OUTLINE = Color.parseColor("#99212A")
        private val COLOR_SANTA_WHITE = Color.parseColor("#FAFBFC")
        private val COLOR_SANTA_TRIM_OUTLINE = Color.parseColor("#D5DCE4")
    }
}
