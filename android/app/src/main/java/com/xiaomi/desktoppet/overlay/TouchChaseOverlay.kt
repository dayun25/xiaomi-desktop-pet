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
import com.xiaomi.desktoppet.engine.DualChaseMode
import com.xiaomi.desktoppet.engine.TouchChasePhase
import com.xiaomi.desktoppet.model.PetManifest
import com.xiaomi.desktoppet.ui.ChaseGameView
import com.xiaomi.desktoppet.ui.ChasePetEntry
import kotlin.math.roundToInt

/**
 * Lightweight descriptor for a cat entering [TouchChaseOverlay].
 */
data class ChaseOverlayPet(
    val manifest: PetManifest,
    val scalePercent: Int,
    val initialCatX: Float? = null,
)

/**
 * Full-screen transparent floating overlay for feather-wand chase & jump-pounce directly over
 * whatever screen/app the user is currently viewing. Supports single-cat and dual-cat
 * (`CO_POUNCE` / `SPECTATOR`) modes with instant HUD switching.
 */
class TouchChaseOverlay(
    private val context: Context,
    private val windowManager: WindowManager,
) {
    private val density = context.resources.displayMetrics.density.coerceAtLeast(1f)
    private var rootView: FrameLayout? = null
    private var chaseView: ChaseGameView? = null
    private var activePetId: String? = null
    private var secondaryPetId: String? = null
    private var activeMode: DualChaseMode = DualChaseMode.CO_POUNCE
    private var onDismissPositionsCallback: ((Map<String, Float>) -> Unit)? = null

    private fun dp(value: Int): Int = (value * density).roundToInt()

    fun isShowing(): Boolean = rootView != null

    fun showingPetId(): String? = activePetId

    fun showingPetIds(): Set<String> {
        val primary = activePetId ?: return emptySet()
        val secondary = secondaryPetId
        return if (secondary != null && activeMode == DualChaseMode.CO_POUNCE) {
            linkedSetOf(primary, secondary)
        } else {
            linkedSetOf(primary)
        }
    }

    fun currentMode(): DualChaseMode = activeMode

    /**
     * Backward-compatible single-cat overload.
     */
    fun show(
        manifest: PetManifest,
        scalePercent: Int,
        initialCatX: Float?,
        topInsetPx: Int,
        bottomInsetPx: Int,
        onDismiss: (petId: String, finalCatX: Float) -> Unit,
    ): Boolean {
        return show(
            primaryPet = ChaseOverlayPet(manifest, scalePercent, initialCatX),
            secondaryPet = null,
            initialMode = DualChaseMode.CO_POUNCE,
            topInsetPx = topInsetPx,
            bottomInsetPx = bottomInsetPx,
            onModeChanged = null,
            onCatchEvent = null,
            onDismiss = { finalPositions ->
                onDismiss(manifest.petId, finalPositions[manifest.petId] ?: (initialCatX ?: 0f))
            },
        )
    }

    /**
     * Extended single/dual-cat overlay entry supporting feather wand + CO_POUNCE/SPECTATOR toggle.
     */
    fun show(
        primaryPet: ChaseOverlayPet,
        secondaryPet: ChaseOverlayPet? = null,
        initialMode: DualChaseMode = DualChaseMode.CO_POUNCE,
        topInsetPx: Int,
        bottomInsetPx: Int,
        onModeChanged: ((DualChaseMode) -> Unit)? = null,
        onCatchEvent: ((petId: String, x: Float, y: Float) -> Unit)? = null,
        onDismiss: (finalPositions: Map<String, Float>) -> Unit,
    ): Boolean {
        dismiss()

        val hasDual = secondaryPet != null
        val startMode = if (hasDual) initialMode else DualChaseMode.CO_POUNCE
        activeMode = startMode

        val primaryName = primaryPet.manifest.petName
        val secondaryName = secondaryPet?.manifest?.petName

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

        val entries = buildList {
            add(
                ChasePetEntry(
                    manifest = primaryPet.manifest,
                    scalePercent = primaryPet.scalePercent,
                    initialCatX = primaryPet.initialCatX,
                    isPrimary = true,
                ),
            )
            if (secondaryPet != null) {
                add(
                    ChasePetEntry(
                        manifest = secondaryPet.manifest,
                        scalePercent = secondaryPet.scalePercent,
                        initialCatX = secondaryPet.initialCatX,
                        isPrimary = false,
                    ),
                )
            }
        }

        val gameView = ChaseGameView(context).apply {
            transparentMode = true
            topSafeInsetPx = (topInsetPx + dp(76)).toFloat()
            bottomSafeInsetPx = (bottomInsetPx + dp(12)).toFloat()
            configurePets(entries, mode = startMode)
            this.onCatchEvent = onCatchEvent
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
            setPadding(dp(12), dp(8), dp(10), dp(8))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(24).toFloat()
                setColor(Color.argb(220, 255, 250, 244))
                setStroke(dp(1), Color.argb(145, 224, 200, 180))
            }
            elevation = dp(6).toFloat()
            isClickable = true
        }

        val textCol = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
                marginEnd = dp(8)
            }
        }

        var lastCatches = 0
        var lastMisses = 0
        var lastPhase = TouchChasePhase.IDLE

        fun formatTitle(): String {
            return if (hasDual && activeMode == DualChaseMode.CO_POUNCE) {
                "🪶 双猫同场 · 抓 $lastCatches · 躲 $lastMisses"
            } else {
                "🪶 逗${primaryName} · 抓 $lastCatches · 躲 $lastMisses"
            }
        }

        fun formatHint(phase: TouchChasePhase): String {
            val subject = if (hasDual && activeMode == DualChaseMode.CO_POUNCE) {
                "两只小猫"
            } else {
                primaryName
            }
            return when (phase) {
                TouchChasePhase.CROUCHING -> "${subject}压低身子蓄力了，快甩开！"
                TouchChasePhase.POUNCING -> "起跳扑羽毛啦！"
                TouchChasePhase.HOLDING -> "抓到羽毛啦！猫爪按住~"
                TouchChasePhase.MISSED -> "躲掉啦！${subject}扑空飞机耳中~"
                TouchChasePhase.FALLING -> "落回地面中~"
                TouchChasePhase.RELEASED -> "松爪放行，飘出小心心~"
                TouchChasePhase.CHASING, TouchChasePhase.WAITING -> "${subject}正在追羽毛逗猫棒…"
                TouchChasePhase.IDLE -> if (hasDual && activeMode == DualChaseMode.SPECTATOR && secondaryName != null) {
                    "${secondaryName}正在侧边探头围观~"
                } else {
                    "按住滑动晃动羽毛逗猫棒，起跳时可躲开~"
                }
            }
        }

        val tvStats = TextView(context).apply {
            text = formatTitle()
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#3B2E28"))
            maxLines = 1
        }
        val tvHint = TextView(context).apply {
            text = formatHint(TouchChasePhase.IDLE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 10.5f)
            setTextColor(Color.parseColor("#7A685E"))
            maxLines = 1
        }
        textCol.addView(tvStats)
        textCol.addView(tvHint)
        hudBar.addView(textCol)

        // Dual-cat mode segmented pill toggle: 「同场扑」 / 「围观」
        if (hasDual) {
            val toggleContainer = LinearLayout(context).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(dp(2), dp(2), dp(2), dp(2))
                background = GradientDrawable().apply {
                    shape = GradientDrawable.RECTANGLE
                    cornerRadius = dp(16).toFloat()
                    setColor(Color.argb(180, 240, 228, 215))
                }
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                ).apply {
                    marginEnd = dp(6)
                }
            }

            fun styleSegment(view: TextView, selected: Boolean) {
                view.setTextColor(if (selected) Color.WHITE else Color.parseColor("#6F5D52"))
                view.setTypeface(null, if (selected) Typeface.BOLD else Typeface.NORMAL)
                view.background = GradientDrawable().apply {
                    shape = GradientDrawable.RECTANGLE
                    cornerRadius = dp(14).toFloat()
                    setColor(if (selected) Color.parseColor("#E3965A") else Color.TRANSPARENT)
                }
            }

            val btnCoPounce = TextView(context).apply {
                text = "同场扑"
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f)
                setPadding(dp(8), dp(5), dp(8), dp(5))
            }
            val btnSpectator = TextView(context).apply {
                text = "围观"
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f)
                setPadding(dp(8), dp(5), dp(8), dp(5))
            }

            fun refreshToggleUi() {
                styleSegment(btnCoPounce, activeMode == DualChaseMode.CO_POUNCE)
                styleSegment(btnSpectator, activeMode == DualChaseMode.SPECTATOR)
                tvStats.text = formatTitle()
                tvHint.text = formatHint(lastPhase)
            }

            fun switchMode(targetMode: DualChaseMode) {
                if (activeMode == targetMode) return
                activeMode = targetMode
                gameView.setDualMode(targetMode)
                refreshToggleUi()
                onModeChanged?.invoke(targetMode)
            }

            btnCoPounce.setOnClickListener { switchMode(DualChaseMode.CO_POUNCE) }
            btnSpectator.setOnClickListener { switchMode(DualChaseMode.SPECTATOR) }
            refreshToggleUi()

            toggleContainer.addView(btnCoPounce)
            toggleContainer.addView(btnSpectator)
            hudBar.addView(toggleContainer)
        }

        val btnExit = TextView(context).apply {
            text = "退出"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.WHITE)
            setPadding(dp(11), dp(6), dp(11), dp(6))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(16).toFloat()
                setColor(Color.parseColor("#E87A64"))
            }
            setOnClickListener { dismiss() }
        }
        hudBar.addView(btnExit)

        val hudParams = FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT,
            FrameLayout.LayoutParams.WRAP_CONTENT,
            Gravity.TOP or Gravity.CENTER_HORIZONTAL,
        ).apply {
            leftMargin = dp(12)
            rightMargin = dp(12)
            topMargin = topInsetPx + dp(10)
        }
        root.addView(hudBar, hudParams)

        gameView.onStatsChanged = { catches, misses, phase ->
            lastCatches = catches
            lastMisses = misses
            lastPhase = phase
            tvStats.text = formatTitle()
            tvHint.text = formatHint(phase)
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
            activePetId = primaryPet.manifest.petId
            secondaryPetId = secondaryPet?.manifest?.petId
            onDismissPositionsCallback = onDismiss
            gameView.startLoop()
            return true
        } catch (_: Exception) {
            gameView.cancelImmediately()
            rootView = null
            chaseView = null
            activePetId = null
            secondaryPetId = null
            onDismissPositionsCallback = null
            return false
        }
    }

    fun dismiss() {
        val view = rootView ?: return
        val game = chaseView
        val cb = onDismissPositionsCallback
        val finalPositions = game?.currentCatPositions() ?: emptyMap()

        rootView = null
        chaseView = null
        activePetId = null
        secondaryPetId = null
        onDismissPositionsCallback = null

        game?.cancelImmediately()
        try {
            windowManager.removeView(view)
        } catch (_: Exception) {
        }
        cb?.invoke(finalPositions)
    }
}
