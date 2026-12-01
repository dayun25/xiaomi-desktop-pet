package com.xiaomi.desktoppet.overlay

import android.content.Context
import android.graphics.PixelFormat
import android.os.Handler
import android.os.Looper
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.widget.TextView
import androidx.core.content.ContextCompat
import com.xiaomi.desktoppet.R
import com.xiaomi.desktoppet.engine.ScreenBounds
import kotlin.math.roundToInt

class BubbleOverlayController(
    private val context: Context,
    private val windowManager: WindowManager,
) {
    private val handler = Handler(Looper.getMainLooper())
    private val density = context.resources.displayMetrics.density

    private val textView = TextView(context).apply {
        background = ContextCompat.getDrawable(context, R.drawable.bg_bubble)
        setTextColor(ContextCompat.getColor(context, R.color.text_primary))
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
        gravity = Gravity.CENTER
        maxWidth = (220f * density).roundToInt()
        val padH = (12f * density).roundToInt()
        val padV = (7f * density).roundToInt()
        setPadding(padH, padV, padH, padV)
        elevation = 4f * density
    }

    private val layoutParams = WindowManager.LayoutParams(
        WindowManager.LayoutParams.WRAP_CONTENT,
        WindowManager.LayoutParams.WRAP_CONTENT,
        WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
            WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
            WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
        PixelFormat.TRANSLUCENT,
    ).apply {
        gravity = Gravity.TOP or Gravity.START
    }

    private var attached = false
    private var visible = false

    private val hideRunnable = Runnable {
        hide()
    }

    fun show(
        message: String,
        petX: Int,
        petY: Int,
        petWidth: Int,
        bounds: ScreenBounds,
        durationMs: Long = 3200L,
    ) {
        if (message.isBlank()) return
        handler.removeCallbacks(hideRunnable)
        textView.text = message
        textView.alpha = 1f

        val maxWSpec = View.MeasureSpec.makeMeasureSpec(
            (220f * density).roundToInt(),
            View.MeasureSpec.AT_MOST,
        )
        val unSpec = View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED)
        textView.measure(maxWSpec, unSpec)

        updatePosition(petX, petY, petWidth, bounds)

        if (!attached) {
            try {
                windowManager.addView(textView, layoutParams)
                attached = true
                visible = true
            } catch (_: Exception) {
                attached = false
                visible = false
                return
            }
        } else {
            textView.visibility = View.VISIBLE
            visible = true
            try {
                windowManager.updateViewLayout(textView, layoutParams)
            } catch (_: Exception) {
            }
        }

        handler.postDelayed(hideRunnable, durationMs.coerceAtLeast(1000L))
    }

    fun reposition(petX: Int, petY: Int, petWidth: Int, bounds: ScreenBounds) {
        if (!attached || !visible) return
        updatePosition(petX, petY, petWidth, bounds)
        try {
            windowManager.updateViewLayout(textView, layoutParams)
        } catch (_: Exception) {
        }
    }

    private fun updatePosition(petX: Int, petY: Int, petWidth: Int, bounds: ScreenBounds) {
        val bubbleW = textView.measuredWidth.coerceAtLeast((80f * density).roundToInt())
        val bubbleH = textView.measuredHeight.coerceAtLeast((32f * density).roundToInt())
        val margin = (6f * density).roundToInt()

        val targetX = petX + petWidth / 2 - bubbleW / 2
        val targetY = petY - bubbleH + (4f * density).roundToInt()

        val minX = bounds.left + margin
        val maxX = maxOf(minX, bounds.right - bubbleW - margin)
        val minY = bounds.top + margin
        val maxY = maxOf(minY, bounds.bottom - bubbleH - margin)

        layoutParams.x = targetX.coerceIn(minX, maxX)
        layoutParams.y = targetY.coerceIn(minY, maxY)
    }

    fun hide() {
        handler.removeCallbacks(hideRunnable)
        visible = false
        if (attached) {
            textView.visibility = View.GONE
        }
    }

    fun destroy() {
        handler.removeCallbacks(hideRunnable)
        visible = false
        if (attached) {
            try {
                windowManager.removeView(textView)
            } catch (_: Exception) {
            }
            attached = false
        }
    }
}
