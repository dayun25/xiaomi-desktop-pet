package com.xiaomi.desktoppet.ui

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.BitmapFactory
import android.graphics.Typeface
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.text.Editable
import android.text.InputFilter
import android.text.InputType
import android.text.TextWatcher
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.inputmethod.EditorInfo
import android.widget.EditText
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.SeekBar
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import com.google.android.material.switchmaterial.SwitchMaterial
import com.xiaomi.desktoppet.R
import com.xiaomi.desktoppet.data.PetPreferencesRepository
import com.xiaomi.desktoppet.engine.HideStage
import com.xiaomi.desktoppet.engine.PomodoroPhase
import com.xiaomi.desktoppet.engine.ReleaseInfo
import com.xiaomi.desktoppet.engine.UpdateCancelledException
import com.xiaomi.desktoppet.engine.UpdateCheckResult
import com.xiaomi.desktoppet.engine.UpdateChecker
import com.xiaomi.desktoppet.model.ManifestParser
import com.xiaomi.desktoppet.model.PetInstanceConfig
import com.xiaomi.desktoppet.model.PetManifest
import com.xiaomi.desktoppet.overlay.PetInstanceSnapshot
import com.xiaomi.desktoppet.overlay.PetKeyboardAccessibilityService
import com.xiaomi.desktoppet.overlay.PetKeyboardBus
import com.xiaomi.desktoppet.overlay.PetOverlayService
import com.xiaomi.desktoppet.overlay.PetRuntimeBus
import com.xiaomi.desktoppet.overlay.PetRuntimeSnapshot
import java.io.File
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.roundToInt

class MainActivity : AppCompatActivity() {

    private lateinit var repository: PetPreferencesRepository
    private var discoveredManifests: List<PetManifest> = emptyList()

    private lateinit var ivAvatar: ImageView
    private lateinit var tvRunningBadge: TextView
    private lateinit var tvOverviewSummary: TextView
    private lateinit var btnTogglePet: TextView
    private lateinit var btnRecallAll: TextView
    private lateinit var btnDuoInteract: TextView
    private lateinit var switchLowDisturbance: SwitchMaterial

    private lateinit var petCardsContainer: LinearLayout

    private lateinit var tvOverlayStatus: TextView
    private lateinit var btnOverlayPerm: TextView
    private lateinit var tvNotifStatus: TextView
    private lateinit var btnNotifPerm: TextView
    private lateinit var btnBatterySettings: TextView
    private lateinit var tvKeyboardAccStatus: TextView
    private lateinit var btnKeyboardAccPerm: TextView

    private lateinit var btnPomodoro: TextView
    private lateinit var switchWater: SwitchMaterial
    private lateinit var switchBubble: SwitchMaterial
    private lateinit var switchAvoidKeyboard: SwitchMaterial
    private lateinit var switchTouchInteractive: SwitchMaterial
    private lateinit var cardSoftwareUpdate: LinearLayout
    private lateinit var tvAppVersion: TextView
    private lateinit var switchAutoCheckUpdates: SwitchMaterial
    private lateinit var btnCheckUpdate: TextView
    private lateinit var layoutUpdateDownload: LinearLayout
    private lateinit var tvUpdateDownloadTitle: TextView
    private lateinit var tvUpdateDownloadDetail: TextView
    private lateinit var pbUpdateDownload: ProgressBar
    private lateinit var btnCancelUpdateDownload: TextView

    private val petCardHolders = LinkedHashMap<String, PetCardHolder>()
    private var suppressCallbacks = false
    private var latestSnapshot: PetRuntimeSnapshot = PetRuntimeSnapshot()
    private val updateCheckInProgress = AtomicBoolean(false)
    private val updateDownloadInProgress = AtomicBoolean(false)
    private var updateDownloadCancelFlag: AtomicBoolean? = null
    private var pendingInstallApkFile: File? = null
    private var autoUpdateTriggeredThisSession = false

    private val notifPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) {
        refreshPermissionUi()
    }

    private val runtimeListener: (PetRuntimeSnapshot) -> Unit = { snapshot ->
        latestSnapshot = snapshot
        renderSnapshot(snapshot)
    }

    private class PetCardHolder(
        val petId: String,
        val tvStatus: TextView,
        val tvMood: TextView,
        val tvHunger: TextView,
        val tvAffection: TextView,
        val switchVisible: SwitchMaterial,
        val seekScale: SeekBar,
        val etScalePercent: EditText,
    )

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        repository = PetPreferencesRepository(this)
        discoveredManifests = ManifestParser.loadAllFromAssets(assets)

        bindViews()
        loadAvatarFromAssets()
        buildPetCards()
        bindClickHandlers()

        val initial = if (PetRuntimeBus.snapshot.running) {
            PetRuntimeBus.snapshot
        } else {
            buildPersistedSnapshot()
        }
        latestSnapshot = initial
        renderSnapshot(initial)
        maybeRunAutoUpdateCheck()
    }

    override fun onStart() {
        super.onStart()
        PetRuntimeBus.subscribe(runtimeListener)
    }

    override fun onResume() {
        super.onResume()
        refreshPermissionUi()
        if (!PetRuntimeBus.snapshot.running) {
            val persisted = buildPersistedSnapshot()
            latestSnapshot = persisted
            renderSnapshot(persisted)
        }
        val pendingApk = pendingInstallApkFile
        if (pendingApk != null && pendingApk.isFile && packageManager.canRequestPackageInstalls()) {
            pendingInstallApkFile = null
            launchApkInstaller(pendingApk)
        }
    }

    override fun onDestroy() {
        updateDownloadCancelFlag?.set(true)
        updateDownloadCancelFlag = null
        super.onDestroy()
    }

    override fun onStop() {
        PetRuntimeBus.unsubscribe(runtimeListener)
        super.onStop()
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).roundToInt()

    private fun buildPersistedSnapshot(): PetRuntimeSnapshot {
        val knownIds = discoveredManifests.map { it.petId }.ifEmpty { listOf(PetManifest.DEFAULT_PET_ID) }
        val defaults = discoveredManifests.associate { it.petId to it.defaultScalePercent }
        val appConfig = repository.loadAppConfig(knownIds, defaults)
        val pets = LinkedHashMap<String, PetInstanceSnapshot>()
        for (manifest in discoveredManifests) {
            val instCfg = appConfig.petConfig(manifest.petId, manifest.defaultScalePercent)
            pets[manifest.petId] = PetInstanceSnapshot(
                petId = manifest.petId,
                petName = manifest.petName,
                iconAssetPath = manifest.resolveIconAssetPath(),
                currentState = "stand",
                currentStateLabel = "发呆",
                petState = repository.loadState(manifest.petId),
                instanceConfig = instCfg,
                attached = false,
            )
        }
        return PetRuntimeSnapshot(
            running = false,
            primaryPetId = knownIds.first(),
            appConfig = appConfig,
            pets = pets,
            waterEnabled = appConfig.waterReminderEnabled,
        )
    }

    private fun bindViews() {
        ivAvatar = findViewById(R.id.ivAvatar)
        tvRunningBadge = findViewById(R.id.tvRunningBadge)
        tvOverviewSummary = findViewById(R.id.tvOverviewSummary)
        btnTogglePet = findViewById(R.id.btnTogglePet)
        btnRecallAll = findViewById(R.id.btnRecallAll)
        btnDuoInteract = findViewById(R.id.btnDuoInteract)
        btnDuoInteract.visibility = if (discoveredManifests.size >= 2) View.VISIBLE else View.GONE
        switchLowDisturbance = findViewById(R.id.switchLowDisturbance)

        petCardsContainer = findViewById(R.id.petCardsContainer)

        tvOverlayStatus = findViewById(R.id.tvOverlayStatus)
        btnOverlayPerm = findViewById(R.id.btnOverlayPerm)
        tvNotifStatus = findViewById(R.id.tvNotifStatus)
        btnNotifPerm = findViewById(R.id.btnNotifPerm)
        btnBatterySettings = findViewById(R.id.btnBatterySettings)
        tvKeyboardAccStatus = findViewById(R.id.tvKeyboardAccStatus)
        btnKeyboardAccPerm = findViewById(R.id.btnKeyboardAccPerm)

        btnPomodoro = findViewById(R.id.btnPomodoro)
        switchWater = findViewById(R.id.switchWater)
        switchBubble = findViewById(R.id.switchBubble)
        switchAvoidKeyboard = findViewById(R.id.switchAvoidKeyboard)
        switchTouchInteractive = findViewById(R.id.switchTouchInteractive)
        cardSoftwareUpdate = findViewById(R.id.cardSoftwareUpdate)
        tvAppVersion = findViewById(R.id.tvAppVersion)
        switchAutoCheckUpdates = findViewById(R.id.switchAutoCheckUpdates)
        btnCheckUpdate = findViewById(R.id.btnCheckUpdate)
        layoutUpdateDownload = findViewById(R.id.layoutUpdateDownload)
        tvUpdateDownloadTitle = findViewById(R.id.tvUpdateDownloadTitle)
        tvUpdateDownloadDetail = findViewById(R.id.tvUpdateDownloadDetail)
        pbUpdateDownload = findViewById(R.id.pbUpdateDownload)
        btnCancelUpdateDownload = findViewById(R.id.btnCancelUpdateDownload)
        val ver = currentAppVersion()
        tvAppVersion.text = "当前版本 v$ver"
        btnCheckUpdate.text = "检查更新（当前 v$ver）"
    }

    private fun loadAvatarFromAssets() {
        val iconPath = discoveredManifests.firstOrNull()?.resolveIconAssetPath() ?: "sprites/icon.png"
        try {
            assets.open(iconPath).use { stream ->
                BitmapFactory.decodeStream(stream)?.let { bmp ->
                    ivAvatar.setImageBitmap(bmp)
                }
            }
        } catch (_: Exception) {
        }
    }

    private fun buildPetCards() {
        petCardsContainer.removeAllViews()
        petCardHolders.clear()

        discoveredManifests.forEachIndexed { index, manifest ->
            val card = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                background = ContextCompat.getDrawable(this@MainActivity, R.drawable.bg_card)
                setPadding(dp(16), dp(14), dp(16), dp(14))
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                ).apply {
                    if (index > 0) topMargin = dp(12)
                }
            }

            // Header row: Avatar + Name/Status + Show/Hide switch
            val header = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
            }
            val avatar = ImageView(this).apply {
                layoutParams = LinearLayout.LayoutParams(dp(48), dp(48))
                scaleType = ImageView.ScaleType.CENTER_INSIDE
                contentDescription = manifest.petName
                val iconPath = manifest.resolveIconAssetPath()
                if (iconPath != null) {
                    try {
                        assets.open(iconPath).use { s ->
                            BitmapFactory.decodeStream(s)?.let { setImageBitmap(it) }
                        }
                    } catch (_: Exception) {
                        setImageResource(R.mipmap.ic_launcher_round)
                    }
                } else {
                    setImageResource(R.mipmap.ic_launcher_round)
                }
            }
            val titleCol = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
                    marginStart = dp(12)
                }
            }
            val tvName = TextView(this).apply {
                text = manifest.petName
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 16.5f)
                setTypeface(null, Typeface.BOLD)
                setTextColor(ContextCompat.getColor(this@MainActivity, R.color.text_primary))
            }
            val tvStatus = TextView(this).apply {
                text = "当前：发呆"
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
                setTextColor(ContextCompat.getColor(this@MainActivity, R.color.text_secondary))
                setPadding(0, dp(2), 0, 0)
            }
            titleCol.addView(tvName)
            titleCol.addView(tvStatus)

            val switchVisible = SwitchMaterial(this).apply {
                text = "显示"
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
                setTextColor(ContextCompat.getColor(this@MainActivity, R.color.text_secondary))
                setOnCheckedChangeListener { _, isChecked ->
                    if (suppressCallbacks) return@setOnCheckedChangeListener
                    onPetVisibleChanged(manifest.petId, isChecked)
                }
            }

            header.addView(avatar)
            header.addView(titleCol)
            header.addView(switchVisible)
            card.addView(header)

            // 3-column stats bar
            val statsRow = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                ).apply { topMargin = dp(10) }
            }
            val (moodBox, tvMood) = createStatBox("心情", addMargin = false)
            val (hungerBox, tvHunger) = createStatBox("饱食", addMargin = true)
            val (affectionBox, tvAffection) = createStatBox("亲密", addMargin = true)
            statsRow.addView(moodBox)
            statsRow.addView(hungerBox)
            statsRow.addView(affectionBox)
            card.addView(statsRow)

            // Block 05: 体型调整 (SeekBar 0..200 + bidirectional EditText 0..200)
            val scaleHeader = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                ).apply { topMargin = dp(12) }
            }
            val tvScaleLabel = TextView(this).apply {
                text = "体型调整（0%–200%）"
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                setTextColor(ContextCompat.getColor(this@MainActivity, R.color.text_secondary))
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            }
            val etScalePercent = EditText(this).apply {
                inputType = InputType.TYPE_CLASS_NUMBER
                imeOptions = EditorInfo.IME_ACTION_DONE
                filters = arrayOf(InputFilter.LengthFilter(3))
                gravity = Gravity.CENTER
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 13.5f)
                setTypeface(null, Typeface.BOLD)
                setTextColor(ContextCompat.getColor(this@MainActivity, R.color.text_primary))
                background = ContextCompat.getDrawable(this@MainActivity, R.drawable.bg_chip_normal)
                setPadding(dp(8), dp(4), dp(8), dp(4))
                layoutParams = LinearLayout.LayoutParams(dp(60), LinearLayout.LayoutParams.WRAP_CONTENT)
            }
            val tvPercentSign = TextView(this).apply {
                text = "%"
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 13.5f)
                setTypeface(null, Typeface.BOLD)
                setTextColor(ContextCompat.getColor(this@MainActivity, R.color.text_primary))
                setPadding(dp(4), 0, 0, 0)
            }
            scaleHeader.addView(tvScaleLabel)
            scaleHeader.addView(etScalePercent)
            scaleHeader.addView(tvPercentSign)
            card.addView(scaleHeader)

            val seekScale = SeekBar(this).apply {
                max = PetInstanceConfig.MAX_SCALE_PERCENT
                progress = manifest.defaultScalePercent
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                ).apply { topMargin = dp(4) }
            }
            card.addView(seekScale)

            // Sync SeekBar <-> EditText bidirectionally
            seekScale.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onProgressChanged(sb: SeekBar?, progress: Int, fromUser: Boolean) {
                    if (!fromUser || suppressCallbacks) return
                    suppressCallbacks = true
                    etScalePercent.setText(progress.toString())
                    etScalePercent.setSelection(etScalePercent.text.length)
                    suppressCallbacks = false
                    onPetScalePercentChanged(manifest.petId, progress)
                }

                override fun onStartTrackingTouch(sb: SeekBar?) = Unit
                override fun onStopTrackingTouch(sb: SeekBar?) = Unit
            })

            etScalePercent.addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = Unit
                override fun afterTextChanged(s: Editable?) {
                    if (suppressCallbacks) return
                    val raw = s?.toString()?.trim() ?: return
                    if (raw.isEmpty()) return
                    val parsed = raw.toIntOrNull() ?: return
                    val clamped = parsed.coerceIn(
                        PetInstanceConfig.MIN_SCALE_PERCENT,
                        PetInstanceConfig.MAX_SCALE_PERCENT,
                    )
                    if (clamped != parsed) {
                        suppressCallbacks = true
                        etScalePercent.setText(clamped.toString())
                        etScalePercent.setSelection(etScalePercent.text.length)
                        suppressCallbacks = false
                    }
                    suppressCallbacks = true
                    seekScale.progress = clamped
                    suppressCallbacks = false
                    onPetScalePercentChanged(manifest.petId, clamped)
                }
            })

            // Action row 1: Feed & Touch Chase
            card.addView(
                createActionRow(
                    listOf(
                        "🐟 喂小鱼干" to {
                            requireRunningThen {
                                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_FEED) {
                                    putExtra(PetOverlayService.EXTRA_PET_ID, manifest.petId)
                                    putExtra(PetOverlayService.EXTRA_SNACK_TYPE, "fish")
                                }
                            }
                        },
                        "🍡 喂猫条" to {
                            requireRunningThen {
                                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_FEED) {
                                    putExtra(PetOverlayService.EXTRA_PET_ID, manifest.petId)
                                    putExtra(PetOverlayService.EXTRA_SNACK_TYPE, "treat")
                                }
                            }
                        },
                        "🥒 黄瓜粒" to {
                            requireRunningThen {
                                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_FEED) {
                                    putExtra(PetOverlayService.EXTRA_PET_ID, manifest.petId)
                                    putExtra(PetOverlayService.EXTRA_SNACK_TYPE, "cucumber")
                                }
                            }
                        },
                        "🐾 追指尖" to {
                            launchTouchChaseFor(manifest.petId)
                        },
                    ),
                    primary = true,
                    topMarginDp = 10,
                ),
            )

            // Action row 2: Edge hide, Top hide, Corner hide, Recall
            card.addView(
                createActionRow(
                    listOf(
                        "🧱 贴边" to {
                            requireRunningThen {
                                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_HIDE_EDGE) {
                                    putExtra(PetOverlayService.EXTRA_PET_ID, manifest.petId)
                                }
                            }
                        },
                        "⬆️ 顶边" to {
                            requireRunningThen {
                                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_HIDE_TOP) {
                                    putExtra(PetOverlayService.EXTRA_PET_ID, manifest.petId)
                                }
                            }
                        },
                        "🌙 角落" to {
                            requireRunningThen {
                                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_HIDE_CORNER) {
                                    putExtra(PetOverlayService.EXTRA_PET_ID, manifest.petId)
                                }
                            }
                        },
                        "📍 召回" to {
                            requireRunningThen {
                                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_RECALL_PET) {
                                    putExtra(PetOverlayService.EXTRA_PET_ID, manifest.petId)
                                }
                            }
                        },
                    ),
                    primary = false,
                    topMarginDp = 8,
                ),
            )

            petCardsContainer.addView(card)
            petCardHolders[manifest.petId] = PetCardHolder(
                petId = manifest.petId,
                tvStatus = tvStatus,
                tvMood = tvMood,
                tvHunger = tvHunger,
                tvAffection = tvAffection,
                switchVisible = switchVisible,
                seekScale = seekScale,
                etScalePercent = etScalePercent,
            )
        }
    }

    private fun createStatBox(label: String, addMargin: Boolean): Pair<LinearLayout, TextView> {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            background = ContextCompat.getDrawable(this@MainActivity, R.drawable.bg_chip_normal)
            setPadding(0, dp(7), 0, dp(7))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
                if (addMargin) marginStart = dp(8)
            }
        }
        val tvVal = TextView(this).apply {
            text = "85"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 16f)
            setTypeface(null, Typeface.BOLD)
            setTextColor(ContextCompat.getColor(this@MainActivity, R.color.text_primary))
        }
        val tvLbl = TextView(this).apply {
            text = label
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f)
            setTextColor(ContextCompat.getColor(this@MainActivity, R.color.text_secondary))
        }
        box.addView(tvVal)
        box.addView(tvLbl)
        return box to tvVal
    }

    private fun createActionRow(
        items: List<Pair<String, () -> Unit>>,
        primary: Boolean,
        topMarginDp: Int,
    ): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL
        layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { topMargin = dp(topMarginDp) }

        items.forEachIndexed { idx, (label, onClick) ->
            val btn = TextView(this@MainActivity).apply {
                text = label
                gravity = Gravity.CENTER
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                setTypeface(null, Typeface.BOLD)
                setPadding(dp(6), dp(9), dp(6), dp(9))
                background = ContextCompat.getDrawable(
                    this@MainActivity,
                    if (primary) R.drawable.bg_pill_button_secondary else R.drawable.bg_chip_normal,
                )
                setTextColor(ContextCompat.getColor(this@MainActivity, R.color.text_primary))
                setOnClickListener { onClick() }
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
                    if (idx > 0) marginStart = dp(8)
                }
            }
            addView(btn)
        }
    }

    private fun bindClickHandlers() {
        btnTogglePet.setOnClickListener {
            if (latestSnapshot.running) {
                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_STOP)
            } else {
                summonPets()
            }
        }

        btnRecallAll.setOnClickListener {
            requireRunningThen {
                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_RECALL_ALL)
            }
        }

        btnDuoInteract.setOnClickListener {
            requireRunningThen {
                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_TRIGGER_DUO_INTERACTION)
            }
        }

        switchLowDisturbance.setOnCheckedChangeListener { _, isChecked ->
            if (suppressCallbacks) return@setOnCheckedChangeListener
            val current = repository.loadAppConfig(
                discoveredManifests.map { it.petId },
                discoveredManifests.associate { it.petId to it.defaultScalePercent },
            )
            val updated = current.copy(lowDisturbanceMode = isChecked).clamped()
            repository.saveAppConfig(updated)
            if (latestSnapshot.running) {
                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_SET_LOW_DISTURBANCE) {
                    putExtra(PetOverlayService.EXTRA_ENABLED, isChecked)
                }
            } else {
                latestSnapshot = latestSnapshot.copy(appConfig = updated)
                renderSnapshot(latestSnapshot)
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

        btnKeyboardAccPerm.setOnClickListener { openAccessibilitySettings() }

        btnPomodoro.setOnClickListener {
            requireRunningThen {
                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_TOGGLE_POMODORO)
            }
        }

        switchWater.setOnCheckedChangeListener { _, isChecked ->
            if (suppressCallbacks) return@setOnCheckedChangeListener
            val updated = repository.loadAppConfig().copy(waterReminderEnabled = isChecked).clamped()
            repository.saveAppConfig(updated)
            if (latestSnapshot.running) {
                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_SET_WATER_REMINDER) {
                    putExtra(PetOverlayService.EXTRA_ENABLED, isChecked)
                }
            }
        }

        switchBubble.setOnCheckedChangeListener { _, isChecked ->
            if (suppressCallbacks) return@setOnCheckedChangeListener
            val updated = repository.loadAppConfig().copy(bubbleEnabled = isChecked).clamped()
            repository.saveAppConfig(updated)
            if (latestSnapshot.running) {
                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_SET_BUBBLE_ENABLED) {
                    putExtra(PetOverlayService.EXTRA_ENABLED, isChecked)
                }
            }
        }

        switchAvoidKeyboard.setOnCheckedChangeListener { _, isChecked ->
            if (suppressCallbacks) return@setOnCheckedChangeListener
            val current = repository.loadAppConfig(
                discoveredManifests.map { it.petId },
                discoveredManifests.associate { it.petId to it.defaultScalePercent },
            )
            val updated = current.copy(avoidKeyboard = isChecked).clamped()
            repository.saveAppConfig(updated)
            if (latestSnapshot.running) {
                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_SET_AVOID_KEYBOARD) {
                    putExtra(PetOverlayService.EXTRA_ENABLED, isChecked)
                }
            } else {
                latestSnapshot = latestSnapshot.copy(appConfig = updated)
                renderSnapshot(latestSnapshot)
            }
        }

        switchTouchInteractive.setOnCheckedChangeListener { _, isChecked ->
            if (suppressCallbacks) return@setOnCheckedChangeListener
            val current = repository.loadAppConfig(
                discoveredManifests.map { it.petId },
                discoveredManifests.associate { it.petId to it.defaultScalePercent },
            )
            val updated = current.copy(touchInteractive = isChecked).clamped()
            repository.saveAppConfig(updated)
            if (latestSnapshot.running) {
                PetOverlayService.sendCommand(this, PetOverlayService.ACTION_SET_TOUCH_INTERACTIVE) {
                    putExtra(PetOverlayService.EXTRA_ENABLED, isChecked)
                }
            } else {
                latestSnapshot = latestSnapshot.copy(appConfig = updated)
                renderSnapshot(latestSnapshot)
            }
        }

        switchAutoCheckUpdates.setOnCheckedChangeListener { _, isChecked ->
            if (suppressCallbacks) return@setOnCheckedChangeListener
            repository.saveUpdateSettings(autoCheckUpdates = isChecked)
        }

        btnCheckUpdate.setOnClickListener {
            runUpdateCheck(manual = true)
        }
    }

    private fun onPetVisibleChanged(petId: String, visible: Boolean) {
        val current = repository.loadAppConfig(
            discoveredManifests.map { it.petId },
            discoveredManifests.associate { it.petId to it.defaultScalePercent },
        )
        val petCfg = current.petConfig(petId).copy(visible = visible)
        val updated = current.withPet(petCfg)
        repository.saveAppConfig(updated)
        if (latestSnapshot.running) {
            PetOverlayService.sendCommand(this, PetOverlayService.ACTION_SET_PET_VISIBLE) {
                putExtra(PetOverlayService.EXTRA_PET_ID, petId)
                putExtra(PetOverlayService.EXTRA_ENABLED, visible)
            }
        } else {
            latestSnapshot = buildPersistedSnapshot()
            renderSnapshot(latestSnapshot)
        }
    }

    private fun onPetScalePercentChanged(petId: String, scalePercent: Int) {
        val clamped = scalePercent.coerceIn(
            PetInstanceConfig.MIN_SCALE_PERCENT,
            PetInstanceConfig.MAX_SCALE_PERCENT,
        )
        val current = repository.loadAppConfig(
            discoveredManifests.map { it.petId },
            discoveredManifests.associate { it.petId to it.defaultScalePercent },
        )
        val petCfg = current.petConfig(petId).copy(scalePercent = clamped)
        val updated = current.withPet(petCfg)
        repository.saveAppConfig(updated)
        if (latestSnapshot.running) {
            PetOverlayService.sendCommand(this, PetOverlayService.ACTION_SET_SCALE_PERCENT) {
                putExtra(PetOverlayService.EXTRA_PET_ID, petId)
                putExtra(PetOverlayService.EXTRA_SCALE_PERCENT, clamped)
            }
        } else {
            latestSnapshot = buildPersistedSnapshot()
            renderSnapshot(latestSnapshot)
        }
    }

    private fun launchTouchChaseFor(petId: String) {
        if (latestSnapshot.lowDisturbanceMode) {
            Toast.makeText(
                this,
                "当前处于低打扰模式，请先关闭低打扰再玩追指尖小游戏",
                Toast.LENGTH_SHORT,
            ).show()
            return
        }
        requireRunningThen {
            PetOverlayService.sendCommand(this, PetOverlayService.ACTION_START_TOUCH_CHASE) {
                putExtra(PetOverlayService.EXTRA_PET_ID, petId)
            }
            moveTaskToBack(true)
        }
    }

    private fun summonPets() {
        if (!Settings.canDrawOverlays(this)) {
            Toast.makeText(this, "请先开启“悬浮窗权限”，再召唤猫咪哦~", Toast.LENGTH_SHORT).show()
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
        val catNames = discoveredManifests.joinToString(" & ") { it.petName }.ifEmpty { "小咪" }
        val activeCount = snapshot.pets.values.count { it.attached }
        tvOverviewSummary.text = if (snapshot.running) {
            "$catNames · 屏幕上活跃 $activeCount/${discoveredManifests.size} 只"
        } else {
            "已发现 $catNames（共 ${discoveredManifests.size} 只）· 可独立调节显示与体型"
        }

        if (snapshot.running) {
            tvRunningBadge.text = when {
                !snapshot.touchInteractive && snapshot.lowDisturbanceMode -> "不可交互 · 低打扰"
                !snapshot.touchInteractive -> "仅画面（不可交互）"
                snapshot.lowDisturbanceMode -> "低打扰中"
                else -> "桌面陪伴中"
            }
            tvRunningBadge.background = ContextCompat.getDrawable(this, R.drawable.bg_badge_ok)
            tvRunningBadge.setTextColor(ContextCompat.getColor(this, R.color.status_ok))
            btnTogglePet.text = getString(R.string.btn_hide_pet)
        } else {
            tvRunningBadge.text = "休息中"
            tvRunningBadge.background = ContextCompat.getDrawable(this, R.drawable.bg_badge_warn)
            tvRunningBadge.setTextColor(ContextCompat.getColor(this, R.color.status_warn))
            btnTogglePet.text = getString(R.string.btn_summon_pet)
        }

        suppressCallbacks = true

        switchLowDisturbance.isChecked = snapshot.lowDisturbanceMode
        switchWater.isChecked = if (snapshot.running) snapshot.waterEnabled else snapshot.appConfig.waterReminderEnabled
        switchBubble.isChecked = snapshot.appConfig.bubbleEnabled
        switchAvoidKeyboard.isChecked = snapshot.appConfig.avoidKeyboard
        switchTouchInteractive.isChecked = snapshot.appConfig.touchInteractive
        switchAutoCheckUpdates.isChecked = repository.loadAppConfig().autoCheckUpdates

        for ((petId, holder) in petCardHolders) {
            val pet = snapshot.pet(petId) ?: continue
            val st = pet.petState
            val cfg = pet.instanceConfig

            holder.tvMood.text = st.mood.toString()
            holder.tvHunger.text = st.hunger.toString()
            holder.tvAffection.text = st.affection.toString()

            val modeDesc = when {
                !cfg.visible -> "已手动隐藏"
                cfg.scalePercent == 0 -> "体型 0%（桌面不可见，调高即可恢复）"
                pet.hideStage != HideStage.NONE -> "当前：${pet.currentStateLabel} · 贴边/角落躲藏中"
                pet.isSocialActive -> "当前：${pet.currentStateLabel} · 双猫互动中"
                else -> "当前：${pet.currentStateLabel} · 摸头 ${st.totalPats} · 投喂 ${st.totalFeeds}"
            }
            holder.tvStatus.text = modeDesc
            holder.switchVisible.isChecked = cfg.visible
            holder.seekScale.progress = cfg.scalePercent
            if (!holder.etScalePercent.hasFocus() || holder.etScalePercent.text.toString() != cfg.scalePercent.toString()) {
                holder.etScalePercent.setText(cfg.scalePercent.toString())
            }
        }

        suppressCallbacks = false

        btnPomodoro.text = when (snapshot.pomodoroPhase) {
            PomodoroPhase.WORK -> "🍅 取消番茄钟（专注中 · 约剩 ${snapshot.pomodoroRemainingMin} 分钟）"
            PomodoroPhase.BREAK -> "☕ 取消番茄钟（休息中 · 约剩 ${snapshot.pomodoroRemainingMin} 分钟）"
            PomodoroPhase.IDLE -> "🍅 开始番茄钟 (${snapshot.appConfig.pomodoroWorkMin}/${snapshot.appConfig.pomodoroBreakMin} 分钟)"
        }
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

        val accOk = isKeyboardAccessibilityEnabled()
        if (accOk) {
            tvKeyboardAccStatus.text = getString(R.string.perm_keyboard_granted)
            btnKeyboardAccPerm.text = getString(R.string.badge_ready)
            btnKeyboardAccPerm.background = ContextCompat.getDrawable(this, R.drawable.bg_badge_ok)
            btnKeyboardAccPerm.setTextColor(ContextCompat.getColor(this, R.color.status_ok))
        } else {
            tvKeyboardAccStatus.text = getString(R.string.perm_keyboard_missing)
            btnKeyboardAccPerm.text = getString(R.string.btn_go_settings)
            btnKeyboardAccPerm.background = ContextCompat.getDrawable(this, R.drawable.bg_badge_warn)
            btnKeyboardAccPerm.setTextColor(ContextCompat.getColor(this, R.color.status_warn))
        }
    }

    private fun isKeyboardAccessibilityEnabled(): Boolean {
        if (PetKeyboardBus.isAccessibilityConnected()) return true
        val enabledServices = Settings.Secure.getString(
            contentResolver,
            Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES,
        ) ?: return false
        val targetFull = "$packageName/${PetKeyboardAccessibilityService::class.java.name}"
        val targetShort = "$packageName/.overlay.PetKeyboardAccessibilityService"
        return enabledServices.split(':').any { entry ->
            entry.equals(targetFull, ignoreCase = true) ||
                entry.equals(targetShort, ignoreCase = true)
        }
    }

    private fun openAccessibilitySettings() {
        Toast.makeText(
            this,
            "请在无障碍/已下载的应用中找到“小咪桌宠 · 键盘避让识别”并开启",
            Toast.LENGTH_LONG,
        ).show()
        try {
            startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
        } catch (_: Exception) {
            openAppDetailsSettings()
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

    private fun currentAppVersion(): String {
        return try {
            val info = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                packageManager.getPackageInfo(packageName, PackageManager.PackageInfoFlags.of(0))
            } else {
                @Suppress("DEPRECATION")
                packageManager.getPackageInfo(packageName, 0)
            }
            info.versionName?.takeIf { it.isNotBlank() } ?: "1.3.5"
        } catch (_: Exception) {
            "1.3.5"
        }
    }

    private fun maybeRunAutoUpdateCheck() {
        if (autoUpdateTriggeredThisSession) return
        val cfg = repository.loadAppConfig()
        val nowMs = System.currentTimeMillis()
        if (!UpdateChecker.shouldAutoCheck(cfg.autoCheckUpdates, cfg.lastUpdateCheckMs, nowMs)) {
            return
        }
        autoUpdateTriggeredThisSession = true
        runUpdateCheck(manual = false)
    }

    private fun runUpdateCheck(manual: Boolean) {
        val currentVersion = currentAppVersion()
        if (!updateCheckInProgress.compareAndSet(false, true)) {
            if (manual) {
                Toast.makeText(this, "正在检查更新（当前 v$currentVersion），请稍候…", Toast.LENGTH_SHORT).show()
            }
            return
        }
        if (manual) {
            btnCheckUpdate.isEnabled = false
            btnCheckUpdate.text = "正在检查更新（当前 v$currentVersion）…"
        }

        Thread(
            {
                val result = UpdateChecker.checkForUpdate(currentVersion)
                if (result is UpdateCheckResult.Available || result is UpdateCheckResult.UpToDate) {
                    repository.saveUpdateSettings(lastUpdateCheckMs = System.currentTimeMillis())
                }
                runOnUiThread {
                    updateCheckInProgress.set(false)
                    if (isFinishing || isDestroyed) return@runOnUiThread
                    btnCheckUpdate.isEnabled = true
                    btnCheckUpdate.text = "检查更新（当前 v$currentVersion）"
                    handleUpdateCheckResult(result, manual)
                }
            },
            "xiaomi-update-check",
        ).apply {
            isDaemon = true
            start()
        }
    }

    private fun handleUpdateCheckResult(result: UpdateCheckResult, manual: Boolean) {
        when (result) {
            is UpdateCheckResult.Available -> {
                val ignored = repository.loadAppConfig().ignoredUpdateVersion
                if (!manual && UpdateChecker.isSameVersion(result.release.version, ignored)) {
                    return
                }
                showUpdateAvailableDialog(result.currentVersion, result.release)
            }

            is UpdateCheckResult.UpToDate -> {
                if (manual) {
                    Toast.makeText(
                        this,
                        "当前已是最新版本 v${result.currentVersion}",
                        Toast.LENGTH_SHORT,
                    ).show()
                }
            }

            is UpdateCheckResult.Error -> {
                if (manual) {
                    Toast.makeText(
                        this,
                        "检查更新失败（当前 v${result.currentVersion}）：${result.message}",
                        Toast.LENGTH_LONG,
                    ).show()
                }
            }
        }
    }

    private fun showUpdateAvailableDialog(currentVersion: String, release: ReleaseInfo) {
        if (isFinishing || isDestroyed || !lifecycle.currentState.isAtLeast(androidx.lifecycle.Lifecycle.State.STARTED)) {
            return
        }
        val message = buildString {
            append(release.name)
            append("\n当前版本：v")
            append(currentVersion)
            append(" → 最新版本：v")
            append(release.version)
            append("\n\n")
            append(release.notes)
        }
        val supportsInApp = UpdateChecker.canInAppDownload(release)
        AlertDialog.Builder(this)
            .setTitle("发现新版本 v${release.version}")
            .setMessage(message)
            .setPositiveButton(if (supportsInApp) "立即更新" else "立即下载") { _, _ ->
                if (supportsInApp) {
                    startInAppApkDownload(release)
                } else {
                    openExternalUrl(release.downloadUrl)
                }
            }
            .setNeutralButton("忽略此版本") { _, _ ->
                repository.saveUpdateSettings(ignoredUpdateVersion = release.version)
                Toast.makeText(this, "已忽略 v${release.version} 更新提示", Toast.LENGTH_SHORT).show()
            }
            .setNegativeButton("稍后再说", null)
            .show()
    }

    private fun startInAppApkDownload(release: ReleaseInfo) {
        if (!updateDownloadInProgress.compareAndSet(false, true)) {
            return
        }
        val cancelFlag = AtomicBoolean(false)
        updateDownloadCancelFlag = cancelFlag

        btnCheckUpdate.visibility = View.GONE
        layoutUpdateDownload.visibility = View.VISIBLE
        tvUpdateDownloadTitle.text = "正在下载小咪 v${release.version}"
        tvUpdateDownloadDetail.text = "正在连接更新服务器…"
        pbUpdateDownload.isIndeterminate = true
        pbUpdateDownload.progress = 0
        btnCancelUpdateDownload.isEnabled = true
        btnCancelUpdateDownload.alpha = 1f
        btnCancelUpdateDownload.setOnClickListener {
            cancelFlag.set(true)
            btnCancelUpdateDownload.isEnabled = false
            btnCancelUpdateDownload.alpha = 0.5f
            tvUpdateDownloadDetail.text = "正在取消下载…"
        }
        cardSoftwareUpdate.post {
            val rect = android.graphics.Rect(0, 0, cardSoftwareUpdate.width, cardSoftwareUpdate.height)
            cardSoftwareUpdate.requestRectangleOnScreen(rect, false)
        }

        val updatesDir = File(cacheDir, "updates")
        Thread(
            {
                var lastUiUpdateMs = 0L
                var speedWindowStartMs = System.currentTimeMillis()
                var speedWindowStartBytes = -1L
                var smoothedBps = 0.0
                try {
                    val apkFile = UpdateChecker.downloadApkToFile(
                        release = release,
                        updatesDir = updatesDir,
                        cancelled = cancelFlag,
                        onProgress = { downloaded, total ->
                            val now = System.currentTimeMillis()
                            if (speedWindowStartBytes < 0L || downloaded < speedWindowStartBytes) {
                                speedWindowStartBytes = downloaded
                                speedWindowStartMs = now
                            }
                            val elapsedMs = now - speedWindowStartMs
                            if (elapsedMs >= 500L) {
                                val instBps = ((downloaded - speedWindowStartBytes) * 1000.0) / elapsedMs
                                smoothedBps = if (smoothedBps <= 0.0) instBps else smoothedBps * 0.65 + instBps * 0.35
                                speedWindowStartBytes = downloaded
                                speedWindowStartMs = now
                            }
                            if (now - lastUiUpdateMs < 120L && downloaded < total) return@downloadApkToFile
                            lastUiUpdateMs = now
                            val speedText = when {
                                smoothedBps >= 1024.0 * 1024.0 -> String.format(" · %.1f MB/s", smoothedBps / (1024.0 * 1024.0))
                                smoothedBps >= 1024.0 -> String.format(" · %.0f KB/s", smoothedBps / 1024.0)
                                else -> ""
                            }
                            runOnUiThread {
                                if (isFinishing || isDestroyed) return@runOnUiThread
                                val dlMb = downloaded / (1024.0 * 1024.0)
                                if (total > 0L) {
                                    val pct = ((downloaded * 100L) / total).toInt().coerceIn(0, 99)
                                    val totMb = total / (1024.0 * 1024.0)
                                    pbUpdateDownload.isIndeterminate = false
                                    pbUpdateDownload.progress = pct
                                    tvUpdateDownloadDetail.text = String.format("已下载 %.1f MB / %.1f MB (%d%%)%s", dlMb, totMb, pct, speedText)
                                } else {
                                    pbUpdateDownload.isIndeterminate = true
                                    tvUpdateDownloadDetail.text = String.format("已下载 %.1f MB%s", dlMb, speedText)
                                }
                            }
                        },
                    )
                    runOnUiThread {
                        updateDownloadInProgress.set(false)
                        updateDownloadCancelFlag = null
                        hideInlineUpdateDownload()
                        if (!isFinishing && !isDestroyed) {
                            installDownloadedApk(apkFile)
                        }
                    }
                } catch (_: UpdateCancelledException) {
                    runOnUiThread {
                        updateDownloadInProgress.set(false)
                        updateDownloadCancelFlag = null
                        hideInlineUpdateDownload()
                        if (!isFinishing && !isDestroyed) {
                            Toast.makeText(this, "已取消更新下载", Toast.LENGTH_SHORT).show()
                        }
                    }
                } catch (exc: Exception) {
                    val errMsg = exc.message?.takeIf { it.isNotBlank() } ?: exc.javaClass.simpleName
                    runOnUiThread {
                        updateDownloadInProgress.set(false)
                        updateDownloadCancelFlag = null
                        hideInlineUpdateDownload()
                        if (!isFinishing && !isDestroyed && lifecycle.currentState.isAtLeast(androidx.lifecycle.Lifecycle.State.STARTED)) {
                            AlertDialog.Builder(this)
                                .setTitle("应用内下载失败")
                                .setMessage("下载 v${release.version} 安装包时出现问题：\n$errMsg")
                                .setPositiveButton("改为浏览器下载") { _, _ ->
                                    openExternalUrl(release.downloadUrl)
                                }
                                .setNegativeButton("关闭", null)
                                .show()
                        }
                    }
                }
            },
            "xiaomi-apk-download",
        ).start()
    }

    private fun hideInlineUpdateDownload() {
        layoutUpdateDownload.visibility = View.GONE
        btnCheckUpdate.visibility = View.VISIBLE
        btnCancelUpdateDownload.setOnClickListener(null)
    }

    private fun installDownloadedApk(apkFile: File) {
        if (!apkFile.isFile) {
            Toast.makeText(this, "安装包不存在，请重试", Toast.LENGTH_SHORT).show()
            return
        }
        if (!packageManager.canRequestPackageInstalls()) {
            pendingInstallApkFile = apkFile
            AlertDialog.Builder(this)
                .setTitle("需要允许安装应用更新")
                .setMessage("安装包已下载并校验完成。请开启「允许来自此来源的应用」权限，返回后将自动弹出更新安装界面。")
                .setPositiveButton("去开启") { _, _ ->
                    try {
                        startActivity(
                            Intent(
                                Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                                Uri.parse("package:$packageName"),
                            ),
                        )
                    } catch (_: Exception) {
                        openAppDetailsSettings()
                    }
                }
                .setNegativeButton("稍后") { _, _ ->
                    pendingInstallApkFile = null
                }
                .show()
            return
        }
        launchApkInstaller(apkFile)
    }

    private fun launchApkInstaller(apkFile: File) {
        try {
            val uri = FileProvider.getUriForFile(this, "$packageName.fileprovider", apkFile)
            val intent = Intent(Intent.ACTION_VIEW).apply {
                setDataAndType(uri, "application/vnd.android.package-archive")
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            startActivity(intent)
        } catch (exc: Exception) {
            Toast.makeText(this, "无法调起安装界面：${exc.message ?: "请手动安装"}", Toast.LENGTH_LONG).show()
        }
    }

    private fun openExternalUrl(url: String) {
        val candidates = listOf(url, UpdateChecker.RELEASE_PAGE_URL).distinct()
        for (target in candidates) {
            try {
                startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(target)))
                return
            } catch (_: Exception) {
            }
        }
        Toast.makeText(this, "无法打开浏览器，请手动访问发布页下载更新", Toast.LENGTH_LONG).show()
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
