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
import android.widget.ScrollView
import android.widget.SeekBar
import android.widget.TextView
import androidx.core.content.ContextCompat
import com.xiaomi.desktoppet.R
import com.xiaomi.desktoppet.engine.HideStage
import com.xiaomi.desktoppet.engine.PomodoroPhase
import com.xiaomi.desktoppet.model.PetInstanceConfig
import kotlin.math.roundToInt

class QuickMenuOverlay(
    private val context: Context,
    private val windowManager: WindowManager,
    private val callbacks: Callbacks,
) {
    interface Callbacks {
        fun onFeed(petId: String, snackType: String)
        fun onSelectPose(petId: String, stateKey: String)
        fun onTogglePomodoro()
        fun onToggleWaterReminder()
        fun onSelectScalePercent(petId: String, scalePercent: Int)
        fun onHideToEdge(petId: String)
        fun onHideToTop(petId: String)
        fun onHideToCorner(petId: String)
        fun onRecallPet(petId: String)
        fun onToggleLowDisturbance()
        fun onToggleTouchInteractive()
        fun onStartTouchChase(petId: String)
        fun onTriggerDuoInteraction()
        fun onSetPetVisible(petId: String, visible: Boolean)
        fun onOpenSettings()
        fun onStopService()
    }

    private var rootView: FrameLayout? = null
    private val density = context.resources.displayMetrics.density

    private fun dp(value: Int): Int = (value * density).roundToInt()

    fun isShowing(): Boolean = rootView != null

    fun show(petId: String, snapshot: PetRuntimeSnapshot) {
        dismiss()
        val pet = snapshot.pet(petId) ?: snapshot.pets.values.firstOrNull() ?: return
        val targetId = pet.petId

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

        val statusSuffix = buildString {
            if (!snapshot.touchInteractive) append(" · 已关闭互动")
            if (pet.hideStage != HideStage.NONE) append(" · 躲藏中")
        }

        val title = TextView(context).apply {
            text = "${pet.petName}快捷菜单$statusSuffix"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 16f)
            setTypeface(null, Typeface.BOLD)
            setTextColor(ContextCompat.getColor(context, R.color.text_primary))
        }
        val stats = TextView(context).apply {
            val s = pet.petState
            text = "心情 ${s.mood}  ·  饱食 ${s.hunger}  ·  亲密 ${s.affection}  ·  当前：${pet.currentStateLabel}"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
            setTextColor(ContextCompat.getColor(context, R.color.text_secondary))
            setPadding(0, dp(3), 0, dp(10))
        }
        card.addView(title)
        card.addView(stats)

        // Feed & Play row
        card.addView(sectionLabel("投喂与玩耍"))
        card.addView(
            actionRow(
                listOf(
                    "🐟 小鱼干" to { dismiss(); callbacks.onFeed(targetId, "fish") },
                    "🍡 猫条" to { dismiss(); callbacks.onFeed(targetId, "treat") },
                    "🥒 黄瓜粒" to { dismiss(); callbacks.onFeed(targetId, "cucumber") },
                    "🐾 追指尖" to { dismiss(); callbacks.onStartTouchChase(targetId) },
                ),
                primary = true,
            ),
        )
        if (snapshot.pets.size >= 2) {
            card.addView(
                actionRow(
                    listOf(
                        "💕 双猫互动" to { dismiss(); callbacks.onTriggerDuoInteraction() },
                    ),
                    primary = true,
                ),
            )
        }

        // Pose grid
        card.addView(sectionLabel("切换姿势"))
        val posesRow1 = listOf(
            "发呆" to "stand",
            "散步" to "walk_right",
            "睡觉" to "sleep",
            "生闷气" to "sulk",
        )
        val posesRow2 = listOf(
            "守嘴" to "beg",
            "舔毛" to "groom",
            "打闹" to "play_fight",
        )
        val posesRow3 = listOf(
            "枕小枕头" to "easter_pillow",
            "大字趴" to "easter_sploot",
            "翻肚皮" to "easter_belly",
        )
        card.addView(chipRow(posesRow1, pet.currentState) { key ->
            dismiss()
            callbacks.onSelectPose(targetId, key)
        })
        card.addView(chipRow(posesRow2, pet.currentState) { key ->
            dismiss()
            callbacks.onSelectPose(targetId, key)
        })
        card.addView(chipRow(posesRow3, pet.currentState) { key ->
            dismiss()
            callbacks.onSelectPose(targetId, key)
        })

        // Scale slider (Block 05: 体型调整 0%..200%, step 1%)
        val currentPercent = pet.instanceConfig.scalePercent
        val scaleHeaderRow = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(4), 0, dp(2))
        }
        val scaleTitle = TextView(context).apply {
            text = "体型调整（${pet.petName}）"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            setTextColor(ContextCompat.getColor(context, R.color.text_secondary))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        val scaleReadout = TextView(context).apply {
            text = "$currentPercent%"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
            setTypeface(null, Typeface.BOLD)
            setTextColor(ContextCompat.getColor(context, R.color.text_primary))
        }
        scaleHeaderRow.addView(scaleTitle)
        scaleHeaderRow.addView(scaleReadout)
        card.addView(scaleHeaderRow)

        val seekBar = SeekBar(context).apply {
            max = PetInstanceConfig.MAX_SCALE_PERCENT
            progress = currentPercent.coerceIn(
                PetInstanceConfig.MIN_SCALE_PERCENT,
                PetInstanceConfig.MAX_SCALE_PERCENT,
            )
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT,
            ).apply { bottomMargin = dp(8) }
            setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onProgressChanged(sb: SeekBar?, progress: Int, fromUser: Boolean) {
                    scaleReadout.text = "$progress%"
                    if (fromUser) {
                        callbacks.onSelectScalePercent(targetId, progress)
                    }
                }

                override fun onStartTrackingTouch(sb: SeekBar?) = Unit

                override fun onStopTrackingTouch(sb: SeekBar?) {
                    val value = sb?.progress ?: return
                    if (value == 0) {
                        dismiss()
                    }
                }
            })
        }
        card.addView(seekBar)

        // Edge hide & interaction row
        card.addView(sectionLabel("位置与互动"))
        val interactiveLabel = if (snapshot.touchInteractive) "🐾 关闭互动（不挡手）" else "🐾 开启互动"
        card.addView(
            actionRow(
                listOf(
                    "🧱 贴边" to { dismiss(); callbacks.onHideToEdge(targetId) },
                    "⬆️ 顶边" to { dismiss(); callbacks.onHideToTop(targetId) },
                    "🌙 角落" to { dismiss(); callbacks.onHideToCorner(targetId) },
                    "📍 召唤" to { dismiss(); callbacks.onRecallPet(targetId) },
                ),
                primary = false,
            ),
        )
        card.addView(
            actionRow(
                listOf(
                    interactiveLabel to { dismiss(); callbacks.onToggleTouchInteractive() },
                ),
                primary = false,
            ),
        )

        // Companion tools
        card.addView(sectionLabel("陪伴小工具"))
        val pomoLabel = when (snapshot.pomodoroPhase) {
            PomodoroPhase.WORK -> "🍅 取消番茄钟（专注 ${snapshot.pomodoroRemainingMin}m）"
            PomodoroPhase.BREAK -> "🍅 取消番茄钟（休息 ${snapshot.pomodoroRemainingMin}m）"
            PomodoroPhase.IDLE -> "🍅 番茄钟 (${snapshot.appConfig.pomodoroWorkMin}/${snapshot.appConfig.pomodoroBreakMin}m)"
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

        // Utility row
        card.addView(
            actionRow(
                listOf(
                    "⚙️ 主面板" to { dismiss(); callbacks.onOpenSettings() },
                    "🙈 隐藏${pet.petName}" to { dismiss(); callbacks.onSetPetVisible(targetId, false) },
                    "🙈 隐藏全部" to { dismiss(); callbacks.onStopService() },
                ),
                primary = false,
            ),
        )

        val scroll = ScrollView(context).apply {
            overScrollMode = ScrollView.OVER_SCROLL_NEVER
            addView(card)
        }

        val cardParams = FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT,
            FrameLayout.LayoutParams.WRAP_CONTENT,
            Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL,
        ).apply {
            leftMargin = dp(16)
            rightMargin = dp(16)
            topMargin = dp(48)
            bottomMargin = dp(24)
        }
        backdrop.addView(scroll, cardParams)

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
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                setPadding(dp(6), dp(9), dp(6), dp(9))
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
                    if (idx > 0) marginStart = dp(6)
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
        setPadding(dp(6), dp(8), dp(6), dp(8))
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
