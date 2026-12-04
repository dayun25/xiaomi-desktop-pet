package com.xiaomi.desktoppet.engine

import kotlin.math.abs
import kotlin.math.roundToInt

data class DuoSplitScaleMeshSpec(
    val winWidthPx: Int,
    val winHeightPx: Int,
    val relLeft: Float,
    val relRight: Float,
    val isIdentity: Boolean,
    val floorY: Float,
    val meshCols: Int,
    val verts: FloatArray,
)

object DuoSplitScaleMesh {
    const val DEFAULT_MESH_COLS = 24
    const val DEFAULT_BLEND_HALF_WIDTH = 0.14f
    const val DEFAULT_FLOOR_V = 246f / 256f
    const val MIN_REL_SCALE = 0.70f
    const val MAX_REL_SCALE = 1.30f
    const val IDENTITY_EPS = 0.015f

    fun resolveDuoLeftRightScales(
        primaryId: String,
        scalePctPrimary: Int,
        partnerId: String,
        scalePctPartner: Int,
    ): Pair<Int, Int> {
        val p = primaryId.trim().lowercase()
        val q = partnerId.trim().lowercase()
        return when {
            p == "xiaohui" && q == "xiaomi" -> scalePctPartner to scalePctPrimary
            p == "xiaomi" && q == "xiaohui" -> scalePctPrimary to scalePctPartner
            else -> scalePctPrimary to scalePctPartner
        }
    }

    fun compute(
        baseWidthPx: Float,
        baseHeightPx: Float,
        leftScalePct: Int,
        rightScalePct: Int,
        meshCols: Int = DEFAULT_MESH_COLS,
        blendHalfWidth: Float = DEFAULT_BLEND_HALF_WIDTH,
        floorV: Float = DEFAULT_FLOOR_V,
        centerPlateauHalf: Float = 0f,
    ): DuoSplitScaleMeshSpec {
        val safeW = baseWidthPx.coerceAtLeast(32f)
        val safeH = baseHeightPx.coerceAtLeast(32f)
        val cols = meshCols.coerceAtLeast(2)
        val fv = floorV.coerceIn(0.5f, 0.995f)
        val bhw = blendHalfWidth.coerceIn(0.02f, 0.45f)
        val plateau = centerPlateauHalf.coerceIn(0f, 0.18f)

        var relL: Float
        var relR: Float
        if (leftScalePct <= 0 || rightScalePct <= 0) {
            relL = 1f
            relR = 1f
        } else {
            val avg = (leftScalePct + rightScalePct) * 0.5f
            relL = (leftScalePct / avg).coerceIn(MIN_REL_SCALE, MAX_REL_SCALE)
            relR = (rightScalePct / avg).coerceIn(MIN_REL_SCALE, MAX_REL_SCALE)
        }

        val isIdentity = abs(relL - relR) < IDENTITY_EPS
        if (isIdentity) {
            relL = 1f
            relR = 1f
        }

        val maxRel = maxOf(1f, relL, relR)
        val winW = safeW.roundToInt().coerceAtLeast(32)
        val winH = (safeH * maxRel).roundToInt().coerceAtLeast(32)
        val floorY = winH.toFloat() - (1f - fv) * safeH * maxRel

        fun relAt(u: Float): Float {
            if (plateau > 0f) {
                val pLeft = 0.5f - plateau
                val pRight = 0.5f + plateau
                return when {
                    u <= pLeft -> {
                        val t = ((u - (pLeft - bhw)) / bhw).coerceIn(0f, 1f)
                        val smooth = t * t * (3f - 2f * t)
                        relL + (1f - relL) * smooth
                    }
                    u >= pRight -> {
                        val t = ((u - pRight) / bhw).coerceIn(0f, 1f)
                        val smooth = t * t * (3f - 2f * t)
                        1f + (relR - 1f) * smooth
                    }
                    else -> 1f
                }
            }
            val t = ((u - (0.5f - bhw)) / (2f * bhw)).coerceIn(0f, 1f)
            val smooth = t * t * (3f - 2f * t)
            return relL + (relR - relL) * smooth
        }

        val count = cols + 1
        val rels = FloatArray(count)
        val cumX = FloatArray(count)
        for (i in 0..cols) {
            val u = i.toFloat() / cols.toFloat()
            rels[i] = relAt(u)
            if (i > 0) {
                val du = 1f / cols.toFloat()
                cumX[i] = cumX[i - 1] + 0.5f * (rels[i - 1] + rels[i]) * du
            }
        }
        val totalX = cumX[cols].coerceAtLeast(1e-6f)

        // Android drawBitmapMesh(meshWidth=cols, meshHeight=1): 2 rows * (cols + 1) vertices * 2 floats
        val verts = FloatArray(count * 2 * 2)
        val row1Offset = count * 2
        for (i in 0..cols) {
            val s = rels[i]
            val dx = (cumX[i] / totalX) * winW.toFloat()
            val yTop = (floorY - fv * safeH * s).coerceIn(0f, winH.toFloat())
            val yBot = (floorY + (1f - fv) * safeH * s).coerceIn(0f, winH.toFloat())
            verts[i * 2] = dx
            verts[i * 2 + 1] = yTop
            verts[row1Offset + i * 2] = dx
            verts[row1Offset + i * 2 + 1] = yBot
        }

        return DuoSplitScaleMeshSpec(
            winWidthPx = winW,
            winHeightPx = winH,
            relLeft = relL,
            relRight = relR,
            isIdentity = isIdentity,
            floorY = floorY,
            meshCols = cols,
            verts = verts,
        )
    }
}
