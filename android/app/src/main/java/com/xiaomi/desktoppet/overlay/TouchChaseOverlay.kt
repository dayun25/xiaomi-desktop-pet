package com.xiaomi.desktoppet.overlay

import android.content.Context
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.util.TypedValue
import android.view.Gravity
import android.view.KeyEvent
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import com.xiaomi.desktoppet.engine.TouchChasePhase
import com.xiaomi.desktoppet.model.PetManifest
import com.xiaomi.desktoppet.ui.ChaseGameView
import kotlin.math.roundToInt

/**
 * Full-screen transparent floating overlay for fingertip chase & jump-pounce directly over
 * whatever screen/app the user is currently viewing (replaces standalone ChaseGameActivity).
 */
class TouchChaseOverlay(
    private val context: Context,
    private val windowManager: WindowManager,
) {
    private val density = context.resources.displayMetrics.density.coerceAtLeast(1f)
    private var rootView: FrameLayout? = null
    private var chaseView: ChaseGameView? = null
    private var activePetId: String? = null
    private var onDismissCallback: ((petId: String, finalCatX: Float) -> Unit)? = null

    private fun dp(value: Int): Int = (value * density).roundToInt()

    fun isShowing(): Boolean = rootView != null

    fun showingPetId(): String? = activePetId

    fun show(
        manifest: PetManifest,
        scalePercent: Int,
        initialCatX: Float?,
        topInsetPx: Int,
        bottomInsetPx: Int,
        onDismiss: (petId: String, finalCatX: Float) -> Unit,
    ) {
        dismiss()

        val petName = manifest.petName
        val root = object : FrameLayout(context) {
            override fun dispatchKeyEvent(event: KeyEvent): Boolean {
                if (event.keyCode == KeyEvent.KEYCODE_BACK && event.action == KeyEvent.ACTION_UP) {
                    dismiss()
                    return true
                }
                return super.dispatchKeyEvent(event)
            }
        }.apply {
            setBackgroundColor(Color.TRANSPARENT)
            isFocusable = true
            isFocusableInTouchMode = true
        }

        val gameView = ChaseGameView(context).apply {
            transparentMode = true
            topSafeInsetPx = (topInsetPx + dp(72)).toFloat()
            bottomSafeInsetPx = (bottomInsetPx + dp(12)).toFloat()
            configurePet(manifest, scalePercent, initialCatX = initialCatX)
        }
        root.addView(
            gameView,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT,
            ),
        )

        // Sleek floating top glass pill HUD (does not obscure screen content underneath)
        val hudBar = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(14), dp(8), dp(10), dp(8))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(24).toFloat()
                setColor(Color.argb(215, 255, 250, 244))
                setStroke(dp(1), Color.argb(140, 224, 200, 180))
            }
            elevation = dp(6).toFloat()
            isClickable = true
        }

        val textCol = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
                marginEnd = dp(10)
            }
        }
        val tvStats = TextView(context).apply {
            text = "🐾 逗${petName}中 · 抓到 0 · 躲开 0"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#3B2E28"))
        }
        val tvHint = TextView(context).apply {
            text = "按住屏幕任意处滑动逗猫，起跳时可躲开~"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
            setTextColor(Color.parseColor("#7A685E"))
        }
        textCol.addView(tvStats)
        textCol.addView(tvHint)

        val btnExit = TextView(context).apply {
            text = "退出逗猫"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.WHITE)
            setPadding(dp(12), dp(6), dp(12), dp(6))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(16).toFloat()
                setColor(Color.parseColor("#E87A64"))
            }
            setOnClickListener { dismiss() }
        }

        hudBar.addView(textCol)
        hudBar.addView(btnExit)

        val hudParams = FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT,
            FrameLayout.LayoutParams.WRAP_CONTENT,
            Gravity.TOP or Gravity.CENTER_HORIZONTAL,
        ).apply {
            leftMargin = dp(16)
            rightMargin = dp(16)
            topMargin = topInsetPx + dp(10)
        }
        root.addView(hudBar, hudParams)

        gameView.onStatsChanged = { catches, misses, phase ->
            tvStats.text = "🐾 逗${petName}中 · 抓到 $catches · 躲开 $misses"
            tvHint.text = when (phase) {
                TouchChasePhase.CROUCHING -> "${petName}压低身子蓄力了，快躲！"
                TouchChasePhase.POUNCING -> "起跳扑过来啦！"
                TouchChasePhase.HOLDING -> "抓到啦！猫爪按住指尖~"
                TouchChasePhase.MISSED -> "躲掉啦！${petName}扑空飞机耳中~"
                TouchChasePhase.FALLING -> "落回地面中~"
                TouchChasePhase.RELEASED -> "松爪放行，飘出小心心~"
                TouchChasePhase.CHASING, TouchChasePhase.WAITING -> "${petName}正在锁定你的指尖…"
                TouchChasePhase.IDLE -> "按住屏幕任意处滑动逗猫，起跳时可躲开~"
            }
        }

        val wmParams = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT,
        )

        try {
            windowManager.addView(root, wmParams)
            root.requestFocus()
            rootView = root
            chaseView = gameView
            activePetId = manifest.petId
            onDismissCallback = onDismiss
            gameView.startLoop()
        } catch (_: Exception) {
            gameView.cancelImmediately()
            rootView = null
            chaseView = null
            activePetId = null
            onDismissCallback = null
        }
    }

    fun dismiss() {
        val view = rootView ?: return
        val game = chaseView
        val petId = activePetId
        val cb = onDismissCallback
        val finalX = game?.currentCatX() ?: 0f

        rootView = null
        chaseView = null
        activePetId = null
        onDismissCallback = null

        game?.cancelImmediately()
        try {
            windowManager.removeView(view)
        } catch (_: Exception) {
        }
        if (petId != null && cb != null) {
            cb(petId, finalX)
        }
    }
}
