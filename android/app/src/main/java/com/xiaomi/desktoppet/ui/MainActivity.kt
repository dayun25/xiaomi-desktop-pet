package com.xiaomi.desktoppet.ui

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.util.TypedValue
import android.view.Gravity
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import com.google.android.material.switchmaterial.SwitchMaterial
import com.xiaomi.desktoppet.R
import com.xiaomi.desktoppet.data.PetPreferencesRepository
import com.xiaomi.desktoppet.engine.PomodoroPhase
import com.xiaomi.desktoppet.model.PetConfig
import com.xiaomi.desktoppet.overlay.PetOverlayService
import com.xiaomi.desktoppet.overlay.PetRuntimeBus
import com.xiaomi.desktoppet.overlay.PetRuntimeSnapshot
import kotlin.math.abs
import kotlin.math.roundToInt

class MainActivity : AppCompatActivity() {

    private lateinit var repository: PetPreferencesRepository

    private lateinit var ivAvatar: ImageView
    private lateinit var tvRunningBadge: TextView
    private lateinit var tvLivePose: TextView
    private lateinit var tvStatMood: TextView
    private lateinit var tvStatHunger: TextView
    private lateinit var tvStatAffection: TextView
    private lateinit var btnTogglePet: TextView

    private lateinit var tvOverlayStatus: TextView
    private lateinit var btnOverlayPerm: TextView
    private lateinit var tvNotifStatus: TextView
    private lateinit var btnNotifPerm: TextView
    private lateinit var btnBatterySettings: TextView

    private lateinit var btnFeedFish: TextView
    private lateinit var btnFeedTreat: TextView
    private lateinit var btnEasterEgg: TextView
    private lateinit var poseContainerRow1: LinearLayout
    private lateinit var poseContainerRow2: LinearLayout

    private lateinit var btnPomodoro: TextView
    private lateinit var switchWater: SwitchMaterial
    private lateinit var scaleContainer: LinearLayout
    private lateinit var switchBubble: SwitchMaterial
    private lateinit var btnRecallCorner: TextView

    private val poseChips = LinkedHashMap<String, TextView>()
    private val scaleChips = LinkedHashMap<Float, TextView>()
    private var suppressSwitchCallbacks = false
    private var latestSnapshot: PetRuntimeSnapshot = PetRuntimeSnapshot()

    private val notifPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) {
        refreshPermissionUi()
    }

    private val runtimeListener: (PetRuntimeSnapshot) -> Unit = { snapshot ->
        latestSnapshot = snapshot
        renderSnapshot(snapshot)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        repository = PetPreferencesRepository(this)

        bindViews()
        loadAvatarFromAssets()
        buildPoseChips()
        buildScaleChips()
        bindClickHandlers()

        // Seed initial UI from persisted state when service is not running yet.
        val initial = if (PetRuntimeBus.snapshot.running) {
            PetRuntimeBus.snapshot
        } else {
            PetRuntimeSnapshot(
                running = false,
                petState = repository.loadState(),
                config = repository.loadConfig(),
                waterEnabled = repository.loadConfig().waterReminderEnabled,
            )
        }
        latestSnapshot = initial
        renderSnapshot(initial)
    }

    override fun onStart() {
        super.onStart()
        PetRuntimeBus.subscribe(runtimeListener)
    }

    override fun onResume() {
        super.onResume()
        refreshPermissionUi()
        if (!PetRuntimeBus.snapshot.running) {
            val persisted = latestSnapshot.copy(
                running = false,
                petState = repository.loadState(),
                config = repository.loadConfig(),
                waterEnabled = repository.loadConfig().waterReminderEnabled,
            )
            latestSnapshot = persisted
            renderSnapshot(persisted)
        }
    }

    override fun onStop() {
        PetRuntimeBus.unsubscribe(runtimeListener)
        super.onStop()
    }

    private fun bindViews() {
        ivAvatar = findViewById(R.id.ivAvatar)
        tvRunningBadge = findViewById(R.id.tvRunningBadge)
        tvLivePose = findViewById(R.id.tvLivePose)
        tvStatMood = findViewById(R.id.tvStatMood)
        tvStatHunger = findViewById(R.id.tvStatHunger)
        tvStatAffection = findViewById(R.id.tvStatAffection)
        btnTogglePet = findViewById(R.id.btnTogglePet)

        tvOverlayStatus = findViewById(R.id.tvOverlayStatus)
        btnOverlayPerm = findViewById(R.id.btnOverlayPerm)
        tvNotifStatus = findViewById(R.id.tvNotifStatus)
        btnNotifPerm = findViewById(R.id.btnNotifPerm)
        btnBatterySettings = findViewById(R.id.btnBatterySettings)

        btnFeedFish = findViewById(R.id.btnFeedFish)
        btnFeedTreat = findViewById(R.id.btnFeedTreat)
        btnEasterEgg = findViewById(R.id.btnEasterEgg)
        poseContainerRow1 = findViewById(R.id.poseContainerRow1)
        poseContainerRow2 = findViewById(R.id.poseContainerRow2)

        btnPomodoro = findViewById(R.id.btnPomodoro)
        switchWater = findViewById(R.id.switchWater)
        scaleContainer = findViewById(R.id.scaleContainer)
        switchBubble = findViewById(R.id.switchBubble)
        btnRecallCorner = findViewById(R.id.btnRecallCorner)
    }

    private fun loadAvatarFromAssets() {
        try {
            assets.open("sprites/icon.png").use { stream ->
                BitmapFactory.decodeStream(stream)?.let { bmp ->
                    ivAvatar.setImageBitmap(bmp)
                }
            }
        } catch (_: Exception) {
        }
    }

    private fun buildPoseChips() {
        val row1 = listOf(
            "发呆" to "stand",
            "散步" to "walk_right",
            "睡觉" to "sleep",
            "生闷气" to "sulk",
        )
        val row2 = listOf(
            "枕小枕头" to "easter_pillow",
            "大字趴" to "easter_sploot",
            "翻肚皮" to "easter_belly",
        )

        row1.forEachIndexed { idx, (label, key) ->
            val chip = createChip(label, addStartMargin = idx > 0) {
                requireRunningThen {
                    PetOverlayService.sendCommand(this, PetOverlayService.ACTION_SET_POSE) {
                        putExtra(PetOverlayService.EXTRA_POSE, key)
                    }
                }
            }
            poseChips[key] = chip
            poseContainerRow1.addView(chip)
        }

        row2.forEachIndexed { idx, (label, key) ->
            val chip = createChip(label, addStartMargin = idx > 0) {
                requireRunningThen {
                    PetOverlayService.sendCommand(this, PetOverlayService.ACTION_SET_POSE) {
                        putExtra(PetOverlayService.EXTRA_POSE, key)
                    }
                }
            }
            poseChips[key] = chip
            poseContainerRow2.addView(chip)
        }
    }

    private fun buildScaleChips() {
        PetConfig.SUPPORTED_SCALES.forEachIndexed { idx, factor ->
            val label = "${factor}x"
            val chip = createChip(label, addStartMargin = idx > 0) {
                val updated = repository.loadConfig().copy(scale = factor).clamped()
                repository.saveConfig(updated)
                if (latestSnapshot.running) {
                    PetOverlayService.sendCommand(this, PetOverlayService.ACTION_SET_SCALE) {
                        putExtra(PetOverlayService.EXTRA_SCALE, factor)
                    }
                } else {
                    latestSnapshot = latestSnapshot.copy(config = updated)
                    renderSnapshot(latestSnapshot)
                }
            }
            scaleChips[factor] = chip
            scaleContainer.addView(chip)
        }
    }

    private fun createChip(label: String, addStartMargin: Boolean, onClick: () -> Unit): TextView {
        val d = resources.displayMetrics.density
        return TextView(this).apply {
            text = label
            gravity = Gravity.CENTER
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
            setPadding((6 * d).roundToInt(), (10 * d).roundToInt(), (6 * d).roundToInt(), (10 * d).roundToInt())
            background = ContextCompat.getDrawable(this@MainActivity, R.drawable.bg_chip_normal)
            setTextColor(ContextCompat.getColor(this@MainActivity, R.color.text_primary))
            setOnClickListener { onClick() }
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
                if (addStartMargin) marginStart = (6 * d).roundToInt()
            }
        }
    }

    private fun bindClickHandlers() {
        btnTogglePet.setOnClickListener {
            if (latestSnapshot.running) {
                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_STOP)
            } else {
                summonPet()
            }
        }

        btnOverlayPerm.setOnClickListener { openOverlayPermissionSettings() }

        btnNotifPerm.setOnClickListener {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                if (!hasNotificationPermission()) {
                    notifPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                }
            } else {
                openAppDetailsSettings()
            }
        }

        btnBatterySettings.setOnClickListener { openBatterySettings() }

        btnFeedFish.setOnClickListener {
            requireRunningThen {
                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_FEED) {
                    putExtra(PetOverlayService.EXTRA_SNACK_TYPE, "fish")
                }
            }
        }

        btnFeedTreat.setOnClickListener {
            requireRunningThen {
                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_FEED) {
                    putExtra(PetOverlayService.EXTRA_SNACK_TYPE, "treat")
                }
            }
        }

        btnEasterEgg.setOnClickListener {
            requireRunningThen {
                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_TRIGGER_EASTER)
            }
        }

        btnPomodoro.setOnClickListener {
            requireRunningThen {
                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_TOGGLE_POMODORO)
            }
        }

        switchWater.setOnCheckedChangeListener { _, isChecked ->
            if (suppressSwitchCallbacks) return@setOnCheckedChangeListener
            val updated = repository.loadConfig().copy(waterReminderEnabled = isChecked).clamped()
            repository.saveConfig(updated)
            if (latestSnapshot.running) {
                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_SET_WATER_REMINDER) {
                    putExtra(PetOverlayService.EXTRA_ENABLED, isChecked)
                }
            }
        }

        switchBubble.setOnCheckedChangeListener { _, isChecked ->
            if (suppressSwitchCallbacks) return@setOnCheckedChangeListener
            val updated = repository.loadConfig().copy(bubbleEnabled = isChecked).clamped()
            repository.saveConfig(updated)
            if (latestSnapshot.running) {
                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_SET_BUBBLE_ENABLED) {
                    putExtra(PetOverlayService.EXTRA_ENABLED, isChecked)
                }
            }
        }

        btnRecallCorner.setOnClickListener {
            requireRunningThen {
                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_RECALL_CORNER)
            }
        }
    }

    private fun summonPet() {
        if (!Settings.canDrawOverlays(this)) {
            Toast.makeText(this, "请先开启“悬浮窗权限”，再召唤小咪哦~", Toast.LENGTH_SHORT).show()
            openOverlayPermissionSettings()
            return
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !hasNotificationPermission()) {
            notifPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
        PetOverlayService.sendCommand(this, PetOverlayService.ACTION_START)
    }

    private fun requireRunningThen(block: () -> Unit) {
        if (!Settings.canDrawOverlays(this)) {
            Toast.makeText(this, "请先开启“悬浮窗权限”", Toast.LENGTH_SHORT).show()
            openOverlayPermissionSettings()
            return
        }
        if (!latestSnapshot.running) {
            PetOverlayService.sendCommand(this, PetOverlayService.ACTION_START)
        }
        block()
    }

    private fun renderSnapshot(snapshot: PetRuntimeSnapshot) {
        val state = snapshot.petState
        tvStatMood.text = state.mood.toString()
        tvStatHunger.text = state.hunger.toString()
        tvStatAffection.text = state.affection.toString()
        tvLivePose.text = "当前状态：${snapshot.currentStateLabel} · 摸头 ${state.totalPats} 次 · 投喂 ${state.totalFeeds} 次"

        if (snapshot.running) {
            tvRunningBadge.text = "桌面陪伴中"
            tvRunningBadge.background = ContextCompat.getDrawable(this, R.drawable.bg_badge_ok)
            tvRunningBadge.setTextColor(ContextCompat.getColor(this, R.color.status_ok))
            btnTogglePet.text = getString(R.string.btn_hide_pet)
        } else {
            tvRunningBadge.text = "休息中"
            tvRunningBadge.background = ContextCompat.getDrawable(this, R.drawable.bg_badge_warn)
            tvRunningBadge.setTextColor(ContextCompat.getColor(this, R.color.status_warn))
            btnTogglePet.text = getString(R.string.btn_summon_pet)
        }

        // Update pose chips
        for ((key, chip) in poseChips) {
            val active = snapshot.running && (
                key == snapshot.currentState ||
                    (key == "walk_right" && snapshot.currentState == "walk_left")
                )
            applyChipStyle(chip, active)
        }

        // Update scale chips
        for ((factor, chip) in scaleChips) {
            applyChipStyle(chip, abs(snapshot.config.scale - factor) < 0.02f)
        }

        // Update Pomodoro button text
        btnPomodoro.text = when (snapshot.pomodoroPhase) {
            PomodoroPhase.WORK -> "🍅 取消番茄钟（专注中 · 约剩 ${snapshot.pomodoroRemainingMin} 分钟）"
            PomodoroPhase.BREAK -> "☕ 取消番茄钟（休息中 · 约剩 ${snapshot.pomodoroRemainingMin} 分钟）"
            PomodoroPhase.IDLE -> "🍅 开始番茄钟 (${snapshot.config.pomodoroWorkMin}/${snapshot.config.pomodoroBreakMin} 分钟)"
        }

        suppressSwitchCallbacks = true
        switchWater.isChecked = if (snapshot.running) snapshot.waterEnabled else snapshot.config.waterReminderEnabled
        switchBubble.isChecked = snapshot.config.bubbleEnabled
        suppressSwitchCallbacks = false
    }

    private fun applyChipStyle(chip: TextView, selected: Boolean) {
        chip.background = ContextCompat.getDrawable(
            this,
            if (selected) R.drawable.bg_chip_selected else R.drawable.bg_chip_normal,
        )
        chip.setTextColor(
            ContextCompat.getColor(
                this,
                if (selected) R.color.text_on_primary else R.color.text_primary,
            ),
        )
    }

    private fun refreshPermissionUi() {
        val overlayOk = Settings.canDrawOverlays(this)
        if (overlayOk) {
            tvOverlayStatus.text = getString(R.string.perm_overlay_granted)
            btnOverlayPerm.text = getString(R.string.badge_ready)
            btnOverlayPerm.background = ContextCompat.getDrawable(this, R.drawable.bg_badge_ok)
            btnOverlayPerm.setTextColor(ContextCompat.getColor(this, R.color.status_ok))
        } else {
            tvOverlayStatus.text = getString(R.string.perm_overlay_missing)
            btnOverlayPerm.text = getString(R.string.btn_go_settings)
            btnOverlayPerm.background = ContextCompat.getDrawable(this, R.drawable.bg_badge_warn)
            btnOverlayPerm.setTextColor(ContextCompat.getColor(this, R.color.status_warn))
        }

        val notifOk = hasNotificationPermission()
        if (notifOk) {
            tvNotifStatus.text = getString(R.string.perm_notif_granted)
            btnNotifPerm.text = getString(R.string.badge_ready)
            btnNotifPerm.background = ContextCompat.getDrawable(this, R.drawable.bg_badge_ok)
            btnNotifPerm.setTextColor(ContextCompat.getColor(this, R.color.status_ok))
        } else {
            tvNotifStatus.text = getString(R.string.perm_notif_missing)
            btnNotifPerm.text = getString(R.string.btn_go_settings)
            btnNotifPerm.background = ContextCompat.getDrawable(this, R.drawable.bg_badge_warn)
            btnNotifPerm.setTextColor(ContextCompat.getColor(this, R.color.status_warn))
        }
    }

    private fun hasNotificationPermission(): Boolean {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            ContextCompat.checkSelfPermission(
                this,
                Manifest.permission.POST_NOTIFICATIONS,
            ) == PackageManager.PERMISSION_GRANTED
        } else {
            true
        }
    }

    private fun openOverlayPermissionSettings() {
        val intent = Intent(
            Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
            Uri.parse("package:$packageName"),
        )
        try {
            startActivity(intent)
        } catch (_: Exception) {
            openAppDetailsSettings()
        }
    }

    private fun openBatterySettings() {
        try {
            startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
        } catch (_: Exception) {
            openAppDetailsSettings()
        }
    }

    private fun openAppDetailsSettings() {
        val intent = Intent(
            Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
            Uri.parse("package:$packageName"),
        )
        try {
            startActivity(intent)
        } catch (_: Exception) {
        }
    }
}
