package com.xiaomi.desktoppet.overlay

import android.content.Context
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.util.TypedValue
import android.view.Gravity
import android.view.KeyEvent
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.content.ContextCompat
import com.xiaomi.desktoppet.R
import com.xiaomi.desktoppet.engine.PomodoroPhase
import com.xiaomi.desktoppet.model.PetConfig
import kotlin.math.abs
import kotlin.math.roundToInt

class QuickMenuOverlay(
    private val context: Context,
    private val windowManager: WindowManager,
    private val callbacks: Callbacks,
) {
    interface Callbacks {
        fun onFeed(snackType: String)
        fun onSelectPose(stateKey: String)
        fun onTogglePomodoro()
        fun onToggleWaterReminder()
        fun onSelectScale(scale: Float)
        fun onRecallCorner()
        fun onOpenSettings()
        fun onHidePet()
    }

    private var rootView: FrameLayout? = null
    private val density = context.resources.displayMetrics.density

    private fun dp(value: Int): Int = (value * density).roundToInt()

    fun isShowing(): Boolean = rootView != null

    fun show(snapshot: PetRuntimeSnapshot) {
        dismiss()

        val backdrop = object : FrameLayout(context) {
            override fun dispatchKeyEvent(event: KeyEvent): Boolean {
                if (event.keyCode == KeyEvent.KEYCODE_BACK && event.action == KeyEvent.ACTION_UP) {
                    dismiss()
                    return true
                }
                return super.dispatchKeyEvent(event)
            }
        }.apply {
            setBackgroundColor(Color.argb(115, 36, 28, 24))
            isFocusable = true
            isFocusableInTouchMode = true
            setOnClickListener { dismiss() }
        }

        val card = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            background = ContextCompat.getDrawable(context, R.drawable.bg_card)
            setPadding(dp(18), dp(16), dp(18), dp(16))
            elevation = dp(10).toFloat()
            isClickable = true
        }

        // Header
        val title = TextView(context).apply {
            text = "小咪快捷菜单"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 16f)
            setTypeface(null, Typeface.BOLD)
            setTextColor(ContextCompat.getColor(context, R.color.text_primary))
        }
        val stats = TextView(context).apply {
            val s = snapshot.petState
            text = "心情 ${s.mood}  ·  饱食 ${s.hunger}  ·  亲密 ${s.affection}  ·  当前：${snapshot.currentStateLabel}"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
            setTextColor(ContextCompat.getColor(context, R.color.text_secondary))
            setPadding(0, dp(3), 0, dp(12))
        }
        card.addView(title)
        card.addView(stats)

        // Feed row
        card.addView(sectionLabel("投喂小零食"))
        card.addView(
            actionRow(
                listOf(
                    "🐟 喂小鱼干" to { dismiss(); callbacks.onFeed("fish") },
                    "🍡 喂猫条" to { dismiss(); callbacks.onFeed("treat") },
                ),
                primary = true,
            ),
        )

        // Pose grid (2 rows)
        card.addView(sectionLabel("切换姿势"))
        val posesRow1 = listOf(
            "发呆" to "stand",
            "散步" to "walk_right",
            "睡觉" to "sleep",
            "生闷气" to "sulk",
        )
        val posesRow2 = listOf(
            "枕小枕头" to "easter_pillow",
            "大字趴" to "easter_sploot",
            "翻肚皮" to "easter_belly",
        )
        card.addView(chipRow(posesRow1, snapshot.currentState) { key ->
            dismiss()
            callbacks.onSelectPose(key)
        })
        card.addView(chipRow(posesRow2, snapshot.currentState) { key ->
            dismiss()
            callbacks.onSelectPose(key)
        })

        // Companion tools
        card.addView(sectionLabel("陪伴小工具"))
        val pomoLabel = when (snapshot.pomodoroPhase) {
            PomodoroPhase.WORK -> "🍅 取消番茄钟（专注 ${snapshot.pomodoroRemainingMin}m）"
            PomodoroPhase.BREAK -> "🍅 取消番茄钟（休息 ${snapshot.pomodoroRemainingMin}m）"
            PomodoroPhase.IDLE -> "🍅 番茄钟 (${snapshot.config.pomodoroWorkMin}/${snapshot.config.pomodoroBreakMin}m)"
        }
        val waterLabel = if (snapshot.waterEnabled) "💧 喝水提醒：已开" else "💧 喝水提醒：未开"
        card.addView(
            actionRow(
                listOf(
                    pomoLabel to { dismiss(); callbacks.onTogglePomodoro() },
                    waterLabel to { dismiss(); callbacks.onToggleWaterReminder() },
                ),
                primary = false,
            ),
        )

        // Scale row
        card.addView(sectionLabel("缩放大小"))
        val scaleRow = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT,
            ).apply { bottomMargin = dp(10) }
        }
        PetConfig.SUPPORTED_SCALES.forEachIndexed { idx, factor ->
            val selected = abs(snapshot.config.scale - factor) < 0.02f
            val label = if (factor == 1.0f) "1x" else "${factor}x"
            scaleRow.addView(
                makeChip(label, selected, addStartMargin = idx > 0) {
                    dismiss()
                    callbacks.onSelectScale(factor)
                },
            )
        }
        card.addView(scaleRow)

        // Utility row
        card.addView(
            actionRow(
                listOf(
                    "📍 召回角落" to { dismiss(); callbacks.onRecallCorner() },
                    "⚙️ 主面板" to { dismiss(); callbacks.onOpenSettings() },
                    "🌙 收起" to { dismiss(); callbacks.onHidePet() },
                ),
                primary = false,
            ),
        )

        val cardParams = FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT,
            FrameLayout.LayoutParams.WRAP_CONTENT,
            Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL,
        ).apply {
            leftMargin = dp(16)
            rightMargin = dp(16)
            bottomMargin = dp(28)
        }
        backdrop.addView(card, cardParams)

        val wmParams = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT,
        )

        try {
            windowManager.addView(backdrop, wmParams)
            backdrop.requestFocus()
            rootView = backdrop
        } catch (_: Exception) {
            rootView = null
        }
    }

    private fun sectionLabel(text: String): TextView = TextView(context).apply {
        this.text = text
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
        setTextColor(ContextCompat.getColor(context, R.color.text_secondary))
        setPadding(0, dp(4), 0, dp(6))
    }

    private fun actionRow(
        items: List<Pair<String, () -> Unit>>,
        primary: Boolean,
    ): LinearLayout = LinearLayout(context).apply {
        orientation = LinearLayout.HORIZONTAL
        layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { bottomMargin = dp(8) }

        items.forEachIndexed { idx, (label, onClick) ->
            val btn = TextView(context).apply {
                text = label
                gravity = Gravity.CENTER
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
                setPadding(dp(8), dp(10), dp(8), dp(10))
                background = ContextCompat.getDrawable(
                    context,
                    if (primary) R.drawable.bg_pill_button_secondary else R.drawable.bg_chip_normal,
                )
                setTextColor(ContextCompat.getColor(context, R.color.text_primary))
                setOnClickListener { onClick() }
                layoutParams = LinearLayout.LayoutParams(
                    0,
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                    1f,
                ).apply {
                    if (idx > 0) marginStart = dp(8)
                }
            }
            addView(btn)
        }
    }

    private fun chipRow(
        items: List<Pair<String, String>>,
        activeState: String,
        onSelect: (String) -> Unit,
    ): LinearLayout = LinearLayout(context).apply {
        orientation = LinearLayout.HORIZONTAL
        layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { bottomMargin = dp(8) }

        items.forEachIndexed { idx, (label, key) ->
            val selected = key == activeState || (key == "walk_right" && activeState == "walk_left")
            addView(
                makeChip(label, selected, addStartMargin = idx > 0) {
                    onSelect(key)
                },
            )
        }
    }

    private fun makeChip(
        label: String,
        selected: Boolean,
        addStartMargin: Boolean = true,
        onClick: () -> Unit,
    ): TextView = TextView(context).apply {
        text = label
        gravity = Gravity.CENTER
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
        setPadding(dp(6), dp(9), dp(6), dp(9))
        background = ContextCompat.getDrawable(
            context,
            if (selected) R.drawable.bg_chip_selected else R.drawable.bg_chip_normal,
        )
        setTextColor(
            ContextCompat.getColor(
                context,
                if (selected) R.color.text_on_primary else R.color.text_primary,
            ),
        )
        setOnClickListener { onClick() }
        layoutParams = LinearLayout.LayoutParams(
            0,
            LinearLayout.LayoutParams.WRAP_CONTENT,
            1f,
        ).apply {
            if (addStartMargin) marginStart = dp(6)
        }
    }

    fun dismiss() {
        val view = rootView ?: return
        rootView = null
        try {
            windowManager.removeView(view)
        } catch (_: Exception) {
        }
    }
}
