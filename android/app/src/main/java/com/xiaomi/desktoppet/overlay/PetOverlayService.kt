package com.xiaomi.desktoppet.overlay

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ServiceInfo
import android.content.res.Configuration
import android.graphics.PixelFormat
import android.graphics.Rect
import android.hardware.input.InputManager
import android.os.BatteryManager
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import android.util.DisplayMetrics
import android.view.Gravity
import android.view.View
import android.view.ViewTreeObserver
import android.view.WindowInsets
import android.view.WindowManager
import android.widget.Toast
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import com.xiaomi.desktoppet.R
import com.xiaomi.desktoppet.data.PetPreferencesRepository
import com.xiaomi.desktoppet.data.PetZipImporter
import com.xiaomi.desktoppet.engine.BatteryReactionTracker
import com.xiaomi.desktoppet.engine.BehaviorScheduler
import com.xiaomi.desktoppet.engine.CatSocialSnapshot
import com.xiaomi.desktoppet.engine.CompanionStats
import com.xiaomi.desktoppet.engine.CompanionStatsEngine
import com.xiaomi.desktoppet.engine.CompanionTools
import com.xiaomi.desktoppet.engine.DndCatInput
import com.xiaomi.desktoppet.engine.DndSettleAction
import com.xiaomi.desktoppet.engine.DualChaseMode
import com.xiaomi.desktoppet.engine.EdgeHideController
import com.xiaomi.desktoppet.engine.EdgeHideLayout
import com.xiaomi.desktoppet.engine.ForegroundSceneMode
import com.xiaomi.desktoppet.engine.ForegroundSceneState
import com.xiaomi.desktoppet.engine.HideStage
import com.xiaomi.desktoppet.engine.HideTapAction
import com.xiaomi.desktoppet.engine.InteractionKind
import com.xiaomi.desktoppet.engine.KeyboardAvoidanceController
import com.xiaomi.desktoppet.engine.KeyboardState
import com.xiaomi.desktoppet.engine.PetSizeMetrics
import com.xiaomi.desktoppet.engine.PetSoundEvent
import com.xiaomi.desktoppet.engine.PetSoundPlayer
import com.xiaomi.desktoppet.engine.PhysicsEngine
import com.xiaomi.desktoppet.engine.PhysicsEvent
import com.xiaomi.desktoppet.engine.PomodoroPhase
import com.xiaomi.desktoppet.engine.ScreenBounds
import com.xiaomi.desktoppet.engine.SocialCommand
import com.xiaomi.desktoppet.engine.SocialCoordinator
import com.xiaomi.desktoppet.model.AppPetConfig
import com.xiaomi.desktoppet.model.DuoManifest
import com.xiaomi.desktoppet.model.DuoManifestParser
import com.xiaomi.desktoppet.model.DuoSceneSpec
import com.xiaomi.desktoppet.model.HideAnchor
import com.xiaomi.desktoppet.model.ManifestParser
import com.xiaomi.desktoppet.model.PetInstanceConfig
import com.xiaomi.desktoppet.model.PetManifest
import com.xiaomi.desktoppet.model.PetState
import com.xiaomi.desktoppet.model.StateSpec
import com.xiaomi.desktoppet.ui.MainActivity
import java.io.File
import kotlin.math.abs
import kotlin.math.roundToInt
import kotlin.random.Random

class PetOverlayService : Service(), QuickMenuOverlay.Callbacks {

    private lateinit var windowManager: WindowManager
    private lateinit var notificationManager: NotificationManager
    private lateinit var repository: PetPreferencesRepository
    private lateinit var spriteCache: SpriteCache
    private lateinit var companionTools: CompanionTools

    private val mainHandler = Handler(Looper.getMainLooper())
    private val socialCoordinator = SocialCoordinator(
        nowMs = { SystemClock.elapsedRealtime() },
    )
    private val controllers = LinkedHashMap<String, PetInstanceController>()

    private var quickMenuOverlay: QuickMenuOverlay? = null
    private var touchChaseOverlay: TouchChaseOverlay? = null
    private var soundPlayer: PetSoundPlayer? = null
    private var batteryTracker: BatteryReactionTracker? = null
    private var batteryReceiver: BroadcastReceiver? = null
    private var isLowBatteryUnplugged: Boolean = false
    private var companionStats: CompanionStats = CompanionStats()
    private var duoManifest: DuoManifest? = null
    private var activeDuoOverlay: ActiveDuoOverlay? = null
    private var sharedBowlView: DuoOverlayView? = null
    private var sharedBowlParams: WindowManager.LayoutParams? = null
    private val fadingOutDuoViews = LinkedHashSet<DuoOverlayView>()
    private var topZPetId: String? = null
    private var appConfig: AppPetConfig = AppPetConfig()
    private var primaryPetId: String = PetManifest.DEFAULT_PET_ID
    private var serviceReady: Boolean = false
    private var motionActive: Boolean = false
    private var notificationIdCounter: Int = 2000

    private var imeProbeView: View? = null
    private var imeProbeLayoutListener: ViewTreeObserver.OnGlobalLayoutListener? = null
    private var imeProbeLastInsetVisible: Boolean = false
    private var imeProbeLastInsetBottom: Int = 0
    private var activeKeyboardState: KeyboardState = KeyboardState()
    private var pendingKeyboardState: KeyboardState? = null
    private var activeSceneState: ForegroundSceneState = ForegroundSceneState()
    private var pendingSceneState: ForegroundSceneState? = null
    private var sceneAutoHidden: Boolean = false
    private var allPetsHidden: Boolean = false
    private val imeProbeRect = Rect()

    private fun isGloballyHidden(): Boolean = sceneAutoHidden || allPetsHidden

    private val keyboardDebounceRunnable = Runnable {
        val next = pendingKeyboardState ?: return@Runnable
        pendingKeyboardState = null
        if (serviceReady) {
            applyKeyboardStateChange(next)
        }
    }

    private val sceneDebounceRunnable = Runnable {
        val next = pendingSceneState ?: return@Runnable
        pendingSceneState = null
        if (serviceReady) {
            applySceneStateChange(next)
        }
    }

    private val keyboardListener: (KeyboardState) -> Unit = { state ->
        mainHandler.post {
            if (serviceReady) {
                scheduleKeyboardStateChange(state)
            }
        }
    }

    private val sceneListener: (ForegroundSceneState) -> Unit = { scene ->
        mainHandler.post {
            if (serviceReady) {
                scheduleSceneStateChange(scene)
            }
        }
    }

    private val density: Float
        get() = resources.displayMetrics.density.coerceAtLeast(1f)

    private val motionRunnable = object : Runnable {
        override fun run() {
            stepAllMotion()
            if (motionActive) {
                mainHandler.postDelayed(this, MOTION_INTERVAL_MS)
            }
        }
    }

    private val socialTickRunnable = object : Runnable {
        override fun run() {
            if (!serviceReady) return
            runSocialTick()
            mainHandler.postDelayed(this, SocialCoordinator.SCAN_INTERVAL_MS)
        }
    }

    private val decayRunnable = object : Runnable {
        override fun run() {
            if (!serviceReady) return
            for (c in controllers.values) {
                c.petState = c.petState.tickDecay()
                repository.saveState(c.petId, c.petState)
            }
            refreshNotification()
            publishSnapshot()
            mainHandler.postDelayed(this, DECAY_INTERVAL_MS)
        }
    }

    private val duoAnimRunnable = object : Runnable {
        override fun run() {
            val duo = activeDuoOverlay ?: return
            if (!serviceReady) return
            val count = duo.spec.frames.size
            if (count <= 0) return
            val next = duo.frameIndex + 1
            duo.frameIndex = if (next >= count) {
                if (duo.spec.loop) 0 else count - 1
            } else {
                next
            }
            renderActiveDuoFrame(duo)
            val intervalMs = (1000.0 / duo.spec.fps.coerceAtLeast(0.5f)).roundToInt().coerceAtLeast(16)
            mainHandler.postDelayed(this, intervalMs.toLong())
        }
    }

    private val duoEndRunnable = Runnable {
        interruptActiveDuoEaster("timeout")
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        windowManager = getSystemService(WINDOW_SERVICE) as WindowManager
        notificationManager = getSystemService(NOTIFICATION_SERVICE) as NotificationManager
        repository = PetPreferencesRepository(this)
        createNotificationChannels()
        startForegroundCompat()

        if (!Settings.canDrawOverlays(this)) {
            Toast.makeText(this, "请先在系统设置中开启“悬浮窗权限”", Toast.LENGTH_LONG).show()
            stopSelf()
            return
        }

        val manifests = ManifestParser.loadAllFromAssets(assets, importedPetsRoot())
        if (manifests.isEmpty()) {
            Toast.makeText(this, "未找到小咪素材清单，请重新安装", Toast.LENGTH_LONG).show()
            stopSelf()
            return
        }

        spriteCache = SpriteCache(assets)
        duoManifest = DuoManifestParser.loadFromAssets(assets)
        duoManifest?.let { dm ->
            socialCoordinator.configureDuoAssets(
                sceneKeys = dm.availableSceneKeys,
                minScaleRatio = dm.minScaleRatio,
                maxScaleRatio = dm.maxScaleRatio,
            )
        }
        socialCoordinator.armInitialQuietPeriod()
        val knownIds = manifests.map { it.petId }
        val defaultPercents = manifests.associate { it.petId to it.defaultScalePercent }
        companionStats = repository.loadCompanionStats()
        val loadedCfg = repository.loadAppConfig(knownIds, defaultPercents)
        appConfig = loadedCfg
            .copy(
                lowDisturbanceMode = false,
                companionStatsJson = companionStats.toJson(),
            )
            .clamped()
        if (loadedCfg.lowDisturbanceMode) {
            repository.saveAppConfig(appConfig)
        }
        primaryPetId = if (manifests.any { it.petId == PetManifest.DEFAULT_PET_ID }) {
            PetManifest.DEFAULT_PET_ID
        } else {
            manifests.first().petId
        }

        val primaryManifest = manifests.first { it.petId == primaryPetId }
        soundPlayer = PetSoundPlayer(
            context = this,
            enabled = appConfig.soundFxEnabled,
            customSfxDir = File(filesDir, PetSoundPlayer.CUSTOM_SFX_DIR_NAME),
        ).apply {
            lowDisturbance = appConfig.lowDisturbanceMode
        }
        batteryTracker = BatteryReactionTracker(petName = primaryManifest.petName)
        registerBatteryReceiver()
        companionTools = CompanionTools(
            scheduler = BehaviorScheduler(
                availableStates = primaryManifest.states.keys,
                petName = primaryManifest.petName,
            ),
            workMin = appConfig.pomodoroWorkMin,
            breakMin = appConfig.pomodoroBreakMin,
            waterIntervalMin = appConfig.waterIntervalMin,
            onReminder = { title, message -> handleReminder(title, message) },
            onStatusChanged = {
                refreshNotification()
                publishSnapshot()
            },
        )
        if (appConfig.waterReminderEnabled) {
            companionTools.setWaterReminder(true)
        }

        quickMenuOverlay = QuickMenuOverlay(this, windowManager, this)
        touchChaseOverlay = TouchChaseOverlay(this, windowManager)

        manifests.forEachIndexed { index, manifest ->
            val instCfg = appConfig.petConfig(manifest.petId, manifest.defaultScalePercent)
            val state = repository.loadState(manifest.petId)
            val controller = PetInstanceController(
                slotIndex = index,
                manifest = manifest,
                petState = state,
                instanceConfig = instCfg,
            )
            controllers[manifest.petId] = controller
            if (instCfg.isEffectivelyVisible) {
                controller.attach()
                val savedAnchor = instCfg.hideAnchor
                if (savedAnchor != null) {
                    controller.enterHide(savedAnchor, HideStage.HIDDEN, persist = false)
                } else {
                    controller.setState("stand")
                }
            }
        }

        serviceReady = true
        if (appConfig.lowDisturbanceMode) {
            applyLowDisturbanceMode(enabled = true, persist = false)
        }

        attachImeProbe()
        PetKeyboardBus.subscribe(keyboardListener)
        PetKeyboardBus.subscribeScene(sceneListener)

        mainHandler.postDelayed(socialTickRunnable, SocialCoordinator.SCAN_INTERVAL_MS)
        mainHandler.postDelayed(decayRunnable, DECAY_INTERVAL_MS)
        refreshNotification()
        publishSnapshot()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (!serviceReady) {
            return START_NOT_STICKY
        }

        val targetPetId = intent?.getStringExtra(EXTRA_PET_ID)?.takeIf { it.isNotBlank() } ?: primaryPetId

        when (intent?.action) {
            ACTION_START -> {
                if (allPetsHidden) {
                    setAllPetsHidden(false)
                }
            }

            ACTION_STOP -> {
                stopSelf()
                return START_NOT_STICKY
            }

            ACTION_SET_ALL_HIDDEN -> {
                val hidden = intent.getBooleanExtra(EXTRA_ENABLED, !allPetsHidden)
                setAllPetsHidden(hidden)
            }

            ACTION_TOGGLE_ALL_HIDDEN -> {
                setAllPetsHidden(!allPetsHidden)
            }

            ACTION_FEED -> {
                val snack = intent.getStringExtra(EXTRA_SNACK_TYPE) ?: "fish"
                feedPet(targetPetId, snack)
            }

            ACTION_SET_POSE -> {
                val pose = intent.getStringExtra(EXTRA_POSE) ?: "stand"
                triggerPose(targetPetId, pose)
            }

            ACTION_TRIGGER_EASTER -> {
                controllers[targetPetId]?.triggerEasterEgg(null)
            }

            ACTION_SET_SCALE -> {
                val legacyScale = intent.getFloatExtra(EXTRA_SCALE, 0.72f)
                val percent = PetInstanceConfig.legacyScaleToPercent(legacyScale)
                setPetScalePercent(targetPetId, percent)
            }

            ACTION_SET_SCALE_PERCENT -> {
                val fallback = appConfig.petConfig(targetPetId).scalePercent
                val percent = intent.getIntExtra(EXTRA_SCALE_PERCENT, fallback)
                setPetScalePercent(targetPetId, percent)
            }

            ACTION_SET_PET_VISIBLE -> {
                val visible = intent.getBooleanExtra(EXTRA_ENABLED, true)
                setPetVisible(targetPetId, visible)
            }

            ACTION_SET_LOW_DISTURBANCE -> {
                val enabled = intent.getBooleanExtra(EXTRA_ENABLED, !appConfig.lowDisturbanceMode)
                applyLowDisturbanceMode(enabled, persist = true)
            }

            ACTION_HIDE_EDGE -> {
                val anchor = HideAnchor.fromName(intent.getStringExtra(EXTRA_HIDE_ANCHOR))
                hidePetToEdge(targetPetId, anchor)
            }

            ACTION_HIDE_TOP -> {
                hidePetToTop(targetPetId)
            }

            ACTION_HIDE_CORNER -> {
                val anchor = HideAnchor.fromName(intent.getStringExtra(EXTRA_HIDE_ANCHOR))
                hidePetToCorner(targetPetId, anchor)
            }

            ACTION_SET_AVOID_KEYBOARD -> {
                val enabled = intent.getBooleanExtra(EXTRA_ENABLED, appConfig.avoidKeyboard)
                setAvoidKeyboard(enabled)
            }

            ACTION_SET_TOUCH_INTERACTIVE -> {
                val enabled = intent.getBooleanExtra(EXTRA_ENABLED, !appConfig.touchInteractive)
                setTouchInteractive(enabled)
            }

            ACTION_TOGGLE_TOUCH_INTERACTIVE -> {
                setTouchInteractive(!appConfig.touchInteractive)
            }

            ACTION_RESTORE_NOTIFICATION -> {
                refreshNotification()
            }

            ACTION_RECALL_PET -> {
                recallPet(targetPetId, announce = true)
            }

            ACTION_RECALL_ALL, ACTION_RECALL_CORNER -> {
                recallAllPets(announce = true)
            }

            ACTION_SET_BUBBLE_ENABLED -> {
                val enabled = intent.getBooleanExtra(EXTRA_ENABLED, appConfig.bubbleEnabled)
                setBubbleEnabled(enabled)
            }

            ACTION_TOGGLE_POMODORO -> {
                companionTools.togglePomodoro()
            }

            ACTION_SET_WATER_REMINDER -> {
                val enabled = intent.getBooleanExtra(EXTRA_ENABLED, !companionTools.waterEnabled)
                setWaterReminder(enabled)
            }

            ACTION_TRIGGER_DUO_INTERACTION -> {
                val preferredScene = intent.getStringExtra(EXTRA_DUO_SCENE_KEY)
                triggerManualDuoInteraction(preferredScene)
            }

            ACTION_START_TOUCH_CHASE -> {
                launchTouchChase(targetPetId)
            }

            ACTION_RELOAD_PETS -> {
                reloadPetCatalog()
            }

            ACTION_SET_SOUND_FX -> {
                val enabled = intent.getBooleanExtra(EXTRA_ENABLED, appConfig.soundFxEnabled)
                setSoundFxEnabled(enabled)
            }

            ACTION_SET_ACCESSORY -> {
                val accessoryId = intent.getStringExtra(EXTRA_ACCESSORY_ID)
                    ?: PetInstanceConfig.DEFAULT_ACCESSORY_ID
                setPetAccessory(targetPetId, accessoryId)
            }

            ACTION_SET_INTERACTION_FX -> {
                val fxId = intent.getStringExtra(EXTRA_INTERACTION_FX)
                    ?: CompanionStatsEngine.DEFAULT_INTERACTION_FX
                setInteractionFx(fxId)
            }
        }
        return START_STICKY
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        if (!serviceReady) return
        if (activeDuoOverlay != null) {
            interruptActiveDuoEaster("config_change")
        }
        val bounds = computeScreenBounds()
        for (c in controllers.values) {
            c.onScreenBoundsChanged(bounds)
        }
        persistAppConfig()
    }

    override fun onDestroy() {
        serviceReady = false
        motionActive = false
        unregisterBatteryReceiver()
        PetKeyboardBus.unsubscribe(keyboardListener)
        PetKeyboardBus.unsubscribeScene(sceneListener)
        detachImeProbe()
        mainHandler.removeCallbacksAndMessages(null)
        endActiveDuoOverlay(immediate = true)
        hideSharedBowlOverlay()
        cleanupFadingOutDuoViews()
        socialCoordinator.cancelAll(applyCooldown = false)

        soundPlayer?.release()
        soundPlayer = null
        batteryTracker = null

        if (::companionTools.isInitialized) {
            companionTools.stopAll()
        }
        quickMenuOverlay?.dismiss()
        quickMenuOverlay = null
        touchChaseOverlay?.dismiss()
        touchChaseOverlay = null

        for (c in controllers.values) {
            c.destroy()
            if (::repository.isInitialized) {
                repository.saveState(c.petId, c.petState)
            }
        }
        if (::repository.isInitialized) {
            persistAppConfig()
        }
        if (::spriteCache.isInitialized) {
            spriteCache.clear()
        }

        val stoppedPets = LinkedHashMap<String, PetInstanceSnapshot>()
        for (c in controllers.values) {
            stoppedPets[c.petId] = c.toSnapshot().copy(attached = false)
        }
        controllers.clear()

        PetRuntimeBus.publish(
            PetRuntimeSnapshot(
                running = false,
                primaryPetId = primaryPetId,
                appConfig = appConfig,
                pets = stoppedPets,
                pomodoroPhase = PomodoroPhase.IDLE,
                pomodoroRemainingMin = 0,
                waterEnabled = appConfig.waterReminderEnabled,
            ),
        )
        super.onDestroy()
    }

    // ---- Screen & Safe Bounds + Keyboard Avoidance ----

    private fun computeFullScreenBottomPx(): Int {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            windowManager.currentWindowMetrics.bounds.bottom
        } else {
            val dm = DisplayMetrics()
            @Suppress("DEPRECATION")
            windowManager.defaultDisplay.getRealMetrics(dm)
            dm.heightPixels
        }
    }

    private fun computeFullScreenRightPx(): Int {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            windowManager.currentWindowMetrics.bounds.right
        } else {
            val dm = DisplayMetrics()
            @Suppress("DEPRECATION")
            windowManager.defaultDisplay.getRealMetrics(dm)
            dm.widthPixels
        }
    }

    private fun computeHideBoundsFor(anchor: HideAnchor, baseBounds: ScreenBounds): ScreenBounds {
        return if (anchor == HideAnchor.LEFT_EDGE || anchor == HideAnchor.RIGHT_EDGE) {
            // Hug the physical left/right glass bezel so side-peeking sprites never float away from the edge.
            baseBounds.copy(
                left = 0,
                right = computeFullScreenRightPx().coerceAtLeast(baseBounds.right),
            )
        } else {
            baseBounds
        }
    }

    private fun computeRawScreenBounds(): ScreenBounds {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val metrics = windowManager.currentWindowMetrics
            val rect = metrics.bounds
            val insets = metrics.windowInsets.getInsetsIgnoringVisibility(
                WindowInsets.Type.systemBars() or
                    WindowInsets.Type.displayCutout() or
                    WindowInsets.Type.systemGestures(),
            )
            EdgeHideController.computeSafeBounds(
                screenLeft = rect.left,
                screenTop = rect.top,
                screenRight = rect.right,
                screenBottom = rect.bottom,
                insetLeft = insets.left,
                insetTop = insets.top,
                insetRight = insets.right,
                insetBottom = insets.bottom,
            )
        } else {
            val dm = DisplayMetrics()
            @Suppress("DEPRECATION")
            windowManager.defaultDisplay.getRealMetrics(dm)
            val statusBarH = getSystemDimenPx("status_bar_height", (24f * density).roundToInt())
            val navBarH = getSystemDimenPx("navigation_bar_height", (42f * density).roundToInt())
            val gestureMargin = (12f * density).roundToInt()
            EdgeHideController.computeSafeBounds(
                screenLeft = 0,
                screenTop = 0,
                screenRight = dm.widthPixels,
                screenBottom = dm.heightPixels,
                insetLeft = gestureMargin,
                insetTop = statusBarH,
                insetRight = gestureMargin,
                insetBottom = navBarH,
            )
        }
    }

    private fun computeScreenBounds(): ScreenBounds {
        val raw = computeRawScreenBounds()
        if (!appConfig.avoidKeyboard || !activeKeyboardState.visible) {
            return raw
        }
        return KeyboardAvoidanceController.effectiveBoundsForKeyboard(
            baseSafeBounds = raw,
            keyboardState = activeKeyboardState,
            screenBottomPx = computeFullScreenBottomPx(),
            minUsableHeightPx = (KeyboardAvoidanceController.MIN_USABLE_ABOVE_KEYBOARD_DP * density).roundToInt(),
            gapPx = (KeyboardAvoidanceController.KEYBOARD_GAP_DP * density).roundToInt(),
        )
    }

    private fun attachImeProbe() {
        if (imeProbeView != null) return
        val probe = View(this).apply {
            isClickable = false
            isFocusable = false
        }
        val params = WindowManager.LayoutParams(
            1,
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.END
            alpha = 0f
            @Suppress("DEPRECATION")
            softInputMode = WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE
        }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            probe.setOnApplyWindowInsetsListener { v, insets ->
                imeProbeLastInsetVisible = insets.isVisible(WindowInsets.Type.ime())
                imeProbeLastInsetBottom = insets.getInsets(WindowInsets.Type.ime()).bottom
                inspectImeProbe(v)
                insets
            }
        }

        val layoutListener = ViewTreeObserver.OnGlobalLayoutListener {
            inspectImeProbe(probe)
        }
        probe.viewTreeObserver.addOnGlobalLayoutListener(layoutListener)

        try {
            windowManager.addView(probe, params)
            imeProbeView = probe
            imeProbeLayoutListener = layoutListener
        } catch (_: Exception) {
            try {
                probe.viewTreeObserver.removeOnGlobalLayoutListener(layoutListener)
            } catch (_: Exception) {
            }
            imeProbeView = null
            imeProbeLayoutListener = null
        }
    }

    private fun detachImeProbe() {
        val probe = imeProbeView ?: return
        val listener = imeProbeLayoutListener
        imeProbeView = null
        imeProbeLayoutListener = null
        if (listener != null) {
            try {
                probe.viewTreeObserver.removeOnGlobalLayoutListener(listener)
            } catch (_: Exception) {
            }
        }
        try {
            windowManager.removeView(probe)
        } catch (_: Exception) {
        }
    }

    private fun inspectImeProbe(probe: View) {
        if (!serviceReady) return
        val screenH = computeFullScreenBottomPx()
        val rawBounds = computeRawScreenBounds()
        imeProbeRect.setEmpty()
        try {
            probe.getWindowVisibleDisplayFrame(imeProbeRect)
        } catch (_: Exception) {
            return
        }
        val state = KeyboardAvoidanceController.detectProbeKeyboardState(
            screenHeightPx = screenH,
            imeInsetBottomPx = imeProbeLastInsetBottom,
            imeInsetVisible = imeProbeLastInsetVisible,
            visibleFrameBottomPx = imeProbeRect.bottom,
            probeViewHeightPx = probe.height,
            navBarInsetPx = (screenH - rawBounds.bottom).coerceAtLeast(0),
            statusBarInsetPx = rawBounds.top.coerceAtLeast(0),
            minKeyboardHeightPx = (KeyboardAvoidanceController.MIN_KEYBOARD_HEIGHT_DP * density).roundToInt(),
        )
        PetKeyboardBus.updateFromOverlayProbe(state)
    }

    private fun scheduleSceneStateChange(scene: ForegroundSceneState) {
        if (scene.mode == activeSceneState.mode && scene.className == activeSceneState.className) {
            return
        }
        pendingSceneState = scene
        mainHandler.removeCallbacks(sceneDebounceRunnable)
        val delayMs = if (scene.mode == ForegroundSceneMode.HIDE_COMPLETELY) {
            SCENE_HIDE_DEBOUNCE_MS
        } else {
            SCENE_SHOW_DEBOUNCE_MS
        }
        mainHandler.postDelayed(sceneDebounceRunnable, delayMs)
    }

    private fun applySceneStateChange(nextScene: ForegroundSceneState) {
        activeSceneState = nextScene
        val shouldHide = appConfig.avoidKeyboard && nextScene.mode == ForegroundSceneMode.HIDE_COMPLETELY
        if (shouldHide == sceneAutoHidden) return
        sceneAutoHidden = shouldHide

        if (shouldHide) {
            soundPlayer?.lowDisturbance = true
            applySocialCommands(socialCoordinator.cancelAll(applyCooldown = false, endReason = "scene_hide"))
            endActiveDuoOverlay(immediate = true)
            hideSharedBowlOverlay()
            for (c in controllers.values) {
                c.setSceneAutoHidden(true)
            }
        } else {
            val stillHidden = isGloballyHidden()
            soundPlayer?.lowDisturbance = appConfig.lowDisturbanceMode || stillHidden
            for (c in controllers.values) {
                c.setSceneAutoHidden(stillHidden)
            }
            if (!stillHidden && appConfig.avoidKeyboard && activeKeyboardState.visible) {
                applyKeyboardStateChange(activeKeyboardState)
            }
        }
        publishSnapshot()
    }

    private fun scheduleKeyboardStateChange(state: KeyboardState) {
        val current = activeKeyboardState
        val significantChange = state.visible != current.visible ||
            (state.visible && abs(state.topPx - current.topPx) >= (18f * density).roundToInt())
        if (!significantChange) {
            return
        }
        pendingKeyboardState = state
        mainHandler.removeCallbacks(keyboardDebounceRunnable)
        val delayMs = if (state.visible) KEYBOARD_OPEN_DEBOUNCE_MS else KEYBOARD_CLOSE_DEBOUNCE_MS
        mainHandler.postDelayed(keyboardDebounceRunnable, delayMs)
    }

    private fun applyKeyboardStateChange(nextState: KeyboardState) {
        activeKeyboardState = nextState
        if (!appConfig.avoidKeyboard || sceneAutoHidden) return

        if (nextState.visible) {
            val rawBounds = computeRawScreenBounds()
            val screenBottom = computeFullScreenBottomPx()
            val imeTop = KeyboardAvoidanceController.resolveKeyboardTopPx(
                baseSafeBounds = rawBounds,
                keyboardState = nextState,
                screenBottomPx = screenBottom,
            ) ?: return
            val gapPx = (KeyboardAvoidanceController.KEYBOARD_GAP_DP * density).roundToInt()
            val inputBarClearancePx = (KeyboardAvoidanceController.INPUT_BAR_CLEARANCE_DP * density).roundToInt()
            val topBarClearancePx = (KeyboardAvoidanceController.TOP_APP_BAR_CLEARANCE_DP * density).roundToInt()
            val boundsAboveKb = computeScreenBounds()

            applySocialCommands(socialCoordinator.cancelAll(applyCooldown = false, endReason = "keyboard"))
            endActiveDuoOverlay()

            val occupiedSideAnchors = LinkedHashSet<HideAnchor>()
            val toDodge = ArrayList<PetInstanceController>()

            for (c in controllers.values) {
                c.cancelKeyboardLingerReturn()
                if (!c.overlayAttached || c.isDragging) continue
                val params = c.petParams ?: continue
                val overlaps = KeyboardAvoidanceController.overlapsKeyboard(
                    windowY = params.y,
                    windowHeight = params.height,
                    keyboardTopPx = imeTop,
                    gapPx = gapPx,
                )
                val alreadySafeHidden = c.hideStage != HideStage.NONE && !overlaps && c.hideAnchor != null
                if (alreadySafeHidden) {
                    val existing = c.hideAnchor!!
                    if (existing == HideAnchor.LEFT_EDGE || existing == HideAnchor.RIGHT_EDGE) {
                        occupiedSideAnchors.add(existing)
                    }
                } else if (overlaps || c.hideStage == HideStage.NONE) {
                    toDodge.add(c)
                }
            }

            if (toDodge.isEmpty()) return

            val assignedAnchors = KeyboardAvoidanceController.assignKeyboardSideAnchors(
                catsByX = toDodge.map { it.petId to (it.physics.posX + it.currentFullWidth() * 0.5f) },
                safeBoundsAboveKeyboard = boundsAboveKb,
                occupiedSideAnchors = occupiedSideAnchors,
            )

            val sideBoundsAboveKb = boundsAboveKb.copy(
                top = (boundsAboveKb.top + topBarClearancePx).coerceAtMost(boundsAboveKb.bottom - 100),
                bottom = (imeTop - inputBarClearancePx).coerceIn(
                    (boundsAboveKb.top + topBarClearancePx + 100).coerceAtMost(boundsAboveKb.bottom),
                    boundsAboveKb.bottom,
                ),
            )
            toDodge.forEachIndexed { idx, c ->
                if (!c.keyboardAutoDodged) {
                    c.keyboardAutoDodged = true
                    c.preKeyboardHideAnchor = if (c.hideStage != HideStage.NONE) c.hideAnchor else null
                    c.preKeyboardPosX = c.physics.posX.roundToInt()
                }
                val dodgeAnchor = assignedAnchors[c.petId] ?: HideAnchor.LEFT_EDGE
                val dodgeY = KeyboardAvoidanceController.computeKeyboardDodgeSideY(
                    safeBoundsAboveKeyboard = boundsAboveKb,
                    keyboardTopPx = imeTop,
                    fullHeight = c.currentFullHeight(),
                    inputBarClearancePx = inputBarClearancePx,
                    topAppBarClearancePx = topBarClearancePx,
                    slotIndex = idx,
                )
                c.enterHide(
                    anchor = dodgeAnchor,
                    stage = HideStage.HIDDEN,
                    persist = false,
                    animate = true,
                    fromDrag = true,
                    overrideY = dodgeY,
                    customDurationMs = EdgeHideController.KEYBOARD_DODGE_ANIM_MS,
                    customInOutEase = true,
                    verticalBoundsOverride = sideBoundsAboveKb,
                )
            }
            publishSnapshot()
        } else {
            // Keyboard closed: DO NOT immediately pop/flash cats back out!
            // Let auto-dodged cats linger calmly on the left/right edges for 5..9s (staggered)
            // before smoothly sliding down along the edge.
            var lingerSlot = 0
            val fullBounds = computeScreenBounds()
            for (c in controllers.values) {
                if (!c.overlayAttached) continue
                if (c.keyboardAutoDodged) {
                    if (c.isDragging) {
                        c.keyboardAutoDodged = false
                        c.preKeyboardHideAnchor = null
                        c.preKeyboardPosX = null
                        continue
                    }
                    val lingerMs = KeyboardAvoidanceController.computePostKeyboardLingerMs(lingerSlot++)
                    c.scheduleKeyboardLingerReturn(lingerMs)
                } else if (!c.isDragging && c.hideStage == HideStage.NONE) {
                    val groundY = fullBounds.groundYFor(c.currentWindowHeight()).toFloat()
                    if (c.physics.posY < groundY - 8f * density) {
                        c.physics.startFall()
                        c.setState("fall")
                    }
                }
            }
            publishSnapshot()
        }
    }

    private fun getSystemDimenPx(name: String, fallback: Int): Int {
        val id = resources.getIdentifier(name, "dimen", "android")
        return if (id > 0) resources.getDimensionPixelSize(id) else fallback
    }

    private fun occupiedHideAnchors(excludePetId: String? = null): Set<HideAnchor> {
        val set = LinkedHashSet<HideAnchor>()
        for (c in controllers.values) {
            if (c.petId == excludePetId) continue
            if (c.overlayAttached && c.hideStage != HideStage.NONE && c.hideAnchor != null) {
                set.add(c.hideAnchor!!)
            }
        }
        return set
    }

    private fun occupiedSideVerticalRanges(anchor: HideAnchor, excludePetId: String? = null): List<IntRange> {
        if (anchor != HideAnchor.LEFT_EDGE && anchor != HideAnchor.RIGHT_EDGE) return emptyList()
        val ranges = ArrayList<IntRange>()
        for (c in controllers.values) {
            if (c.petId == excludePetId) continue
            if (!c.overlayAttached || c.hideStage == HideStage.NONE || c.hideAnchor != anchor) continue
            val transition = c.activeHideTransition
            val topY = transition?.toY?.roundToInt() ?: c.currentHideLayout?.windowY ?: c.petParams?.y ?: continue
            val height = transition?.toHeight ?: c.currentHideLayout?.windowHeight ?: c.petParams?.height ?: continue
            if (height > 0) {
                ranges.add(topY..(topY + height))
            }
        }
        return ranges
    }

    // ---- Social Coordination (Blocks 01 & 02) ----

    private fun buildSocialSnapshots(bounds: ScreenBounds): List<CatSocialSnapshot> {
        return controllers.values.map { c ->
            val w = c.currentWindowWidth().toFloat()
            val h = c.currentWindowHeight().toFloat()
            CatSocialSnapshot(
                petId = c.petId,
                visible = c.instanceConfig.visible,
                scalePercent = c.instanceConfig.scalePercent,
                state = c.currentStateName,
                x = c.physics.posX,
                y = c.physics.posY,
                widthPx = w,
                heightPx = h,
                groundY = bounds.groundYFor(h.roundToInt()).toFloat(),
                bodyLeftRatio = 0.16f,
                bodyRightRatio = 0.80f,
                isDragging = c.isDragging,
                isHiddenAtEdge = c.hideStage != HideStage.NONE,
                isInGame = touchChaseOverlay?.showingPetIds()?.contains(c.petId) == true,
                walkStartMs = c.walkStartMs,
                screenLeft = bounds.left.toFloat(),
                screenRight = bounds.right.toFloat(),
                mood = c.petState.mood,
                density = density,
                hideAnchor = c.hideAnchor,
                hideStage = c.hideStage,
                availableStates = c.manifest.states.keys,
            )
        }
    }

    private fun runSocialTick() {
        if (isGloballyHidden()) return
        val bounds = computeScreenBounds()
        val commands = socialCoordinator.tick(
            cats = buildSocialSnapshots(bounds),
            lowDisturbanceMode = appConfig.lowDisturbanceMode,
        )
        applySocialCommands(commands)
    }

    private fun interruptSocialFor(petId: String) {
        val commands = socialCoordinator.onUserInterrupt(petId)
        applySocialCommands(commands)
    }

    private fun applySocialCommands(commands: List<SocialCommand>) {
        if (commands.isEmpty()) return
        for (cmd in commands) {
            when (cmd) {
                is SocialCommand.WalkTo -> {
                    val c = controllers[cmd.petId] ?: continue
                    if (!c.overlayAttached || c.isDragging || c.hideStage != HideStage.NONE) continue
                    c.socialSpeedFactor = cmd.speedFactor
                    c.walkTargetX = cmd.targetX
                    if (c.currentStateName != cmd.walkState) {
                        c.setState(
                            stateName = cmd.walkState,
                            walkTargetX = cmd.targetX,
                            isSocialDriven = true,
                        )
                    } else {
                        syncMotionLoop()
                    }
                }

                is SocialCommand.StopAndPose -> {
                    val c = controllers[cmd.petId] ?: continue
                    if (!c.overlayAttached || c.isDragging || c.hideStage != HideStage.NONE) continue
                    c.socialSpeedFactor = 1.0f
                    c.walkTargetX = null
                    val stillControlled = socialCoordinator.isControlledFollower(cmd.petId)
                    c.setState(
                        stateName = cmd.poseState,
                        autoReturnSec = if (stillControlled) null else cmd.durationSec,
                        isSocialDriven = stillControlled,
                    )
                }

                is SocialCommand.CancelSocial -> {
                    val c = controllers[cmd.petId] ?: continue
                    c.socialSpeedFactor = 1.0f
                    c.walkTargetX = null
                    if (c.flipHorizontal) {
                        c.flipHorizontal = false
                        if (c.overlayAttached) {
                            c.renderCurrentFrame()
                        }
                    }
                    if (cmd.resumeAutonomous && c.overlayAttached && !c.isDragging && c.hideStage == HideStage.NONE) {
                        if (!appConfig.lowDisturbanceMode) {
                            c.setState("stand")
                        }
                    }
                }

                is SocialCommand.SpawnHearts -> {
                    if (appConfig.lowDisturbanceMode) continue
                    val c = controllers[cmd.petId] ?: continue
                    if (!c.overlayAttached) continue
                    val params = c.petParams ?: continue
                    c.physics.spawnHearts(
                        params.width,
                        params.height,
                        density,
                        count = cmd.count,
                        fxStyle = appConfig.interactionFx,
                    )
                    c.petView?.updateHearts(c.physics.hearts)
                    syncMotionLoop()
                }

                is SocialCommand.PeekFromEdge -> {
                    if (appConfig.lowDisturbanceMode) continue
                    val c = controllers[cmd.petId] ?: continue
                    if (!c.overlayAttached || c.hideStage == HideStage.NONE) continue
                    c.peekFromEdge(autoTuckDelayMs = null)
                }

                is SocialCommand.RecallFromHide -> {
                    if (appConfig.lowDisturbanceMode) continue
                    val c = controllers[cmd.petId] ?: continue
                    if (!c.overlayAttached || c.hideStage == HideStage.NONE) continue
                    c.recallFromHide(announce = false)
                }

                is SocialCommand.SetFacingFlip -> {
                    val c = controllers[cmd.petId] ?: continue
                    if (c.flipHorizontal != cmd.flipHorizontal) {
                        c.flipHorizontal = cmd.flipHorizontal
                        if (c.overlayAttached) {
                            c.renderCurrentFrame()
                        }
                    }
                }

                is SocialCommand.BringToFront -> {
                    bringPetToFront(cmd.petId)
                }

                is SocialCommand.StartDuoEaster -> {
                    startActiveDuoOverlay(cmd)
                }

                is SocialCommand.EndDuoEaster -> {
                    endActiveDuoOverlay()
                }

                is SocialCommand.SpawnSparks -> {
                    if (appConfig.lowDisturbanceMode) continue
                    val c = controllers[cmd.petId] ?: continue
                    if (!c.overlayAttached) continue
                    val params = c.petParams ?: continue
                    c.physics.spawnSparks(
                        params.width,
                        params.height,
                        density,
                        facingLeft = c.flipHorizontal,
                        count = cmd.count,
                    )
                    c.petView?.updateHearts(c.physics.hearts)
                    syncMotionLoop()
                }

                is SocialCommand.ShowSharedBowl -> {
                    showSharedBowlOverlay(cmd.centerX, cmd.groundY, cmd.avgScale)
                }

                is SocialCommand.HideSharedBowl -> {
                    hideSharedBowlOverlay()
                }
            }
        }
        publishSnapshot()
    }

    private fun bringPetToFront(petId: String) {
        if (topZPetId == petId) return
        val c = controllers[petId] ?: return
        val view = c.petView ?: return
        val params = c.petParams ?: return
        if (!c.overlayAttached || c.isDragging || view.visibility != View.VISIBLE) return
        try {
            windowManager.removeViewImmediate(view)
            windowManager.addView(view, params)
            topZPetId = petId
        } catch (_: Exception) {
            try {
                view.bringToFront()
            } catch (_: Exception) {
            }
        }
    }

    private fun showSharedBowlOverlay(centerX: Float, groundY: Float, avgScale: Float) {
        hideSharedBowlOverlay()
        if (appConfig.lowDisturbanceMode || isGloballyHidden() || activeDuoOverlay != null) return
        val bowlPath = duoManifest?.sharedBowlPath ?: return
        val bmp = spriteCache.loadFrame(bowlPath) ?: return
        if (bmp.width <= 0 || bmp.height <= 0) return

        val bounds = computeScreenBounds()
        val aspect = bmp.height.toFloat() / bmp.width.toFloat()
        val bowlW = (44f * avgScale.coerceAtLeast(0.35f) * density)
            .roundToInt()
            .coerceIn((24f * density).roundToInt(), bounds.width)
        val bowlH = (bowlW * aspect)
            .roundToInt()
            .coerceIn(18, bounds.height)
        val leftX = (centerX - bowlW * 0.5f)
            .roundToInt()
            .coerceIn(bounds.left, maxOf(bounds.left, bounds.right - bowlW))
        val topY = (groundY - bowlH)
            .roundToInt()
            .coerceIn(bounds.top, bounds.groundYFor(bowlH))

        val bowlView = DuoOverlayView(this) {}.apply {
            updateFrame(bitmap = bmp)
        }
        val params = WindowManager.LayoutParams(
            bowlW,
            bowlH,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = leftX
            y = topY
            alpha = resolveOverlayAlpha(interactive = false, multiWindowOverlapSafe = true)
        }
        try {
            windowManager.addView(bowlView, params)
            sharedBowlView = bowlView
            sharedBowlParams = params
            syncPassThroughOverlayAlphas()
        } catch (_: Exception) {
        }
    }

    private fun hideSharedBowlOverlay() {
        val view = sharedBowlView ?: return
        sharedBowlView = null
        sharedBowlParams = null
        try {
            windowManager.removeView(view)
        } catch (_: Exception) {
        }
        syncPassThroughOverlayAlphas()
    }

    private fun startActiveDuoOverlay(cmd: SocialCommand.StartDuoEaster) {
        endActiveDuoOverlay(immediate = true)
        hideSharedBowlOverlay()
        if (appConfig.lowDisturbanceMode) return
        val manifest = duoManifest ?: return
        val spec = manifest.scene(cmd.sceneKey) ?: return
        if (spec.frames.isEmpty()) return

        val primary = controllers[cmd.primaryId] ?: return
        val partner = controllers[cmd.partnerId] ?: return
        if (!primary.overlayAttached || !partner.overlayAttached) return

        val bounds = computeScreenBounds()
        val aspect = manifest.canvasHeight.toFloat().coerceAtLeast(1f) /
            manifest.canvasWidth.toFloat().coerceAtLeast(1f)
        val minDimPx = (48f * density).roundToInt().coerceAtMost(bounds.width)
        val duoW = (BASE_DUO_DP * cmd.avgScale * spec.displayScale * density)
            .roundToInt()
            .coerceIn(minDimPx, bounds.width)
        val duoH = (duoW * aspect)
            .roundToInt()
            .coerceIn(minDimPx.coerceAtMost(bounds.height), bounds.height)
        val leftX = (cmd.centerX - duoW * 0.5f)
            .roundToInt()
            .coerceIn(bounds.left, maxOf(bounds.left, bounds.right - duoW))
        val topY = (cmd.groundY - duoH)
            .roundToInt()
            .coerceIn(bounds.top, bounds.groundYFor(duoH))

        val duoView = DuoOverlayView(this) {
            interruptActiveDuoEaster("touch")
        }.apply {
            alpha = 0f
        }
        val params = WindowManager.LayoutParams(
            duoW,
            duoH,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            resolveOverlayTouchFlags(appConfig.touchInteractive),
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = leftX
            y = topY
            alpha = resolveOverlayAlpha(appConfig.touchInteractive, multiWindowOverlapSafe = false)
        }

        try {
            windowManager.addView(duoView, params)
        } catch (_: Exception) {
            return
        }

        val durationMs = (cmd.durationSec * 1000f).roundToInt().coerceAtLeast(500).toLong()
        val duo = ActiveDuoOverlay(
            sceneKey = cmd.sceneKey,
            spec = spec,
            primaryId = cmd.primaryId,
            partnerId = cmd.partnerId,
            view = duoView,
            params = params,
            endsAtMs = SystemClock.elapsedRealtime() + durationMs,
        )
        duo.physics.spawnHearts(duoW, duoH, density, count = 4, fxStyle = appConfig.interactionFx)
        activeDuoOverlay = duo
        renderActiveDuoFrame(duo)

        // Smooth 150ms cross-fade: individual cats fade out while combined duo view fades in.
        duoView.fadeIn(DUO_FADE_DURATION_MS)
        primary.petView?.fadeOut(DUO_FADE_DURATION_MS) {
            if (activeDuoOverlay === duo) {
                primary.petView?.visibility = View.GONE
            }
        }
        partner.petView?.fadeOut(DUO_FADE_DURATION_MS) {
            if (activeDuoOverlay === duo) {
                partner.petView?.visibility = View.GONE
            }
        }

        val intervalMs = (1000.0 / spec.fps.coerceAtLeast(0.5f)).roundToInt().coerceAtLeast(16)
        mainHandler.removeCallbacks(duoAnimRunnable)
        mainHandler.removeCallbacks(duoEndRunnable)
        mainHandler.postDelayed(duoAnimRunnable, intervalMs.toLong())
        mainHandler.postDelayed(duoEndRunnable, durationMs)
        syncMotionLoop()
    }

    private fun renderActiveDuoFrame(duo: ActiveDuoOverlay) {
        if (duo.spec.frames.isEmpty()) return
        val idx = duo.frameIndex % duo.spec.frames.size
        val bmp = spriteCache.loadFrame(duo.spec.frames[idx])
        duo.view.updateFrame(
            bitmap = bmp,
            heartParticles = if (appConfig.lowDisturbanceMode) emptyList() else duo.physics.hearts,
        )
    }

    private fun interruptActiveDuoEaster(reason: String) {
        val commands = socialCoordinator.onDuoEasterInterrupted(reason)
        val immediate = reason == "config_change" || reason == "hide" || reason == "scale_change"
        endActiveDuoOverlay(immediate = immediate)
        if (commands.isNotEmpty()) {
            applySocialCommands(commands)
        }
    }

    private fun endActiveDuoOverlay(immediate: Boolean = false) {
        mainHandler.removeCallbacks(duoAnimRunnable)
        mainHandler.removeCallbacks(duoEndRunnable)
        val duo = activeDuoOverlay ?: return
        activeDuoOverlay = null

        val bounds = computeScreenBounds()
        val cPrimary = controllers[duo.primaryId]
        val cPartner = controllers[duo.partnerId]
        if (cPrimary != null && cPartner != null && cPrimary.overlayAttached && cPartner.overlayAttached) {
            val duoCenterX = duo.params.x + duo.params.width * 0.5f
            val isDefaultPair = (duo.primaryId == "xiaomi" && duo.partnerId == "xiaohui") ||
                (duo.primaryId == "xiaohui" && duo.partnerId == "xiaomi")
            val (leftCtrl, rightCtrl) = when {
                isDefaultPair && duo.primaryId == "xiaomi" -> cPrimary to cPartner
                isDefaultPair -> cPartner to cPrimary
                cPrimary.physics.posX <= cPartner.physics.posX -> cPrimary to cPartner
                else -> cPartner to cPrimary
            }
            val leftW = leftCtrl.currentWindowWidth().toFloat()
            val rightW = rightCtrl.currentWindowWidth().toFloat()
            val leftBodyRightRatio = if (leftCtrl.petId == "xiaomi") 0.62f else 0.70f
            val rightBodyLeftRatio = if (rightCtrl.petId == "xiaohui") 0.23f else 0.28f
            val bodyGapPx = 4f * density
            val leftTargetX = (duoCenterX - bodyGapPx * 0.5f - leftW * leftBodyRightRatio).roundToInt()
            val rightTargetX = (duoCenterX + bodyGapPx * 0.5f - rightW * rightBodyLeftRatio).roundToInt()
            for ((ctrl, rawX) in listOf(leftCtrl to leftTargetX, rightCtrl to rightTargetX)) {
                val params = ctrl.petParams ?: continue
                val view = ctrl.petView ?: continue
                if (ctrl.hideStage != HideStage.NONE) continue
                val (cx, cy) = bounds.clampPosition(rawX, bounds.groundYFor(params.height), params.width, params.height)
                params.x = cx
                params.y = cy
                ctrl.physics.setPosition(cx.toFloat(), cy.toFloat())
                try {
                    windowManager.updateViewLayout(view, params)
                } catch (_: Exception) {
                }
            }
        }

        if (immediate) {
            duo.view.animate().cancel()
            try {
                windowManager.removeView(duo.view)
            } catch (_: Exception) {
            }
            for (id in listOf(duo.primaryId, duo.partnerId)) {
                val c = controllers[id] ?: continue
                if (c.overlayAttached && c.instanceConfig.isEffectivelyVisible && !sceneAutoHidden) {
                    c.petView?.let { v ->
                        v.animate().cancel()
                        v.alpha = 1f
                        v.visibility = View.VISIBLE
                    }
                    c.renderCurrentFrame()
                }
            }
        } else {
            fadingOutDuoViews.add(duo.view)
            duo.view.fadeOut(DUO_FADE_DURATION_MS) {
                fadingOutDuoViews.remove(duo.view)
                try {
                    windowManager.removeView(duo.view)
                } catch (_: Exception) {
                }
            }
            for (id in listOf(duo.primaryId, duo.partnerId)) {
                val c = controllers[id] ?: continue
                if (c.overlayAttached && c.instanceConfig.isEffectivelyVisible && !sceneAutoHidden) {
                    c.renderCurrentFrame()
                    c.petView?.fadeIn(DUO_FADE_DURATION_MS)
                }
            }
        }
        syncMotionLoop()
        syncPassThroughOverlayAlphas()
    }

    private fun cleanupFadingOutDuoViews() {
        val snapshot = fadingOutDuoViews.toList()
        fadingOutDuoViews.clear()
        for (view in snapshot) {
            view.animate().cancel()
            try {
                windowManager.removeView(view)
            } catch (_: Exception) {
            }
        }
    }

    // ---- Shared Motion Loop ----

    private fun syncMotionLoop() {
        val duoNeedsMotion = activeDuoOverlay?.physics?.hearts?.isNotEmpty() == true
        val needsMotion = duoNeedsMotion || controllers.values.any { it.needsMotion() }
        if (needsMotion && !motionActive) {
            motionActive = true
            mainHandler.removeCallbacks(motionRunnable)
            mainHandler.postDelayed(motionRunnable, MOTION_INTERVAL_MS)
        } else if (!needsMotion && motionActive) {
            motionActive = false
            mainHandler.removeCallbacks(motionRunnable)
        }
    }

    private fun stepAllMotion() {
        val bounds = computeScreenBounds()
        for (c in controllers.values) {
            if (c.needsMotion()) {
                c.stepMotion(bounds)
            }
        }
        activeDuoOverlay?.let { duo ->
            if (duo.physics.hearts.isNotEmpty()) {
                duo.physics.step(
                    dtSec = MOTION_INTERVAL_MS / 1000f,
                    currentState = "stand",
                    moveVxDpPerSec = 0f,
                    petWidthPx = duo.params.width,
                    petHeightPx = duo.params.height,
                    bounds = bounds,
                    density = density,
                )
                duo.view.updateHearts(if (appConfig.lowDisturbanceMode) emptyList() else duo.physics.hearts)
            }
        }
        if (!appConfig.touchInteractive) {
            syncPassThroughOverlayAlphas()
        }
        syncMotionLoop()
    }

    // ---- Service-Level Actions ----

    private fun feedPet(petId: String, snackType: String) {
        val c = controllers[petId] ?: return
        c.feed(snackType)
        val bounds = computeScreenBounds()
        val commands = socialCoordinator.onPetFed(
            fedPetId = petId,
            cats = buildSocialSnapshots(bounds),
            lowDisturbanceMode = appConfig.lowDisturbanceMode,
        )
        applySocialCommands(commands)
    }

    private fun triggerPose(petId: String, pose: String) {
        val c = controllers[petId] ?: return
        interruptSocialFor(petId)
        c.triggerPose(pose)
    }

    private fun setPetScalePercent(petId: String, scalePercent: Int) {
        val c = controllers[petId] ?: return
        val activeDuo = activeDuoOverlay
        if (activeDuo != null && (activeDuo.primaryId == petId || activeDuo.partnerId == petId)) {
            interruptActiveDuoEaster("scale_change")
        }
        c.setScalePercent(scalePercent)
        persistAppConfig()
        publishSnapshot()
    }

    private fun setPetVisible(petId: String, visible: Boolean) {
        val c = controllers[petId] ?: return
        if (!visible) {
            val activeDuo = activeDuoOverlay
            if (activeDuo != null && (activeDuo.primaryId == petId || activeDuo.partnerId == petId)) {
                interruptActiveDuoEaster("hide")
            }
        }
        c.setVisible(visible)
        persistAppConfig()
        refreshNotification()
        publishSnapshot()
    }

    private fun triggerManualDuoInteraction(preferredSceneKey: String? = null) {
        if (appConfig.lowDisturbanceMode) {
            Toast.makeText(this, "当前处于低打扰模式，请先关闭低打扰再互动哦~", Toast.LENGTH_SHORT).show()
            return
        }
        val bounds = computeScreenBounds()
        val snapshots = buildSocialSnapshots(bounds)
        val activeCount = snapshots.count { it.isOnScreenActive }
        if (activeCount < 2) {
            Toast.makeText(this, "需要至少 2 只可见且未躲藏的猫咪才能双猫互动哦~", Toast.LENGTH_SHORT).show()
            return
        }
        val commands = socialCoordinator.triggerManualDuoInteraction(
            snapshots = snapshots,
            bounds = bounds,
            density = density,
            nowMs = SystemClock.elapsedRealtime(),
            preferredSceneKey = preferredSceneKey,
        )
        applySocialCommands(commands)
    }

    private fun hidePetToEdge(petId: String, preferredAnchor: HideAnchor? = null) {
        val c = controllers[petId] ?: return
        if (!c.overlayAttached) return
        interruptSocialFor(petId)
        c.keyboardAutoDodged = false
        c.preKeyboardHideAnchor = null
        c.preKeyboardPosX = null
        val bounds = computeScreenBounds()
        val anchor = preferredAnchor ?: EdgeHideController.nearestSideEdgeAnchor(
            x = c.physics.posX,
            fullWidth = c.currentFullWidth(),
            safeBounds = bounds,
        )
        c.enterHide(anchor, HideStage.HIDDEN, persist = true, animate = true)
        publishSnapshot()
    }

    private fun hidePetToTop(petId: String) {
        val c = controllers[petId] ?: return
        if (!c.overlayAttached) return
        interruptSocialFor(petId)
        c.keyboardAutoDodged = false
        c.preKeyboardHideAnchor = null
        c.preKeyboardPosX = null
        val bounds = computeScreenBounds()
        val targetX = KeyboardAvoidanceController.computeKeyboardDodgeX(
            petX = c.physics.posX,
            fullWidth = c.currentFullWidth(),
            safeBoundsAboveKeyboard = bounds,
            slotIndex = c.slotIndex,
            totalSlots = controllers.size.coerceAtLeast(1),
        )
        c.enterHide(
            anchor = HideAnchor.TOP_EDGE,
            stage = HideStage.HIDDEN,
            persist = true,
            animate = true,
            fromDrag = true,
            overrideX = targetX,
        )
        publishSnapshot()
    }

    private fun hidePetToCorner(petId: String, preferredAnchor: HideAnchor? = null) {
        val c = controllers[petId] ?: return
        if (!c.overlayAttached) return
        interruptSocialFor(petId)
        c.keyboardAutoDodged = false
        c.preKeyboardHideAnchor = null
        c.preKeyboardPosX = null
        val bounds = computeScreenBounds()
        val anchor = EdgeHideController.chooseFreeAnchor(
            preferredAnchor = preferredAnchor,
            x = c.physics.posX,
            fullWidth = c.currentFullWidth(),
            safeBounds = bounds,
            occupiedAnchors = occupiedHideAnchors(excludePetId = petId),
            preferCorner = true,
        )
        c.enterHide(anchor, HideStage.HIDDEN, persist = true, animate = true)
        publishSnapshot()
    }

    private fun setAvoidKeyboard(enabled: Boolean) {
        appConfig = appConfig.copy(avoidKeyboard = enabled).clamped()
        persistAppConfig()
        if (!enabled) {
            if (sceneAutoHidden) {
                applySceneStateChange(ForegroundSceneState(ForegroundSceneMode.NORMAL))
            }
            for (c in controllers.values) {
                c.cancelKeyboardLingerReturn()
            }
            if (activeKeyboardState.visible) {
                applyKeyboardStateChange(KeyboardState(visible = false))
            }
        } else {
            val currentScene = PetKeyboardBus.currentSceneState
            if (currentScene.mode == ForegroundSceneMode.HIDE_COMPLETELY) {
                applySceneStateChange(currentScene)
            } else if (PetKeyboardBus.currentState.visible) {
                applyKeyboardStateChange(PetKeyboardBus.currentState)
            }
        }
        publishSnapshot()
    }

    private fun recallPet(petId: String, announce: Boolean) {
        val c = controllers[petId] ?: return
        if (!c.instanceConfig.isEffectivelyVisible) return
        if (!c.overlayAttached) {
            c.attach()
        }
        interruptSocialFor(petId)
        c.recallToScreen(announce = announce)
        persistAppConfig()
        publishSnapshot()
    }

    private fun setAllPetsHidden(hidden: Boolean) {
        if (allPetsHidden == hidden) {
            refreshNotification()
            publishSnapshot()
            return
        }
        allPetsHidden = hidden
        val effectiveHidden = isGloballyHidden()
        if (hidden) {
            quickMenuOverlay?.dismiss()
            touchChaseOverlay?.dismiss()
            applySocialCommands(socialCoordinator.cancelAll(applyCooldown = false, endReason = "user_hide_all"))
            endActiveDuoOverlay(immediate = true)
        }
        soundPlayer?.lowDisturbance = appConfig.lowDisturbanceMode || effectiveHidden
        for (c in controllers.values) {
            c.setSceneAutoHidden(effectiveHidden)
        }
        if (!effectiveHidden && appConfig.avoidKeyboard && activeKeyboardState.visible) {
            applyKeyboardStateChange(activeKeyboardState)
        }
        refreshNotification()
        publishSnapshot()
    }

    private fun recallAllPets(announce: Boolean) {
        if (allPetsHidden) {
            setAllPetsHidden(false)
        }
        applySocialCommands(socialCoordinator.cancelAll(applyCooldown = false))
        endActiveDuoOverlay()
        controllers.values.forEach { c ->
            if (c.instanceConfig.isEffectivelyVisible) {
                if (!c.overlayAttached) c.attach()
                c.recallToScreen(announce = announce && c.petId == primaryPetId)
            }
        }
        persistAppConfig()
        refreshNotification()
        publishSnapshot()
    }

    private fun applyLowDisturbanceMode(enabled: Boolean, persist: Boolean) {
        appConfig = appConfig.copy(lowDisturbanceMode = enabled).clamped()
        soundPlayer?.lowDisturbance = enabled || sceneAutoHidden
        if (enabled) {
            touchChaseOverlay?.dismiss()
            applySocialCommands(socialCoordinator.cancelAll(applyCooldown = false, endReason = "dnd"))
            endActiveDuoOverlay(immediate = true)
            val bounds = computeScreenBounds()
            val inputs = controllers.values.map { c ->
                DndCatInput(
                    petId = c.petId,
                    visible = c.instanceConfig.visible,
                    scalePercent = c.instanceConfig.scalePercent,
                    isDragging = c.isDragging,
                    x = c.physics.posX,
                    widthPx = c.currentFullWidth(),
                    existingAnchor = c.hideAnchor,
                    availableStates = c.manifest.states.keys,
                )
            }
            val decisions = EdgeHideController.planDndSettle(inputs, bounds)
            for (d in decisions) {
                val c = controllers[d.petId] ?: continue
                c.cancelDndTimers()
                c.physics.clearHearts()
                c.petView?.updateHearts(emptyList())
                when (d.action) {
                    DndSettleAction.SKIP_HIDDEN -> {
                        c.pendingDndSettle = false
                    }

                    DndSettleAction.DEFER_UNTIL_DRAG_END -> {
                        c.pendingDndSettle = true
                    }

                    DndSettleAction.SETTLE_TO_ANCHOR -> {
                        c.pendingDndSettle = false
                        val anchor = d.anchor ?: HideAnchor.BOTTOM_RIGHT_CORNER
                        if (c.overlayAttached) {
                            c.enterHide(anchor, HideStage.HIDDEN, persist = false, poseOverride = d.poseState)
                        }
                    }
                }
            }
        } else {
            for (c in controllers.values) {
                c.pendingDndSettle = false
                c.cancelDndTimers()
                if (c.overlayAttached) {
                    if (c.hideStage != HideStage.NONE) {
                        c.scheduleAutoPeekIfEligible()
                    } else {
                        c.scheduleAutonomousFromCurrent()
                    }
                }
            }
        }

        if (persist) {
            persistAppConfig()
        }
        refreshNotification()
        publishSnapshot()
    }

    private fun setBubbleEnabled(enabled: Boolean) {
        appConfig = appConfig.copy(bubbleEnabled = enabled).clamped()
        persistAppConfig()
        if (!enabled) {
            controllers.values.forEach { it.bubbleController.hide() }
        }
        publishSnapshot()
    }

    private fun resolveOverlayAlpha(
        interactive: Boolean,
        multiWindowOverlapSafe: Boolean = false,
    ): Float {
        if (interactive) return 1.0f
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            val inputManager = getSystemService(InputManager::class.java)
            val maxOpacity = inputManager?.maximumObscuringOpacityForTouch
            return computeSafePassThroughAlpha(
                systemMaxOpacity = maxOpacity,
                multiWindowOverlapSafe = multiWindowOverlapSafe,
            )
        }
        return 1.0f
    }

    private fun applyTouchInteractiveToParams(
        params: WindowManager.LayoutParams,
        interactive: Boolean,
        multiWindowOverlapSafe: Boolean = false,
    ) {
        params.flags = resolveOverlayTouchFlags(interactive)
        params.alpha = resolveOverlayAlpha(interactive, multiWindowOverlapSafe)
    }

    /**
     * Keep non-overlapping pass-through cats crisp (~78% opaque, right below Android 12+'s 80% touch ceiling),
     * and only step down to overlap-safe alpha (~53%) during the brief moments two overlay windows actually intersect.
     */
    private fun syncPassThroughOverlayAlphas() {
        if (appConfig.touchInteractive || Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return
        val visibleOverlays = ArrayList<Pair<View, WindowManager.LayoutParams>>(controllers.size + 1)
        for (c in controllers.values) {
            val view = c.petView
            val params = c.petParams
            if (c.overlayAttached && view != null && params != null && view.visibility == View.VISIBLE) {
                visibleOverlays.add(view to params)
            }
        }
        val bowlView = sharedBowlView
        val bowlParams = sharedBowlParams
        if (bowlView != null && bowlParams != null && bowlView.visibility == View.VISIBLE) {
            visibleOverlays.add(bowlView to bowlParams)
        }
        if (visibleOverlays.isEmpty()) return
        val singleAlpha = resolveOverlayAlpha(interactive = false, multiWindowOverlapSafe = false)
        val overlapAlpha = resolveOverlayAlpha(interactive = false, multiWindowOverlapSafe = true)
        for (i in visibleOverlays.indices) {
            val (view, params) = visibleOverlays[i]
            var hasOverlap = false
            for (j in visibleOverlays.indices) {
                if (i == j) continue
                val other = visibleOverlays[j].second
                if (rectsOverlap(params.x, params.y, params.width, params.height, other.x, other.y, other.width, other.height)) {
                    hasOverlap = true
                    break
                }
            }
            val targetAlpha = if (hasOverlap) overlapAlpha else singleAlpha
            if (abs(params.alpha - targetAlpha) > 0.005f) {
                params.alpha = targetAlpha
                try {
                    windowManager.updateViewLayout(view, params)
                } catch (_: Exception) {
                }
            }
        }
    }

    private fun setTouchInteractive(enabled: Boolean) {
        appConfig = appConfig.copy(touchInteractive = enabled).clamped()
        if (!enabled) {
            quickMenuOverlay?.dismiss()
        }
        for (c in controllers.values) {
            if (!enabled) {
                c.petView?.cancelPendingGestures()
                if (c.isDragging) {
                    c.onDragEnd()
                }
            }
            val view = c.petView
            val params = c.petParams
            if (c.overlayAttached && view != null && params != null) {
                applyTouchInteractiveToParams(params, enabled, multiWindowOverlapSafe = false)
                try {
                    windowManager.updateViewLayout(view, params)
                } catch (_: Exception) {
                }
            }
        }
        activeDuoOverlay?.let { duo ->
            applyTouchInteractiveToParams(duo.params, enabled, multiWindowOverlapSafe = false)
            try {
                windowManager.updateViewLayout(duo.view, duo.params)
            } catch (_: Exception) {
            }
        }
        if (!enabled) {
            syncPassThroughOverlayAlphas()
        }
        persistAppConfig()
        refreshNotification()
        publishSnapshot()
    }

    private fun setWaterReminder(enabled: Boolean) {
        appConfig = appConfig.copy(waterReminderEnabled = enabled).clamped()
        persistAppConfig()
        companionTools.setWaterReminder(enabled)
    }

    private fun importedPetsRoot(): File = File(filesDir, PetZipImporter.IMPORTED_PETS_DIR_NAME)

    private fun setSoundFxEnabled(enabled: Boolean) {
        appConfig = appConfig.copy(soundFxEnabled = enabled).clamped()
        soundPlayer?.enabled = enabled
        persistAppConfig()
        publishSnapshot()
    }

    private fun setPetAccessory(petId: String, accessoryId: String) {
        val cleanId = CompanionStatsEngine.getAccessorySpec(accessoryId).id
        val c = controllers[petId] ?: return
        c.setAccessory(cleanId)
        persistAppConfig()
        publishSnapshot()
    }

    private fun setInteractionFx(fxId: String) {
        val cleanFx = CompanionStatsEngine.normalizeInteractionFx(fxId)
        appConfig = appConfig.copy(interactionFx = cleanFx).clamped()
        persistAppConfig()
        if (!appConfig.lowDisturbanceMode && !isGloballyHidden()) {
            for (c in controllers.values) {
                val params = c.petParams ?: continue
                if (!c.overlayAttached) continue
                c.physics.spawnHearts(params.width, params.height, density, count = 2, fxStyle = cleanFx)
                c.petView?.updateHearts(c.physics.hearts)
            }
            syncMotionLoop()
        }
        publishSnapshot()
    }

    private fun recordCompanionInteraction(kind: InteractionKind) {
        companionStats = repository.recordInteraction(kind)
        appConfig = appConfig.copy(companionStatsJson = companionStats.toJson()).clamped()
        publishSnapshot()
    }

    private fun registerBatteryReceiver() {
        if (batteryReceiver != null) return
        val receiver = object : BroadcastReceiver() {
            override fun onReceive(context: Context?, intent: Intent?) {
                if (!serviceReady || intent == null) return
                val level = intent.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
                val scale = intent.getIntExtra(BatteryManager.EXTRA_SCALE, 100)
                if (level < 0 || scale <= 0) return
                val levelPercent = ((level * 100f) / scale).roundToInt().coerceIn(0, 100)
                val status = intent.getIntExtra(BatteryManager.EXTRA_STATUS, -1)
                val plugged = intent.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0)
                val isCharging = status == BatteryManager.BATTERY_STATUS_CHARGING ||
                    status == BatteryManager.BATTERY_STATUS_FULL ||
                    plugged != 0

                val reaction = batteryTracker?.update(
                    levelPercent = levelPercent,
                    isCharging = isCharging,
                    nowMs = SystemClock.elapsedRealtime(),
                ) ?: return

                isLowBatteryUnplugged = reaction.isLowBattery
                val anchorCat = controllers[primaryPetId]?.takeIf { it.overlayAttached }
                    ?: controllers.values.firstOrNull { it.overlayAttached }
                    ?: return

                if (reaction.justStartedCharging) {
                    if (!appConfig.lowDisturbanceMode &&
                        !sceneAutoHidden &&
                        anchorCat.hideStage == HideStage.NONE &&
                        !anchorCat.isDragging
                    ) {
                        anchorCat.petParams?.let { params ->
                            anchorCat.physics.spawnHearts(params.width, params.height, density, count = 2)
                        }
                        anchorCat.setState(
                            stateName = "patpat",
                            bubbleText = reaction.bubbleText,
                        )
                    } else if (!reaction.bubbleText.isNullOrBlank() && !sceneAutoHidden) {
                        anchorCat.maybeShowBubble(reaction.bubbleText)
                    }
                } else if (reaction.isLowBattery && !reaction.bubbleText.isNullOrBlank() && !sceneAutoHidden) {
                    anchorCat.maybeShowBubble(reaction.bubbleText)
                }
            }
        }
        try {
            ContextCompat.registerReceiver(
                this,
                receiver,
                IntentFilter(Intent.ACTION_BATTERY_CHANGED),
                ContextCompat.RECEIVER_NOT_EXPORTED,
            )
            batteryReceiver = receiver
        } catch (_: Exception) {
            batteryReceiver = null
        }
    }

    private fun unregisterBatteryReceiver() {
        val receiver = batteryReceiver ?: return
        batteryReceiver = null
        try {
            unregisterReceiver(receiver)
        } catch (_: Exception) {
        }
    }

    private fun reloadPetCatalog() {
        if (!serviceReady) return
        val manifests = ManifestParser.loadAllFromAssets(assets, importedPetsRoot())
        if (manifests.isEmpty()) return

        val newManifestById = manifests.associateBy { it.petId }
        val removedIds = controllers.keys.filter { it !in newManifestById }
        if (removedIds.isNotEmpty()) {
            val activeDuo = activeDuoOverlay
            if (activeDuo != null && (activeDuo.primaryId in removedIds || activeDuo.partnerId in removedIds)) {
                endActiveDuoOverlay(immediate = true)
            }
            val chaseIds = touchChaseOverlay?.showingPetIds().orEmpty()
            if (removedIds.any { it in chaseIds }) {
                touchChaseOverlay?.dismiss()
            }
            applySocialCommands(socialCoordinator.cancelAll(applyCooldown = false))
            for (removedId in removedIds) {
                controllers.remove(removedId)?.destroy()
            }
        }

        spriteCache.clear()
        val knownIds = manifests.map { it.petId }
        val defaultPercents = manifests.associate { it.petId to it.defaultScalePercent }
        val reloadedCfg = repository.loadAppConfig(knownIds, defaultPercents)
        appConfig = reloadedCfg.copy(
            lowDisturbanceMode = appConfig.lowDisturbanceMode,
            avoidKeyboard = appConfig.avoidKeyboard,
            touchInteractive = appConfig.touchInteractive,
            bubbleEnabled = appConfig.bubbleEnabled,
            soundFxEnabled = appConfig.soundFxEnabled,
            dualChaseMode = appConfig.dualChaseMode,
            companionStatsJson = companionStats.toJson(),
            waterReminderEnabled = appConfig.waterReminderEnabled,
        ).clamped()

        manifests.forEachIndexed { index, manifest ->
            if (!controllers.containsKey(manifest.petId)) {
                val instCfg = appConfig.petConfig(manifest.petId, manifest.defaultScalePercent)
                val state = repository.loadState(manifest.petId)
                val controller = PetInstanceController(
                    slotIndex = index,
                    manifest = manifest,
                    petState = state,
                    instanceConfig = instCfg,
                )
                controllers[manifest.petId] = controller
                if (instCfg.isEffectivelyVisible) {
                    controller.attach()
                    if (appConfig.lowDisturbanceMode) {
                        controller.settleForDndNow()
                    } else if (instCfg.hideAnchor != null) {
                        controller.enterHide(instCfg.hideAnchor, HideStage.HIDDEN, persist = false)
                    } else {
                        controller.setState("stand")
                    }
                }
            }
        }

        if (primaryPetId !in controllers) {
            primaryPetId = if (PetManifest.DEFAULT_PET_ID in controllers) {
                PetManifest.DEFAULT_PET_ID
            } else {
                manifests.first().petId
            }
        }

        persistAppConfig()
        refreshNotification()
        publishSnapshot()
    }

    private fun launchTouchChase(petId: String) {
        if (appConfig.lowDisturbanceMode) {
            Toast.makeText(
                this,
                "当前处于低打扰模式，请先关闭低打扰再玩追指尖小游戏",
                Toast.LENGTH_SHORT,
            ).show()
            return
        }
        val primary = controllers[petId]
            ?: controllers.values.firstOrNull { it.overlayAttached && it.instanceConfig.isEffectivelyVisible }
            ?: controllers.values.firstOrNull()
            ?: return
        val secondary = controllers.values.firstOrNull {
            it.petId != primary.petId && it.overlayAttached && it.instanceConfig.isEffectivelyVisible
        }

        quickMenuOverlay?.dismiss()
        applySocialCommands(socialCoordinator.cancelAll(applyCooldown = false))
        endActiveDuoOverlay(immediate = true)

        val primaryWasAttached = primary.overlayAttached
        val primaryPrevX = primary.physics.posX
        val secondaryWasHidden = secondary != null && secondary.hideStage != HideStage.NONE
        val secondaryPrevX = secondary?.physics?.posX
        if (primaryWasAttached) {
            primary.petView?.visibility = View.GONE
        }

        val initialMode = if (secondary != null) {
            appConfig.resolvedDualChaseMode()
        } else {
            DualChaseMode.CO_POUNCE
        }
        var currentDualMode = initialMode

        fun setSecondarySpectating(spectate: Boolean) {
            val sec = secondary ?: return
            if (!sec.overlayAttached || !sec.instanceConfig.isEffectivelyVisible) return
            if (spectate) {
                sec.petView?.let { v ->
                    v.animate().cancel()
                    v.alpha = 1f
                    v.visibility = if (sceneAutoHidden) View.INVISIBLE else View.VISIBLE
                }
                val bounds = computeScreenBounds()
                val sideAnchor = EdgeHideController.nearestSideEdgeAnchor(
                    x = sec.physics.posX,
                    fullWidth = sec.currentFullWidth(),
                    safeBounds = bounds,
                )
                val peekPose = EdgeHideController.recommendedPoseState(sideAnchor, sec.manifest.states.keys)
                sec.enterHide(
                    anchor = sideAnchor,
                    stage = HideStage.PEEKING,
                    persist = false,
                    poseOverride = peekPose,
                    animate = true,
                    fromDrag = true,
                )
            } else {
                sec.clearTransientHideStateForStand()
                sec.petView?.visibility = View.GONE
            }
        }

        if (secondary != null) {
            if (initialMode == DualChaseMode.SPECTATOR) {
                setSecondarySpectating(true)
            } else {
                secondary.petView?.visibility = View.GONE
            }
        }

        val rawBounds = computeRawScreenBounds()
        val fullBottom = computeFullScreenBottomPx()
        val topInset = rawBounds.top.coerceAtLeast(0)
        val bottomInset = (fullBottom - rawBounds.bottom).coerceAtLeast(0)

        val primaryOverlayPet = ChaseOverlayPet(
            manifest = primary.manifest,
            scalePercent = primary.instanceConfig.scalePercent,
            initialCatX = if (primaryWasAttached) primary.physics.posX else null,
        )
        val secondaryOverlayPet = secondary?.let { sec ->
            ChaseOverlayPet(
                manifest = sec.manifest,
                scalePercent = sec.instanceConfig.scalePercent,
                initialCatX = sec.physics.posX,
            )
        }

        fun restoreChasingPet(target: PetInstanceController, finalCatX: Float?) {
            if (!target.overlayAttached || !target.instanceConfig.isEffectivelyVisible) return
            target.clearTransientHideStateForStand()
            val bounds = computeScreenBounds()
            val fullW = target.currentFullWidth()
            val fullH = target.currentFullHeight()
            val targetX = (finalCatX ?: target.physics.posX).roundToInt()
            val (cx, cy) = bounds.clampPosition(
                x = targetX,
                y = bounds.groundYFor(fullH),
                petWidthPx = fullW,
                petHeightPx = fullH,
            )
            target.petParams?.let { p ->
                p.width = fullW
                p.height = fullH
            }
            target.applyPosition(cx.toFloat(), cy.toFloat())
            target.petView?.let { v ->
                v.animate().cancel()
                v.alpha = 1f
                v.visibility = if (sceneAutoHidden) View.INVISIBLE else View.VISIBLE
            }
            target.setState("stand")
        }

        val shown = touchChaseOverlay?.show(
            primaryPet = primaryOverlayPet,
            secondaryPet = secondaryOverlayPet,
            initialMode = initialMode,
            topInsetPx = topInset,
            bottomInsetPx = bottomInset,
            onModeChanged = { newMode ->
                currentDualMode = newMode
                appConfig = appConfig.copy(dualChaseMode = newMode.name).clamped()
                repository.saveDualChaseMode(newMode)
                setSecondarySpectating(newMode == DualChaseMode.SPECTATOR)
                publishSnapshot()
            },
            onCatchEvent = { _, _, _ ->
                soundPlayer?.play(PetSoundEvent.BELL_SOFT)
                recordCompanionInteraction(InteractionKind.CATCH)
            },
            onDismiss = { finalPositions ->
                restoreChasingPet(primary, finalPositions[primary.petId])
                if (secondary != null) {
                    if (currentDualMode == DualChaseMode.CO_POUNCE || !secondaryWasHidden) {
                        restoreChasingPet(
                            secondary,
                            if (currentDualMode == DualChaseMode.CO_POUNCE) {
                                finalPositions[secondary.petId]
                            } else {
                                secondaryPrevX
                            },
                        )
                    } else if (secondary.overlayAttached && secondary.instanceConfig.isEffectivelyVisible) {
                        secondary.petView?.visibility = if (sceneAutoHidden) View.INVISIBLE else View.VISIBLE
                        if (secondary.hideStage == HideStage.PEEKING) {
                            secondary.tuckBackToEdge()
                        } else {
                            secondary.scheduleAutoPeekIfEligible()
                        }
                    }
                }
                publishSnapshot()
            },
        ) == true
        if (!shown) {
            restoreChasingPet(primary, primaryPrevX)
            if (secondary != null) {
                if (!secondaryWasHidden) {
                    restoreChasingPet(secondary, secondaryPrevX)
                } else if (secondary.overlayAttached && secondary.instanceConfig.isEffectivelyVisible) {
                    secondary.petView?.visibility = if (sceneAutoHidden) View.INVISIBLE else View.VISIBLE
                }
            }
            publishSnapshot()
        }
    }

    private fun handleReminder(title: String, message: String) {
        val anchorCat = controllers[primaryPetId]?.takeIf { it.overlayAttached }
            ?: controllers.values.firstOrNull { it.overlayAttached }
        anchorCat?.maybeShowBubble(message, force = true, durationMs = 4800L)
        postReminderNotification(title, message)
    }

    private fun persistAppConfig() {
        val updatedPets = LinkedHashMap<String, PetInstanceConfig>()
        for (c in controllers.values) {
            updatedPets[c.petId] = c.instanceConfig.clamped()
        }
        val persistedUpdate = repository.loadAppConfig()
        appConfig = appConfig.copy(
            pets = if (updatedPets.isNotEmpty()) updatedPets else appConfig.pets,
            companionStatsJson = companionStats.toJson(),
            autoCheckUpdates = persistedUpdate.autoCheckUpdates,
            ignoredUpdateVersion = persistedUpdate.ignoredUpdateVersion,
            lastUpdateCheckMs = persistedUpdate.lastUpdateCheckMs,
        ).clamped()
        repository.saveAppConfig(appConfig)
    }

    private fun publishSnapshot() {
        val petSnapshots = LinkedHashMap<String, PetInstanceSnapshot>()
        for (c in controllers.values) {
            petSnapshots[c.petId] = c.toSnapshot()
        }
        val pomoPhase = if (::companionTools.isInitialized) companionTools.pomodoroPhase else PomodoroPhase.IDLE
        val pomoRem = if (::companionTools.isInitialized) companionTools.remainingPomodoroMinutes() else 0
        val water = if (::companionTools.isInitialized) companionTools.waterEnabled else appConfig.waterReminderEnabled
        PetRuntimeBus.publish(
            PetRuntimeSnapshot(
                running = serviceReady,
                allPetsHidden = allPetsHidden,
                primaryPetId = primaryPetId,
                appConfig = appConfig,
                pets = petSnapshots,
                pomodoroPhase = pomoPhase,
                pomodoroRemainingMin = pomoRem,
                waterEnabled = water,
            ),
        )
    }

    // ---- QuickMenuOverlay.Callbacks ----

    override fun onFeed(petId: String, snackType: String) = feedPet(petId, snackType)

    override fun onSelectPose(petId: String, stateKey: String) = triggerPose(petId, stateKey)

    override fun onTogglePomodoro() = companionTools.togglePomodoro()

    override fun onToggleWaterReminder() = setWaterReminder(!companionTools.waterEnabled)

    override fun onSelectScalePercent(petId: String, scalePercent: Int) =
        setPetScalePercent(petId, scalePercent)

    override fun onHideToEdge(petId: String) = hidePetToEdge(petId)

    override fun onHideToTop(petId: String) = hidePetToTop(petId)

    override fun onHideToCorner(petId: String) = hidePetToCorner(petId)

    override fun onRecallPet(petId: String) = recallPet(petId, announce = true)

    override fun onToggleLowDisturbance() =
        applyLowDisturbanceMode(!appConfig.lowDisturbanceMode, persist = true)

    override fun onToggleTouchInteractive() =
        setTouchInteractive(!appConfig.touchInteractive)

    override fun onStartTouchChase(petId: String) = launchTouchChase(petId)

    override fun onTriggerDuoInteraction() = triggerManualDuoInteraction()

    override fun onSetPetVisible(petId: String, visible: Boolean) = setPetVisible(petId, visible)

    override fun onOpenSettings() {
        val intent = Intent(this, MainActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        }
        startActivity(intent)
    }

    override fun onStopService() = setAllPetsHidden(true)

    // ---- Per-Cat Instance Controller ----

    private inner class PetInstanceController(
        val slotIndex: Int,
        val manifest: PetManifest,
        var petState: PetState,
        var instanceConfig: PetInstanceConfig,
    ) : PetOverlayView.GestureListener {

        val petId: String = manifest.petId
        val scheduler = BehaviorScheduler(
            availableStates = manifest.states.keys,
            petName = manifest.petName,
        )
        val physics = PhysicsEngine()
        val bubbleController = BubbleOverlayController(this@PetOverlayService, windowManager)

        var petView: PetOverlayView? = null
        var petParams: WindowManager.LayoutParams? = null
        var overlayAttached: Boolean = false

        var currentStateName: String = "stand"
        var currentSpec: StateSpec = manifest.resolveState("stand")
        var currentMetrics: PetSizeMetrics = computeMetricsFor(currentSpec, instanceConfig.scalePercent)
        var frameIndex: Int = 0
        var repeatRemaining: Int = 1

        var isDragging: Boolean = false
        var dragAnchorX: Int = 0
        var dragAnchorY: Int = 0
        var dragAnchorRatioX: Float = 0.5f
        var dragAnchorRatioY: Float = 0.28f
        var lastDragRawX: Float = 0f
        var lastDragRawY: Float = 0f
        var dragStartedFromHidden: Boolean = false

        var hideAnchor: HideAnchor? = instanceConfig.hideAnchor
        var hideStage: HideStage = HideStage.NONE
        var currentHideLayout: EdgeHideLayout? = null
        var pendingDndSettle: Boolean = false

        var activeHideTransition: HideTransition? = null
        var pendingHideAnchor: HideAnchor? = null
        var pendingHidePersist: Boolean = false
        var pendingHidePoseOverride: String? = null
        var recallWalkActive: Boolean = false
        var recallAnnouncePending: Boolean = false
        var currentClipOffsetX: Float = 0f
        var currentClipOffsetY: Float = 0f
        var currentHideClipProgress: Float = 0f
        var currentBaseRotationDegrees: Float = 0f
        var currentTiltDegrees: Float = 0f
        var keyboardAutoDodged: Boolean = false
        var preKeyboardHideAnchor: HideAnchor? = null
        var preKeyboardPosX: Int? = null

        var walkStartMs: Long? = null
        var walkTargetX: Float? = null
        var socialSpeedFactor: Float = 1.0f
        var flipHorizontal: Boolean = false
        var returnTimerActive: Boolean = false

        private val animRunnable = object : Runnable {
            override fun run() {
                if (!overlayAttached) return
                advanceFrame()
                val intervalMs = (1000.0 / currentSpec.fps.coerceAtLeast(0.5f)).roundToInt().coerceAtLeast(16)
                mainHandler.postDelayed(this, intervalMs.toLong())
            }
        }

        private val autonomousRunnable = Runnable {
            if (!overlayAttached || isDragging || hideStage != HideStage.NONE) return@Runnable
            if (appConfig.lowDisturbanceMode) return@Runnable
            if (socialCoordinator.isControlledFollower(petId)) return@Runnable
            if (currentStateName in NON_AUTONOMOUS_STATES) return@Runnable

            val bounds = computeScreenBounds()
            val walkSpec = manifest.resolveState("walk_right")
            val speedPx = kotlin.math.abs(if (walkSpec.moveVx == 0f) 45f else walkSpec.moveVx) * density
            val decision = scheduler.nextDecision(
                currentState = currentStateName,
                petState = petState,
                currentX = physics.posX,
                petWidthPx = currentWindowWidth().toFloat(),
                minX = bounds.left.toFloat(),
                maxX = bounds.right.toFloat(),
                walkSpeedPxPerSec = speedPx,
                lowBattery = isLowBatteryUnplugged,
            )
            setState(
                stateName = decision.nextState,
                autoReturnSec = if (decision.nextState == "sulk") decision.durationSec else null,
                bubbleText = decision.bubbleText,
                autonomousDurationSec = decision.durationSec,
                walkTargetX = decision.targetX,
                extendCurrent = decision.extendCurrent,
            )
        }

        private val returnToStandRunnable = Runnable {
            returnTimerActive = false
            if (!overlayAttached || isDragging || currentStateName == "fall") return@Runnable
            if (appConfig.lowDisturbanceMode) {
                settleForDndNow()
            } else if (hideStage != HideStage.NONE && hideAnchor != null) {
                enterHide(hideAnchor!!, hideStage, persist = false)
            } else {
                setState("stand")
            }
        }

        private val autoPeekRunnable = Runnable {
            if (!overlayAttached || appConfig.lowDisturbanceMode) return@Runnable
            if (hideAnchor == null) return@Runnable
            if (hideStage == HideStage.HIDDEN) {
                peekFromEdge(AUTO_PEEK_HOLD_MS)
            }
        }

        private val autoTuckRunnable = Runnable {
            if (!overlayAttached) return@Runnable
            if (hideAnchor == null) return@Runnable
            if (hideStage == HideStage.PEEKING) {
                tuckBackToEdge()
            }
        }

        private val dndReturnRunnable = Runnable {
            if (!overlayAttached || isDragging || !appConfig.lowDisturbanceMode) return@Runnable
            settleForDndNow()
        }

        private val keyboardLingerReturnRunnable = Runnable {
            if (!overlayAttached || isDragging || sceneAutoHidden) return@Runnable
            if (activeKeyboardState.visible || !keyboardAutoDodged) return@Runnable
            keyboardAutoDodged = false
            val savedAnchor = preKeyboardHideAnchor
            val savedX = preKeyboardPosX
            preKeyboardHideAnchor = null
            preKeyboardPosX = null
            if (savedAnchor != null) {
                enterHide(
                    anchor = savedAnchor,
                    stage = HideStage.HIDDEN,
                    persist = false,
                    animate = true,
                    fromDrag = true,
                    customDurationMs = EdgeHideController.KEYBOARD_RETURN_SLIDE_MS,
                    customInOutEase = true,
                )
            } else if (appConfig.lowDisturbanceMode) {
                settleForDndNow()
            } else {
                recallToScreen(
                    announce = false,
                    targetXOverride = savedX,
                    smoothSlideDownMs = EdgeHideController.KEYBOARD_RETURN_SLIDE_MS,
                )
            }
            publishSnapshot()
        }

        fun scheduleKeyboardLingerReturn(delayMs: Long) {
            mainHandler.removeCallbacks(keyboardLingerReturnRunnable)
            mainHandler.postDelayed(keyboardLingerReturnRunnable, delayMs.coerceAtLeast(1000L))
        }

        fun cancelKeyboardLingerReturn() {
            mainHandler.removeCallbacks(keyboardLingerReturnRunnable)
        }

        fun setSceneAutoHidden(hidden: Boolean) {
            val view = petView ?: return
            if (!overlayAttached) return
            if (hidden) {
                mainHandler.removeCallbacks(autonomousRunnable)
                mainHandler.removeCallbacks(autoPeekRunnable)
                mainHandler.removeCallbacks(autoTuckRunnable)
                cancelKeyboardLingerReturn()
                bubbleController.hide()
                view.cancelPendingGestures()
                view.animate().cancel()
                view.isEnabled = false
                if (view.visibility == View.VISIBLE) {
                    view.animate()
                        .alpha(0f)
                        .setDuration(150L)
                        .withEndAction {
                            if (sceneAutoHidden) {
                                view.visibility = View.GONE
                            }
                        }
                        .start()
                }
            } else {
                view.animate().cancel()
                view.isEnabled = true
                if (view.visibility != View.VISIBLE) {
                    view.alpha = 0f
                    view.visibility = View.VISIBLE
                }
                view.animate()
                    .alpha(1f)
                    .setDuration(240L)
                    .start()
                if (hideStage != HideStage.NONE) {
                    scheduleAutoPeekIfEligible()
                } else {
                    scheduleAutonomousFromCurrent()
                }
            }
        }

        fun currentFullWidth(): Int = currentMetrics.windowWidthPx.coerceAtLeast(1)
        fun currentFullHeight(): Int = currentMetrics.windowHeightPx.coerceAtLeast(1)
        fun currentWindowWidth(): Int = petParams?.width ?: currentFullWidth()
        fun currentWindowHeight(): Int = petParams?.height ?: currentFullHeight()

        fun computeMetricsFor(spec: StateSpec, scalePercent: Int): PetSizeMetrics =
            EdgeHideController.computePetSizeMetrics(
                canvasWidth = manifest.canvasWidth,
                canvasHeight = manifest.canvasHeight,
                displayScale = spec.displayScale,
                scalePercent = scalePercent,
                density = density,
            )

        fun needsMotion(): Boolean =
            overlayAttached && (
                activeHideTransition != null ||
                    physics.hearts.isNotEmpty() ||
                    (
                        hideStage == HideStage.NONE &&
                            (
                                currentStateName == "walk_left" ||
                                    currentStateName == "walk_right" ||
                                    currentStateName == "fall"
                                )
                        )
                )

        fun attach() {
            if (overlayAttached || !instanceConfig.isEffectivelyVisible) return
            currentSpec = manifest.resolveState(currentStateName)
            currentMetrics = computeMetricsFor(currentSpec, instanceConfig.scalePercent)
            val bounds = computeScreenBounds()
            val petW = currentMetrics.windowWidthPx
            val petH = currentMetrics.windowHeightPx

            val initialPos = if (instanceConfig.lastPosX != null && instanceConfig.lastPosY != null) {
                bounds.clampPosition(instanceConfig.lastPosX!!, instanceConfig.lastPosY!!, petW, petH)
            } else {
                val margin = (18f * density).roundToInt()
                val rawX = bounds.right - petW - margin - slotIndex * (petW + (16f * density).roundToInt())
                val rawY = bounds.groundYFor(petH)
                bounds.clampPosition(rawX, rawY, petW, petH)
            }

            val view = PetOverlayView(this@PetOverlayService, this).apply {
                setAccessory(instanceConfig.accessoryId)
            }
            val params = WindowManager.LayoutParams(
                petW,
                petH,
                WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                resolveOverlayTouchFlags(appConfig.touchInteractive),
                PixelFormat.TRANSLUCENT,
            ).apply {
                gravity = Gravity.TOP or Gravity.START
                x = initialPos.first
                y = initialPos.second
                alpha = resolveOverlayAlpha(appConfig.touchInteractive, multiWindowOverlapSafe = false)
            }

            try {
                windowManager.addView(view, params)
                petView = view
                petParams = params
                overlayAttached = true
                topZPetId = petId
                physics.setPosition(initialPos.first.toFloat(), initialPos.second.toFloat())
                if (!appConfig.touchInteractive) {
                    syncPassThroughOverlayAlphas()
                }
            } catch (_: Exception) {
                petView = null
                petParams = null
                overlayAttached = false
            }
        }

        fun detach() {
            cancelAllTimers()
            isDragging = false
            pendingDndSettle = false
            activeHideTransition = null
            pendingHideAnchor = null
            pendingHidePersist = false
            pendingHidePoseOverride = null
            recallWalkActive = false
            recallAnnouncePending = false
            currentClipOffsetX = 0f
            currentClipOffsetY = 0f
            currentHideClipProgress = 0f
            currentBaseRotationDegrees = 0f
            currentTiltDegrees = 0f
            keyboardAutoDodged = false
            preKeyboardHideAnchor = null
            preKeyboardPosX = null
            hideStage = HideStage.NONE
            currentHideLayout = null
            walkStartMs = null
            walkTargetX = null
            flipHorizontal = false
            bubbleController.hide()
            petView?.let { v ->
                v.cancelPendingGestures()
                if (overlayAttached) {
                    try {
                        windowManager.removeView(v)
                    } catch (_: Exception) {
                    }
                }
            }
            petView = null
            petParams = null
            overlayAttached = false
            syncMotionLoop()
        }

        fun destroy() {
            detach()
            bubbleController.destroy()
        }

        fun cancelDndTimers() {
            mainHandler.removeCallbacks(dndReturnRunnable)
            mainHandler.removeCallbacks(autoPeekRunnable)
            mainHandler.removeCallbacks(autoTuckRunnable)
        }

        private fun cancelAllTimers() {
            mainHandler.removeCallbacks(animRunnable)
            mainHandler.removeCallbacks(autonomousRunnable)
            mainHandler.removeCallbacks(returnToStandRunnable)
            mainHandler.removeCallbacks(keyboardLingerReturnRunnable)
            cancelDndTimers()
            returnTimerActive = false
        }

        fun setState(
            stateName: String,
            autoReturnSec: Float? = null,
            bubbleText: String? = null,
            autonomousDurationSec: Float? = null,
            walkTargetX: Float? = null,
            extendCurrent: Boolean = false,
            isSocialDriven: Boolean = false,
            manualInteractionInDnd: Boolean = false,
        ) {
            if (!overlayAttached) return

            // Block 00: extending current state only reschedules timer without restarting animation frame!
            if (extendCurrent && stateName == currentStateName && currentSpec.frames.isNotEmpty()) {
                mainHandler.removeCallbacks(autonomousRunnable)
                if (!appConfig.lowDisturbanceMode && hideStage == HideStage.NONE && stateName !in NON_AUTONOMOUS_STATES) {
                    val delaySec = autonomousDurationSec ?: scheduler.durationForState(stateName)
                    val delayMs = (delaySec * 1000f).roundToInt().coerceAtLeast(1000).toLong()
                    mainHandler.postDelayed(autonomousRunnable, delayMs)
                }
                if (!bubbleText.isNullOrBlank()) {
                    maybeShowBubble(bubbleText)
                }
                return
            }

            mainHandler.removeCallbacks(returnToStandRunnable)
            mainHandler.removeCallbacks(animRunnable)
            mainHandler.removeCallbacks(autonomousRunnable)
            mainHandler.removeCallbacks(dndReturnRunnable)
            returnTimerActive = false

            val prevSpec = currentSpec
            val nextSpec = manifest.resolveState(stateName)
            currentStateName = stateName
            currentSpec = nextSpec
            frameIndex = 0
            repeatRemaining = nextSpec.repeat.coerceAtLeast(1)
            this.walkTargetX = walkTargetX
            if (!isSocialDriven) {
                socialSpeedFactor = 1.0f
                flipHorizontal = false
            }

            walkStartMs = if (stateName == "walk_left" || stateName == "walk_right") {
                walkStartMs ?: SystemClock.elapsedRealtime()
            } else {
                null
            }

            if (prevSpec.displayScale != nextSpec.displayScale) {
                resizeForCurrentSpec()
            }

            renderCurrentFrame()
            val intervalMs = (1000.0 / nextSpec.fps.coerceAtLeast(0.5f)).roundToInt().coerceAtLeast(16)
            mainHandler.postDelayed(animRunnable, intervalMs.toLong())

            if (
                !appConfig.lowDisturbanceMode &&
                hideStage == HideStage.NONE &&
                !isSocialDriven &&
                stateName !in NON_AUTONOMOUS_STATES
            ) {
                val delaySec = autonomousDurationSec ?: scheduler.durationForState(stateName)
                val delayMs = (delaySec * 1000f).roundToInt().coerceAtLeast(1000).toLong()
                mainHandler.postDelayed(autonomousRunnable, delayMs)
            }

            if (autoReturnSec != null && autoReturnSec > 0f) {
                returnTimerActive = true
                mainHandler.postDelayed(
                    returnToStandRunnable,
                    (autoReturnSec * 1000f).roundToInt().coerceAtLeast(100).toLong(),
                )
            } else if (manualInteractionInDnd && appConfig.lowDisturbanceMode) {
                mainHandler.postDelayed(dndReturnRunnable, DND_FEEDBACK_RETURN_MS)
            }

            syncMotionLoop()
            if (stateName == "beg") {
                soundPlayer?.play(PetSoundEvent.MEOW_SOFT)
            }
            if (!bubbleText.isNullOrBlank()) {
                maybeShowBubble(bubbleText)
            }
            if (
                serviceReady &&
                !isSocialDriven &&
                !appConfig.lowDisturbanceMode &&
                hideStage == HideStage.NONE &&
                stateName in SocialCoordinator.NAP_TRIGGER_STATES
            ) {
                val napCmds = socialCoordinator.onPetEnteredSleep(
                    sleeperId = petId,
                    sleepState = stateName,
                    cats = buildSocialSnapshots(computeScreenBounds()),
                    lowDisturbanceMode = appConfig.lowDisturbanceMode,
                )
                applySocialCommands(napCmds)
            }
            publishSnapshot()
        }

        fun scheduleAutonomousFromCurrent() {
            if (!overlayAttached || appConfig.lowDisturbanceMode || hideStage != HideStage.NONE) return
            if (currentStateName in NON_AUTONOMOUS_STATES) return
            mainHandler.removeCallbacks(autonomousRunnable)
            val delaySec = scheduler.durationForState(currentStateName)
            val delayMs = (delaySec * 1000f).roundToInt().coerceAtLeast(1000).toLong()
            mainHandler.postDelayed(autonomousRunnable, delayMs)
        }

        private fun resizeForCurrentSpec() {
            val view = petView ?: return
            val params = petParams ?: return
            val bounds = computeScreenBounds()
            val nextMetrics = computeMetricsFor(currentSpec, instanceConfig.scalePercent)
            currentMetrics = nextMetrics

            if (hideStage != HideStage.NONE && hideAnchor != null) {
                val hideBounds = computeHideBoundsFor(hideAnchor!!, bounds)
                val layout = EdgeHideController.computeLayout(
                    anchor = hideAnchor!!,
                    stage = hideStage,
                    fullWidth = nextMetrics.windowWidthPx,
                    fullHeight = nextMetrics.windowHeightPx,
                    currentY = params.y,
                    safeBounds = hideBounds,
                    minExposedPx = minExposedWidthPx(),
                    availableStates = manifest.states.keys,
                    currentX = params.x,
                )
                currentHideLayout = layout
                currentClipOffsetX = layout.clipOffsetX
                currentClipOffsetY = layout.clipOffsetY
                currentHideClipProgress = 1f
                currentBaseRotationDegrees = layout.baseRotationDegrees
                currentTiltDegrees = if (layout.stage == HideStage.PEEKING) {
                    EdgeHideController.peekTiltDegrees(hideAnchor!!, 1f)
                } else {
                    0f
                }
                params.width = layout.windowWidth
                params.height = layout.windowHeight
                params.x = layout.windowX
                params.y = layout.windowY
                physics.setPosition(layout.windowX.toFloat(), layout.windowY.toFloat())
            } else if (isDragging) {
                val (nx, ny) = EdgeHideController.preserveDragAnchorPosition(
                    pointerRawX = lastDragRawX,
                    pointerRawY = lastDragRawY,
                    anchorRatioX = dragAnchorRatioX,
                    anchorRatioY = dragAnchorRatioY,
                    newWidth = nextMetrics.windowWidthPx,
                    newHeight = nextMetrics.windowHeightPx,
                )
                dragAnchorX = (nextMetrics.windowWidthPx * dragAnchorRatioX).roundToInt()
                dragAnchorY = (nextMetrics.windowHeightPx * dragAnchorRatioY).roundToInt()
                params.width = nextMetrics.windowWidthPx
                params.height = nextMetrics.windowHeightPx
                params.x = nx.roundToInt()
                params.y = ny.roundToInt()
                physics.setPosition(nx, ny)
            } else {
                val (cx, cy) = EdgeHideController.preserveBottomCenterPosition(
                    oldX = params.x,
                    oldY = params.y,
                    oldWidth = params.width,
                    oldHeight = params.height,
                    newWidth = nextMetrics.windowWidthPx,
                    newHeight = nextMetrics.windowHeightPx,
                    bounds = bounds,
                )
                params.width = nextMetrics.windowWidthPx
                params.height = nextMetrics.windowHeightPx
                params.x = cx
                params.y = cy
                physics.setPosition(cx.toFloat(), cy.toFloat())
            }

            if (overlayAttached) {
                try {
                    windowManager.updateViewLayout(view, params)
                } catch (_: Exception) {
                }
            }
        }

        fun renderCurrentFrame() {
            val view = petView ?: return
            if (currentSpec.frames.isEmpty()) return
            val idx = frameIndex % currentSpec.frames.size
            val assetPath = manifest.resolveAssetPath(currentSpec.frames[idx])
            val bmp = spriteCache.loadFrame(assetPath)
            val ratioX = currentMetrics.drawWidthPx.toFloat() / manifest.canvasWidth.toFloat().coerceAtLeast(1f)
            val ratioY = currentMetrics.drawHeightPx.toFloat() / manifest.canvasHeight.toFloat().coerceAtLeast(1f)
            val clipped = hideStage != HideStage.NONE || currentHideClipProgress > 0.001f
            view.updateFrame(
                bitmap = bmp,
                anchorOffsetXPx = currentSpec.anchorOffsetX * ratioX,
                anchorOffsetYPx = currentSpec.anchorOffsetY * ratioY,
                heartParticles = if (appConfig.lowDisturbanceMode) emptyList() else physics.hearts,
                targetDrawWidthPx = currentMetrics.drawWidthPx,
                targetDrawHeightPx = currentMetrics.drawHeightPx,
                edgeClipOffsetX = currentClipOffsetX,
                edgeClipOffsetY = currentClipOffsetY,
                edgeClipped = clipped,
                baseRotationDegrees = currentBaseRotationDegrees,
                tiltDegrees = currentTiltDegrees,
                pivotFractionX = currentHideLayout?.pivotFractionX ?: 0.5f,
                pivotFractionY = currentHideLayout?.pivotFractionY ?: 0.5f,
                hideClipProgress = currentHideClipProgress,
                flipHorizontal = flipHorizontal,
                poseName = currentStateName,
                facingRight = currentStateName != "walk_left",
            )
        }

        private fun advanceFrame() {
            val count = currentSpec.frames.size
            if (count <= 0) return
            val next = frameIndex + 1
            if (next >= count) {
                if (currentSpec.loop) {
                    frameIndex = 0
                } else if (socialCoordinator.isControlledFollower(petId)) {
                    frameIndex = 0
                } else {
                    repeatRemaining -= 1
                    if (repeatRemaining <= 0) {
                        if (!returnTimerActive) {
                            if (appConfig.lowDisturbanceMode) {
                                settleForDndNow()
                            } else if (hideStage != HideStage.NONE && hideAnchor != null) {
                                enterHide(hideAnchor!!, hideStage, persist = false)
                            } else {
                                setState("stand")
                            }
                            return
                        }
                        frameIndex = count - 1
                    } else {
                        frameIndex = 0
                    }
                }
            } else {
                frameIndex = next
            }
            renderCurrentFrame()
        }

        fun applyPosition(x: Float, y: Float) {
            physics.setPosition(x, y)
            val view = petView ?: return
            val params = petParams ?: return
            val targetX = x.roundToInt()
            val targetY = y.roundToInt()
            if (params.x != targetX || params.y != targetY) {
                params.x = targetX
                params.y = targetY
                if (overlayAttached) {
                    try {
                        windowManager.updateViewLayout(view, params)
                    } catch (_: Exception) {
                    }
                }
            }
            bubbleController.reposition(targetX, targetY, params.width, computeScreenBounds())
        }

        private fun stepHideTransition(): Boolean {
            val tr = activeHideTransition ?: return false
            val view = petView
            val params = petParams
            if (view == null || params == null || !overlayAttached) {
                activeHideTransition = null
                return false
            }
            val now = SystemClock.elapsedRealtime()
            val rawT = if (tr.durationMs <= 0L) {
                1f
            } else {
                ((now - tr.startTimeMs) / tr.durationMs.toFloat()).coerceIn(0f, 1f)
            }
            val eased = if (tr.useInOutEase) {
                EdgeHideController.easeInOutCubic(rawT)
            } else {
                EdgeHideController.easeOutCubic(rawT)
            }

            val curX = tr.fromX + (tr.toX - tr.fromX) * eased
            val curY = tr.fromY + (tr.toY - tr.fromY) * eased
            val curW = (tr.fromWidth + (tr.toWidth - tr.fromWidth) * eased).roundToInt().coerceAtLeast(1)
            val curH = (tr.fromHeight + (tr.toHeight - tr.fromHeight) * eased).roundToInt().coerceAtLeast(1)
            currentClipOffsetX = tr.fromClipOffsetX + (tr.toClipOffsetX - tr.fromClipOffsetX) * eased
            currentClipOffsetY = tr.fromClipOffsetY + (tr.toClipOffsetY - tr.fromClipOffsetY) * eased
            currentHideClipProgress = (tr.fromClipProgress + (tr.toClipProgress - tr.fromClipProgress) * eased)
                .coerceIn(0f, 1f)
            currentBaseRotationDegrees =
                tr.fromBaseRotationDegrees + (tr.toBaseRotationDegrees - tr.fromBaseRotationDegrees) * eased
            currentTiltDegrees = tr.fromTiltDegrees + (tr.toTiltDegrees - tr.fromTiltDegrees) * eased

            params.width = curW
            params.height = curH
            params.x = curX.roundToInt()
            params.y = curY.roundToInt()
            physics.setPosition(curX, curY)
            try {
                windowManager.updateViewLayout(view, params)
            } catch (_: Exception) {
            }
            renderCurrentFrame()

            if (rawT >= 1f) {
                activeHideTransition = null
                tr.onComplete()
            }
            return true
        }

        fun stepMotion(bounds: ScreenBounds) {
            val params = petParams ?: return
            val hadHearts = physics.hearts.isNotEmpty()

            if (stepHideTransition()) {
                if (hadHearts || physics.hearts.isNotEmpty()) {
                    physics.step(
                        dtSec = MOTION_INTERVAL_MS / 1000f,
                        currentState = "stand",
                        moveVxDpPerSec = 0f,
                        petWidthPx = params.width,
                        petHeightPx = params.height,
                        bounds = bounds,
                        density = density,
                    )
                    petView?.updateHearts(if (appConfig.lowDisturbanceMode) emptyList() else physics.hearts)
                }
                return
            }

            val events = physics.step(
                dtSec = MOTION_INTERVAL_MS / 1000f,
                currentState = currentStateName,
                moveVxDpPerSec = currentSpec.moveVx,
                petWidthPx = params.width,
                petHeightPx = params.height,
                bounds = bounds,
                density = density,
                walkTargetX = walkTargetX,
                speedMultiplier = socialSpeedFactor,
                stopAtBoundary = true,
            )

            applyPosition(physics.posX, physics.posY)
            if (hadHearts || physics.hearts.isNotEmpty()) {
                petView?.updateHearts(if (appConfig.lowDisturbanceMode) emptyList() else physics.hearts)
            }

            for (event in events) {
                when (event) {
                    is PhysicsEvent.ReachedTarget -> {
                        walkTargetX = null
                        val pendingAnchor = pendingHideAnchor
                        if (pendingAnchor != null) {
                            val persistHide = pendingHidePersist
                            val poseOverride = pendingHidePoseOverride
                            pendingHideAnchor = null
                            pendingHidePersist = false
                            pendingHidePoseOverride = null
                            startSmoothTuckIntoHide(pendingAnchor, persistHide, poseOverride)
                            return
                        }
                        if (recallWalkActive) {
                            recallWalkActive = false
                            val announce = recallAnnouncePending
                            recallAnnouncePending = false
                            updatePersistedPosition()
                            setState(
                                stateName = "stand",
                                bubbleText = if (announce) scheduler.pickLine("recall") else null,
                                manualInteractionInDnd = appConfig.lowDisturbanceMode,
                            )
                            return
                        }
                        if (!socialCoordinator.isControlledFollower(petId)) {
                            val decision = scheduler.nextDecision(
                                currentState = currentStateName,
                                petState = petState,
                                lowBattery = isLowBatteryUnplugged,
                            )
                            setState(
                                stateName = decision.nextState,
                                autoReturnSec = if (decision.nextState == "sulk") decision.durationSec else null,
                                bubbleText = decision.bubbleText,
                                autonomousDurationSec = decision.durationSec,
                            )
                        }
                    }

                    is PhysicsEvent.HitBoundary -> {
                        walkTargetX = null
                        val pendingAnchor = pendingHideAnchor
                        if (pendingAnchor != null) {
                            val persistHide = pendingHidePersist
                            val poseOverride = pendingHidePoseOverride
                            pendingHideAnchor = null
                            pendingHidePersist = false
                            pendingHidePoseOverride = null
                            startSmoothTuckIntoHide(pendingAnchor, persistHide, poseOverride)
                            return
                        }
                        if (recallWalkActive) {
                            recallWalkActive = false
                            val announce = recallAnnouncePending
                            recallAnnouncePending = false
                            updatePersistedPosition()
                            setState(
                                stateName = "stand",
                                bubbleText = if (announce) scheduler.pickLine("recall") else null,
                                manualInteractionInDnd = appConfig.lowDisturbanceMode,
                            )
                            return
                        }
                        if (socialCoordinator.isParticipant(petId)) {
                            // Let SocialCoordinator handle leader/follower boundary scatter cleanly.
                            setState("stand")
                        } else if (!appConfig.lowDisturbanceMode && Random.nextFloat() < EDGE_AUTO_HIDE_CHANCE) {
                            val edgeAnchor = if (event.isLeftEdge) HideAnchor.LEFT_EDGE else HideAnchor.RIGHT_EDGE
                            enterHide(edgeAnchor, HideStage.HIDDEN, persist = true, animate = true)
                        } else {
                            // Block 00: stop & rest at edge instead of bouncing right back.
                            val decision = scheduler.nextDecision(
                                currentState = currentStateName,
                                petState = petState,
                                lowBattery = isLowBatteryUnplugged,
                            )
                            setState(
                                stateName = decision.nextState,
                                autoReturnSec = if (decision.nextState == "sulk") decision.durationSec else null,
                                bubbleText = decision.bubbleText,
                                autonomousDurationSec = decision.durationSec,
                            )
                        }
                    }

                    is PhysicsEvent.ReverseWalk -> {
                        setState("stand")
                    }

                    is PhysicsEvent.Landed -> {
                        updatePersistedPosition()
                        if (pendingDndSettle || appConfig.lowDisturbanceMode) {
                            pendingDndSettle = false
                            settleForDndNow()
                        } else if (scheduler.shouldSulkAfterFall(event.dropDistanceDp)) {
                            setState(
                                stateName = "sulk",
                                autoReturnSec = 2.0f,
                                bubbleText = scheduler.pickLine("sulk"),
                            )
                        } else {
                            val bubble = if (event.dropDistanceDp > 80f) scheduler.pickLine("fall") else null
                            setState("stand", bubbleText = bubble)
                        }
                    }
                }
            }
        }

        // ---- Edge & Corner Hide (Block 06) ----

        private fun minExposedWidthPx(): Int =
            minOf(currentMetrics.windowWidthPx, (28f * density).roundToInt()).coerceAtLeast(16)

        fun enterHide(
            anchor: HideAnchor,
            stage: HideStage,
            persist: Boolean,
            poseOverride: String? = null,
            animate: Boolean = false,
            fromDrag: Boolean = false,
            overrideX: Int? = null,
            overrideY: Int? = null,
            customDurationMs: Long? = null,
            customInOutEase: Boolean = false,
            verticalBoundsOverride: ScreenBounds? = null,
        ) {
            if (!overlayAttached) return
            val view = petView ?: return
            val params = petParams ?: return
            val bounds = computeScreenBounds()
            val hideBounds = computeHideBoundsFor(anchor, bounds)

            mainHandler.removeCallbacks(autonomousRunnable)
            mainHandler.removeCallbacks(autoPeekRunnable)
            mainHandler.removeCallbacks(autoTuckRunnable)
            activeHideTransition = null
            pendingHideAnchor = null
            pendingHidePersist = false
            pendingHidePoseOverride = null
            recallWalkActive = false
            recallAnnouncePending = false

            if (animate && (stage == HideStage.HIDDEN || stage == HideStage.PEEKING) && (hideStage == HideStage.NONE || fromDrag) && !appConfig.lowDisturbanceMode) {
                if (anchor.isTopEdge || fromDrag) {
                    startSmoothTuckIntoHide(
                        anchor = anchor,
                        targetStage = stage,
                        persist = persist,
                        poseOverride = poseOverride,
                        overrideX = overrideX,
                        overrideY = overrideY,
                        customDurationMs = customDurationMs,
                        customInOutEase = customInOutEase,
                        verticalBoundsOverride = verticalBoundsOverride,
                    )
                    return
                }
                val edgeStartX = if (anchor.isLeftSide) {
                    hideBounds.left.toFloat()
                } else {
                    (hideBounds.right - currentFullWidth()).coerceAtLeast(hideBounds.left).toFloat()
                }
                val walkThresholdPx = maxOf(currentFullWidth() * 0.35f, 48f * density)
                if (!isDragging && abs(physics.posX - edgeStartX) > walkThresholdPx) {
                    pendingHideAnchor = anchor
                    pendingHidePersist = persist
                    pendingHidePoseOverride = poseOverride
                    val walkState = if (edgeStartX < physics.posX) "walk_left" else "walk_right"
                    setState(stateName = walkState, walkTargetX = edgeStartX)
                    return
                }
                startSmoothTuckIntoHide(
                    anchor = anchor,
                    targetStage = stage,
                    persist = persist,
                    poseOverride = poseOverride,
                    overrideX = overrideX,
                    overrideY = overrideY,
                    customDurationMs = customDurationMs,
                    customInOutEase = customInOutEase,
                    verticalBoundsOverride = verticalBoundsOverride,
                )
                return
            }

            walkTargetX = null
            walkStartMs = null
            flipHorizontal = false

            val targetPose = poseOverride ?: EdgeHideController.recommendedPoseState(anchor, manifest.states.keys)
            val targetSpec = manifest.resolveState(targetPose)
            currentSpec = targetSpec
            currentStateName = targetPose
            currentMetrics = computeMetricsFor(targetSpec, instanceConfig.scalePercent)

            val rawDesiredY = overrideY ?: params.y
            val resolvedY = if (anchor == HideAnchor.LEFT_EDGE || anchor == HideAnchor.RIGHT_EDGE) {
                val occupiedRanges = occupiedSideVerticalRanges(anchor, excludePetId = petId)
                val vBounds = verticalBoundsOverride ?: hideBounds
                EdgeHideController.resolveNonOverlappingSideY(
                    desiredY = rawDesiredY,
                    fullHeight = currentMetrics.windowHeightPx,
                    safeBounds = vBounds,
                    occupiedVerticalRanges = occupiedRanges,
                    gapPx = (10f * density).roundToInt(),
                )
            } else {
                rawDesiredY
            }

            val layout = EdgeHideController.computeLayout(
                anchor = anchor,
                stage = stage,
                fullWidth = currentMetrics.windowWidthPx,
                fullHeight = currentMetrics.windowHeightPx,
                currentY = resolvedY,
                safeBounds = hideBounds,
                minExposedPx = minExposedWidthPx(),
                availableStates = manifest.states.keys,
                currentX = overrideX ?: params.x,
            )

            hideAnchor = anchor
            hideStage = layout.stage
            currentHideLayout = layout
            currentClipOffsetX = layout.clipOffsetX
            currentClipOffsetY = layout.clipOffsetY
            currentHideClipProgress = 1f
            currentBaseRotationDegrees = layout.baseRotationDegrees
            currentTiltDegrees = if (layout.stage == HideStage.PEEKING) {
                EdgeHideController.peekTiltDegrees(anchor, 1f)
            } else {
                0f
            }

            params.width = layout.windowWidth
            params.height = layout.windowHeight
            params.x = layout.windowX
            params.y = layout.windowY
            physics.setPosition(layout.windowX.toFloat(), layout.windowY.toFloat())
            try {
                windowManager.updateViewLayout(view, params)
            } catch (_: Exception) {
            }

            frameIndex = 0
            repeatRemaining = targetSpec.repeat.coerceAtLeast(1)
            mainHandler.removeCallbacks(animRunnable)
            renderCurrentFrame()
            val intervalMs = (1000.0 / targetSpec.fps.coerceAtLeast(0.5f)).roundToInt().coerceAtLeast(16)
            mainHandler.postDelayed(animRunnable, intervalMs.toLong())

            if (persist) {
                instanceConfig = instanceConfig.copy(
                    lastPosX = layout.windowX,
                    lastPosY = layout.windowY,
                    hideAnchor = anchor,
                )
                persistAppConfig()
            }
            scheduleAutoPeekIfEligible()
            syncMotionLoop()
        }

        private fun startSmoothTuckIntoHide(
            anchor: HideAnchor,
            persist: Boolean,
            poseOverride: String? = null,
            overrideX: Int? = null,
            overrideY: Int? = null,
            customDurationMs: Long? = null,
            customInOutEase: Boolean = false,
            verticalBoundsOverride: ScreenBounds? = null,
            targetStage: HideStage = HideStage.HIDDEN,
        ) {
            if (!overlayAttached) return
            val params = petParams ?: return
            val hideBounds = computeHideBoundsFor(anchor, computeScreenBounds())

            mainHandler.removeCallbacks(autonomousRunnable)
            mainHandler.removeCallbacks(autoPeekRunnable)
            mainHandler.removeCallbacks(autoTuckRunnable)
            walkTargetX = null
            walkStartMs = null
            flipHorizontal = false

            val fromX = params.x.toFloat()
            val fromY = params.y.toFloat()
            val fromW = params.width
            val fromH = params.height
            val fromClipX = currentClipOffsetX
            val fromClipY = currentClipOffsetY
            val fromProgress = currentHideClipProgress
            val fromBaseRot = currentBaseRotationDegrees
            val fromTilt = currentTiltDegrees

            val targetPose = poseOverride ?: EdgeHideController.recommendedPoseState(anchor, manifest.states.keys)
            val targetSpec = manifest.resolveState(targetPose)
            currentSpec = targetSpec
            currentStateName = targetPose
            currentMetrics = computeMetricsFor(targetSpec, instanceConfig.scalePercent)

            val rawDesiredY = overrideY ?: params.y
            val resolvedY = if (anchor == HideAnchor.LEFT_EDGE || anchor == HideAnchor.RIGHT_EDGE) {
                val occupiedRanges = occupiedSideVerticalRanges(anchor, excludePetId = petId)
                val vBounds = verticalBoundsOverride ?: hideBounds
                EdgeHideController.resolveNonOverlappingSideY(
                    desiredY = rawDesiredY,
                    fullHeight = currentMetrics.windowHeightPx,
                    safeBounds = vBounds,
                    occupiedVerticalRanges = occupiedRanges,
                    gapPx = (10f * density).roundToInt(),
                )
            } else {
                rawDesiredY
            }

            val resolvedStage = if (targetStage == HideStage.PEEKING) HideStage.PEEKING else HideStage.HIDDEN
            val layout = EdgeHideController.computeLayout(
                anchor = anchor,
                stage = resolvedStage,
                fullWidth = currentMetrics.windowWidthPx,
                fullHeight = currentMetrics.windowHeightPx,
                currentY = resolvedY,
                safeBounds = hideBounds,
                minExposedPx = minExposedWidthPx(),
                availableStates = manifest.states.keys,
                currentX = overrideX ?: params.x,
            )

            hideAnchor = anchor
            hideStage = resolvedStage
            currentHideLayout = layout

            frameIndex = 0
            repeatRemaining = targetSpec.repeat.coerceAtLeast(1)
            mainHandler.removeCallbacks(animRunnable)
            val intervalMs = (1000.0 / targetSpec.fps.coerceAtLeast(0.5f)).roundToInt().coerceAtLeast(16)
            mainHandler.postDelayed(animRunnable, intervalMs.toLong())

            activeHideTransition = HideTransition(
                startTimeMs = SystemClock.elapsedRealtime(),
                durationMs = customDurationMs ?: EdgeHideController.HIDE_TUCK_ANIM_MS,
                fromX = fromX,
                fromY = fromY,
                fromWidth = fromW,
                fromHeight = fromH,
                fromClipOffsetX = fromClipX,
                fromClipOffsetY = fromClipY,
                fromClipProgress = fromProgress,
                fromBaseRotationDegrees = fromBaseRot,
                fromTiltDegrees = fromTilt,
                toX = layout.windowX.toFloat(),
                toY = layout.windowY.toFloat(),
                toWidth = layout.windowWidth,
                toHeight = layout.windowHeight,
                toClipOffsetX = layout.clipOffsetX,
                toClipOffsetY = layout.clipOffsetY,
                toClipProgress = 1f,
                toBaseRotationDegrees = layout.baseRotationDegrees,
                toTiltDegrees = if (resolvedStage == HideStage.PEEKING) {
                    EdgeHideController.peekTiltDegrees(anchor, 1f)
                } else {
                    0f
                },
                useInOutEase = customInOutEase,
                onComplete = {
                    if (resolvedStage == HideStage.HIDDEN) {
                        scheduleAutoPeekIfEligible()
                    }
                    publishSnapshot()
                },
            )

            if (persist) {
                instanceConfig = instanceConfig.copy(
                    lastPosX = layout.windowX,
                    lastPosY = layout.windowY,
                    hideAnchor = anchor,
                )
                persistAppConfig()
            }
            renderCurrentFrame()
            syncMotionLoop()
        }

        fun peekFromEdge(autoTuckDelayMs: Long? = AUTO_PEEK_HOLD_MS) {
            if (!overlayAttached) return
            val anchor = hideAnchor ?: return
            if (hideStage == HideStage.NONE) return
            val params = petParams ?: return
            val bounds = computeScreenBounds()

            mainHandler.removeCallbacks(autoPeekRunnable)
            mainHandler.removeCallbacks(autoTuckRunnable)

            val fromX = params.x.toFloat()
            val fromY = params.y.toFloat()
            val fromW = params.width
            val fromH = params.height
            val fromClipX = currentClipOffsetX
            val fromClipY = currentClipOffsetY
            val fromProgress = currentHideClipProgress
            val fromBaseRot = currentBaseRotationDegrees
            val fromTilt = currentTiltDegrees

            val targetPose = EdgeHideController.recommendedPoseState(anchor, manifest.states.keys)
            val targetSpec = manifest.resolveState(targetPose)
            currentSpec = targetSpec
            currentStateName = targetPose
            currentMetrics = computeMetricsFor(targetSpec, instanceConfig.scalePercent)

            val layout = EdgeHideController.computeLayout(
                anchor = anchor,
                stage = HideStage.PEEKING,
                fullWidth = currentMetrics.windowWidthPx,
                fullHeight = currentMetrics.windowHeightPx,
                currentY = params.y,
                safeBounds = computeHideBoundsFor(anchor, bounds),
                minExposedPx = minExposedWidthPx(),
                availableStates = manifest.states.keys,
                currentX = params.x,
            )

            hideStage = HideStage.PEEKING
            currentHideLayout = layout

            frameIndex = 0
            repeatRemaining = targetSpec.repeat.coerceAtLeast(1)
            mainHandler.removeCallbacks(animRunnable)
            val intervalMs = (1000.0 / targetSpec.fps.coerceAtLeast(0.5f)).roundToInt().coerceAtLeast(16)
            mainHandler.postDelayed(animRunnable, intervalMs.toLong())

            activeHideTransition = HideTransition(
                startTimeMs = SystemClock.elapsedRealtime(),
                durationMs = EdgeHideController.HIDE_PEEK_ANIM_MS,
                fromX = fromX,
                fromY = fromY,
                fromWidth = fromW,
                fromHeight = fromH,
                fromClipOffsetX = fromClipX,
                fromClipOffsetY = fromClipY,
                fromClipProgress = fromProgress,
                fromBaseRotationDegrees = fromBaseRot,
                fromTiltDegrees = fromTilt,
                toX = layout.windowX.toFloat(),
                toY = layout.windowY.toFloat(),
                toWidth = layout.windowWidth,
                toHeight = layout.windowHeight,
                toClipOffsetX = layout.clipOffsetX,
                toClipOffsetY = layout.clipOffsetY,
                toClipProgress = 1f,
                toBaseRotationDegrees = layout.baseRotationDegrees,
                toTiltDegrees = EdgeHideController.peekTiltDegrees(anchor, 1f),
                useInOutEase = true,
            )

            if (autoTuckDelayMs != null && autoTuckDelayMs > 0L) {
                mainHandler.postDelayed(autoTuckRunnable, autoTuckDelayMs)
            }
            renderCurrentFrame()
            syncMotionLoop()
            publishSnapshot()
        }

        fun tuckBackToEdge() {
            if (!overlayAttached) return
            val anchor = hideAnchor ?: return
            if (hideStage != HideStage.PEEKING) return
            val params = petParams ?: return
            val bounds = computeScreenBounds()

            mainHandler.removeCallbacks(autoTuckRunnable)

            val fromX = params.x.toFloat()
            val fromY = params.y.toFloat()
            val fromW = params.width
            val fromH = params.height
            val fromClipX = currentClipOffsetX
            val fromClipY = currentClipOffsetY
            val fromProgress = currentHideClipProgress
            val fromBaseRot = currentBaseRotationDegrees
            val fromTilt = currentTiltDegrees

            val layout = EdgeHideController.computeLayout(
                anchor = anchor,
                stage = HideStage.HIDDEN,
                fullWidth = currentMetrics.windowWidthPx,
                fullHeight = currentMetrics.windowHeightPx,
                currentY = params.y,
                safeBounds = computeHideBoundsFor(anchor, bounds),
                minExposedPx = minExposedWidthPx(),
                availableStates = manifest.states.keys,
                currentX = params.x,
            )

            hideStage = HideStage.HIDDEN
            currentHideLayout = layout

            activeHideTransition = HideTransition(
                startTimeMs = SystemClock.elapsedRealtime(),
                durationMs = EdgeHideController.HIDE_PEEK_ANIM_MS,
                fromX = fromX,
                fromY = fromY,
                fromWidth = fromW,
                fromHeight = fromH,
                fromClipOffsetX = fromClipX,
                fromClipOffsetY = fromClipY,
                fromClipProgress = fromProgress,
                fromBaseRotationDegrees = fromBaseRot,
                fromTiltDegrees = fromTilt,
                toX = layout.windowX.toFloat(),
                toY = layout.windowY.toFloat(),
                toWidth = layout.windowWidth,
                toHeight = layout.windowHeight,
                toClipOffsetX = layout.clipOffsetX,
                toClipOffsetY = layout.clipOffsetY,
                toClipProgress = 1f,
                toBaseRotationDegrees = layout.baseRotationDegrees,
                toTiltDegrees = 0f,
                useInOutEase = true,
                onComplete = {
                    scheduleAutoPeekIfEligible()
                    publishSnapshot()
                },
            )

            renderCurrentFrame()
            syncMotionLoop()
            publishSnapshot()
        }

        fun scheduleAutoPeekIfEligible() {
            mainHandler.removeCallbacks(autoPeekRunnable)
            if (appConfig.lowDisturbanceMode) return
            if (hideStage == HideStage.HIDDEN && hideAnchor != null) {
                val delayMs = (AUTO_PEEK_MIN_MS + Random.nextLong(AUTO_PEEK_MAX_MS - AUTO_PEEK_MIN_MS))
                mainHandler.postDelayed(autoPeekRunnable, delayMs)
            }
        }

        fun recallFromHide(announce: Boolean) = recallToScreen(announce = announce)

        fun recallToScreen(
            announce: Boolean,
            targetXOverride: Int? = null,
            smoothSlideDownMs: Long? = null,
        ) {
            if (!overlayAttached) return
            val view = petView ?: return
            val params = petParams ?: return
            val bounds = computeScreenBounds()
            val prevAnchor = hideAnchor
            val wasHidden = hideStage != HideStage.NONE && prevAnchor != null

            cancelDndTimers()
            cancelKeyboardLingerReturn()
            activeHideTransition = null
            pendingHideAnchor = null
            pendingHidePersist = false
            pendingHidePoseOverride = null
            recallWalkActive = false
            recallAnnouncePending = false
            keyboardAutoDodged = false
            preKeyboardHideAnchor = null
            preKeyboardPosX = null
            hideStage = HideStage.NONE
            hideAnchor = null
            currentHideLayout = null
            isDragging = false

            val standSpec = manifest.resolveState("stand")
            currentMetrics = computeMetricsFor(standSpec, instanceConfig.scalePercent)
            val fullW = currentMetrics.windowWidthPx
            val fullH = currentMetrics.windowHeightPx
            val (rx, ry) = EdgeHideController.computeRecallPosition(
                anchor = prevAnchor,
                fullWidth = fullW,
                fullHeight = fullH,
                safeBounds = bounds,
                marginPx = (18f * density).roundToInt(),
                slotIndex = slotIndex,
                currentX = targetXOverride ?: params.x,
            )

            instanceConfig = instanceConfig.copy(
                lastPosX = rx,
                lastPosY = ry,
                hideAnchor = null,
            )

            val slideAnchor = if (wasHidden) prevAnchor else null
            if (slideAnchor != null && !appConfig.lowDisturbanceMode) {
                val fromX = params.x.toFloat()
                val fromY = params.y.toFloat()
                val fromW = params.width
                val fromH = params.height
                val fromClipX = currentClipOffsetX
                val fromClipY = currentClipOffsetY
                val fromProgress = currentHideClipProgress
                val fromBaseRot = currentBaseRotationDegrees
                val fromTilt = currentTiltDegrees

                if (slideAnchor.isTopEdge) {
                    currentSpec = standSpec
                    currentStateName = "stand"
                    frameIndex = 0
                    repeatRemaining = standSpec.repeat.coerceAtLeast(1)
                    val dropX = rx.toFloat()
                    val dropTopY = bounds.top.toFloat()

                    activeHideTransition = HideTransition(
                        startTimeMs = SystemClock.elapsedRealtime(),
                        durationMs = EdgeHideController.HIDE_PEEK_ANIM_MS,
                        fromX = fromX,
                        fromY = fromY,
                        fromWidth = fromW,
                        fromHeight = fromH,
                        fromClipOffsetX = fromClipX,
                        fromClipOffsetY = fromClipY,
                        fromClipProgress = fromProgress,
                        fromBaseRotationDegrees = fromBaseRot,
                        fromTiltDegrees = fromTilt,
                        toX = dropX,
                        toY = dropTopY,
                        toWidth = fullW,
                        toHeight = fullH,
                        toClipOffsetX = 0f,
                        toClipOffsetY = 0f,
                        toClipProgress = 0f,
                        toBaseRotationDegrees = 0f,
                        toTiltDegrees = 0f,
                        useInOutEase = false,
                        onComplete = {
                            currentClipOffsetX = 0f
                            currentClipOffsetY = 0f
                            currentHideClipProgress = 0f
                            currentBaseRotationDegrees = 0f
                            currentTiltDegrees = 0f
                            physics.setPosition(dropX, dropTopY)
                            if (ry - dropTopY > 12f) {
                                physics.startFall()
                                setState(
                                    stateName = "fall",
                                    bubbleText = if (announce) scheduler.pickLine("recall") else null,
                                )
                            } else {
                                setState(
                                    stateName = "stand",
                                    bubbleText = if (announce) scheduler.pickLine("recall") else null,
                                )
                            }
                        },
                    )
                    renderCurrentFrame()
                    syncMotionLoop()
                    return
                }

                val edgeX = if (slideAnchor.isLeftSide) {
                    bounds.left.toFloat()
                } else {
                    (bounds.right - fullW).coerceAtLeast(bounds.left).toFloat()
                }
                val isDedicatedSidePeek =
                    (slideAnchor == HideAnchor.LEFT_EDGE && currentStateName == "edge_peek_right") ||
                        (slideAnchor == HideAnchor.RIGHT_EDGE && currentStateName == "edge_peek_left")

                if (isDedicatedSidePeek) {
                    // Slide smoothly down along the screen wall while still in the flush edge_peek pose,
                    // then expand cleanly to full unclipped width at ground level and walk inward.
                    val hideBounds = computeHideBoundsFor(slideAnchor, bounds)
                    val peekMetrics = computeMetricsFor(currentSpec, instanceConfig.scalePercent)
                    currentMetrics = peekMetrics
                    val peekLayout = EdgeHideController.computeLayout(
                        anchor = slideAnchor,
                        stage = HideStage.PEEKING,
                        fullWidth = peekMetrics.windowWidthPx,
                        fullHeight = peekMetrics.windowHeightPx,
                        currentY = ry,
                        safeBounds = hideBounds,
                        minExposedPx = minExposedWidthPx(),
                        availableStates = manifest.states.keys,
                        currentX = params.x,
                    )
                    activeHideTransition = HideTransition(
                        startTimeMs = SystemClock.elapsedRealtime(),
                        durationMs = smoothSlideDownMs ?: EdgeHideController.HIDE_PEEK_ANIM_MS,
                        fromX = fromX,
                        fromY = fromY,
                        fromWidth = fromW,
                        fromHeight = fromH,
                        fromClipOffsetX = fromClipX,
                        fromClipOffsetY = fromClipY,
                        fromClipProgress = fromProgress,
                        fromBaseRotationDegrees = fromBaseRot,
                        fromTiltDegrees = fromTilt,
                        toX = peekLayout.windowX.toFloat(),
                        toY = peekLayout.windowY.toFloat(),
                        toWidth = peekLayout.windowWidth,
                        toHeight = peekLayout.windowHeight,
                        toClipOffsetX = peekLayout.clipOffsetX,
                        toClipOffsetY = peekLayout.clipOffsetY,
                        toClipProgress = 1f,
                        toBaseRotationDegrees = 0f,
                        toTiltDegrees = 0f,
                        useInOutEase = smoothSlideDownMs != null,
                        onComplete = {
                            currentSpec = standSpec
                            currentStateName = "stand"
                            currentMetrics = computeMetricsFor(standSpec, instanceConfig.scalePercent)
                            currentClipOffsetX = 0f
                            currentClipOffsetY = 0f
                            currentHideClipProgress = 0f
                            currentBaseRotationDegrees = 0f
                            currentTiltDegrees = 0f
                            params.width = fullW
                            params.height = fullH
                            params.x = edgeX.roundToInt()
                            params.y = ry
                            physics.setPosition(edgeX, ry.toFloat())
                            try {
                                windowManager.updateViewLayout(view, params)
                            } catch (_: Exception) {
                            }
                            val inwardTargetX = if (slideAnchor.isLeftSide) {
                                maxOf(rx.toFloat(), edgeX + minOf(fullW * 0.45f, 64f * density))
                                    .coerceIn(bounds.left.toFloat(), maxOf(bounds.left, bounds.right - fullW).toFloat())
                            } else {
                                minOf(rx.toFloat(), edgeX - minOf(fullW * 0.45f, 64f * density))
                                    .coerceIn(bounds.left.toFloat(), maxOf(bounds.left, bounds.right - fullW).toFloat())
                            }
                            if (abs(inwardTargetX - edgeX) > 12f) {
                                recallWalkActive = true
                                recallAnnouncePending = announce
                                val walkState = if (inwardTargetX > edgeX) "walk_right" else "walk_left"
                                setState(stateName = walkState, walkTargetX = inwardTargetX)
                            } else {
                                setState(
                                    stateName = "stand",
                                    bubbleText = if (announce) scheduler.pickLine("recall") else null,
                                )
                            }
                        },
                    )
                    renderCurrentFrame()
                    syncMotionLoop()
                    return
                }

                currentSpec = standSpec
                currentStateName = "stand"
                frameIndex = 0
                repeatRemaining = standSpec.repeat.coerceAtLeast(1)

                activeHideTransition = HideTransition(
                    startTimeMs = SystemClock.elapsedRealtime(),
                    durationMs = smoothSlideDownMs ?: EdgeHideController.HIDE_PEEK_ANIM_MS,
                    fromX = fromX,
                    fromY = fromY,
                    fromWidth = fromW,
                    fromHeight = fromH,
                    fromClipOffsetX = fromClipX,
                    fromClipOffsetY = fromClipY,
                    fromClipProgress = fromProgress,
                    fromBaseRotationDegrees = fromBaseRot,
                    fromTiltDegrees = fromTilt,
                    toX = edgeX,
                    toY = ry.toFloat(),
                    toWidth = fullW,
                    toHeight = fullH,
                    toClipOffsetX = 0f,
                    toClipOffsetY = 0f,
                    toClipProgress = 0f,
                    toBaseRotationDegrees = 0f,
                    toTiltDegrees = 0f,
                    useInOutEase = smoothSlideDownMs != null,
                    onComplete = {
                        currentClipOffsetX = 0f
                        currentClipOffsetY = 0f
                        currentHideClipProgress = 0f
                        currentBaseRotationDegrees = 0f
                        currentTiltDegrees = 0f
                        val inwardTargetX = if (slideAnchor.isLeftSide) {
                            maxOf(rx.toFloat(), edgeX + minOf(fullW * 0.45f, 64f * density))
                                .coerceIn(bounds.left.toFloat(), maxOf(bounds.left, bounds.right - fullW).toFloat())
                        } else {
                            minOf(rx.toFloat(), edgeX - minOf(fullW * 0.45f, 64f * density))
                                .coerceIn(bounds.left.toFloat(), maxOf(bounds.left, bounds.right - fullW).toFloat())
                        }
                        if (abs(inwardTargetX - edgeX) > 12f) {
                            recallWalkActive = true
                            recallAnnouncePending = announce
                            val walkState = if (inwardTargetX > edgeX) "walk_right" else "walk_left"
                            setState(stateName = walkState, walkTargetX = inwardTargetX)
                        } else {
                            setState(
                                stateName = "stand",
                                bubbleText = if (announce) scheduler.pickLine("recall") else null,
                            )
                        }
                    },
                )
                renderCurrentFrame()
                syncMotionLoop()
                return
            }

            currentClipOffsetX = 0f
            currentClipOffsetY = 0f
            currentHideClipProgress = 0f
            currentBaseRotationDegrees = 0f
            currentTiltDegrees = 0f
            params.width = fullW
            params.height = fullH
            params.x = rx
            params.y = ry
            physics.setPosition(rx.toFloat(), ry.toFloat())
            try {
                windowManager.updateViewLayout(view, params)
            } catch (_: Exception) {
            }

            setState(
                stateName = "stand",
                bubbleText = if (announce) scheduler.pickLine("recall") else null,
                manualInteractionInDnd = appConfig.lowDisturbanceMode,
            )
        }

        fun settleForDndNow() {
            if (!overlayAttached || !appConfig.lowDisturbanceMode) return
            val bounds = computeScreenBounds()
            val chosen = EdgeHideController.chooseFreeAnchor(
                preferredAnchor = hideAnchor,
                x = physics.posX,
                fullWidth = currentFullWidth(),
                safeBounds = bounds,
                occupiedAnchors = occupiedHideAnchors(excludePetId = petId),
                preferCorner = true,
            )
            val quietPose = if (chosen.isCorner && manifest.hasState("sleep")) {
                "sleep"
            } else {
                EdgeHideController.recommendedPoseState(chosen, manifest.states.keys)
            }
            enterHide(chosen, HideStage.HIDDEN, persist = true, poseOverride = quietPose)
            publishSnapshot()
        }

        fun onScreenBoundsChanged(bounds: ScreenBounds) {
            if (!overlayAttached) return
            activeHideTransition = null
            pendingHideAnchor = null
            recallWalkActive = false
            val anchor = hideAnchor
            if (anchor != null && hideStage != HideStage.NONE) {
                enterHide(anchor, hideStage, persist = false)
                return
            }
            currentClipOffsetX = 0f
            currentClipOffsetY = 0f
            currentHideClipProgress = 0f
            currentBaseRotationDegrees = 0f
            currentTiltDegrees = 0f
            val params = petParams ?: return
            val (cx, cy) = bounds.clampPosition(
                x = physics.posX.roundToInt(),
                y = bounds.groundYFor(params.height),
                petWidthPx = params.width,
                petHeightPx = params.height,
            )
            applyPosition(cx.toFloat(), cy.toFloat())
            updatePersistedPosition()
        }

        // ---- Scale & Visibility (Block 05 & Block 08) ----

        fun setScalePercent(newPercent: Int) {
            val clamped = newPercent.coerceIn(
                PetInstanceConfig.MIN_SCALE_PERCENT,
                PetInstanceConfig.MAX_SCALE_PERCENT,
            )
            if (clamped == instanceConfig.scalePercent) return
            instanceConfig = instanceConfig.copy(scalePercent = clamped).clamped()

            if (clamped == 0) {
                // 0% hides overlay from screen (touches pass through) while preserving visible preference & card.
                interruptSocialFor(petId)
                detach()
                return
            }

            if (!instanceConfig.visible) {
                // Respect manual hidden preference even when raising scale above 0%.
                return
            }

            if (!overlayAttached) {
                attach()
                if (appConfig.lowDisturbanceMode) {
                    settleForDndNow()
                } else if (instanceConfig.hideAnchor != null) {
                    enterHide(instanceConfig.hideAnchor!!, HideStage.HIDDEN, persist = false)
                } else {
                    setState("stand")
                }
                return
            }

            resizeForCurrentSpec()
            renderCurrentFrame()
            updatePersistedPosition()
        }

        fun setAccessory(accessoryId: String) {
            val normalized = PetInstanceConfig.normalizeAccessoryId(accessoryId)
            if (normalized == instanceConfig.accessoryId) return
            instanceConfig = instanceConfig.copy(accessoryId = normalized).clamped()
            petView?.setAccessory(normalized)
        }

        fun clearTransientHideStateForStand() {
            cancelDndTimers()
            cancelKeyboardLingerReturn()
            activeHideTransition = null
            pendingHideAnchor = null
            pendingHidePersist = false
            pendingHidePoseOverride = null
            recallWalkActive = false
            recallAnnouncePending = false
            keyboardAutoDodged = false
            preKeyboardHideAnchor = null
            preKeyboardPosX = null
            hideStage = HideStage.NONE
            hideAnchor = null
            currentHideLayout = null
            currentClipOffsetX = 0f
            currentClipOffsetY = 0f
            currentHideClipProgress = 0f
            currentBaseRotationDegrees = 0f
            currentTiltDegrees = 0f
            val standSpec = manifest.resolveState("stand")
            currentMetrics = computeMetricsFor(standSpec, instanceConfig.scalePercent)
        }

        fun setVisible(visible: Boolean) {
            if (visible == instanceConfig.visible) return
            instanceConfig = instanceConfig.copy(visible = visible).clamped()
            if (!visible) {
                interruptSocialFor(petId)
                detach()
            } else if (instanceConfig.scalePercent > 0 && !overlayAttached) {
                attach()
                if (appConfig.lowDisturbanceMode) {
                    settleForDndNow()
                } else if (instanceConfig.hideAnchor != null) {
                    enterHide(instanceConfig.hideAnchor!!, HideStage.HIDDEN, persist = false)
                } else {
                    setState("stand")
                }
            }
        }

        // ---- Interactions ----

        private fun exitHideImmediatelyForInteraction(targetStateName: String) {
            val needsExit = hideStage != HideStage.NONE ||
                activeHideTransition != null ||
                currentHideClipProgress > 0.001f ||
                abs(currentBaseRotationDegrees) > 0.01f ||
                abs(currentTiltDegrees) > 0.01f
            if (!needsExit) return

            val view = petView ?: return
            val params = petParams ?: return
            val prevAnchor = hideAnchor

            cancelDndTimers()
            cancelKeyboardLingerReturn()
            activeHideTransition = null
            pendingHideAnchor = null
            pendingHidePersist = false
            pendingHidePoseOverride = null
            recallWalkActive = false
            recallAnnouncePending = false
            keyboardAutoDodged = false
            preKeyboardHideAnchor = null
            preKeyboardPosX = null
            hideStage = HideStage.NONE
            hideAnchor = null
            currentHideLayout = null
            currentClipOffsetX = 0f
            currentClipOffsetY = 0f
            currentHideClipProgress = 0f
            currentBaseRotationDegrees = 0f
            currentTiltDegrees = 0f

            val targetSpec = manifest.resolveState(targetStateName)
            val nextMetrics = computeMetricsFor(targetSpec, instanceConfig.scalePercent)
            currentMetrics = nextMetrics
            val bounds = computeScreenBounds()
            val (rx, ry) = EdgeHideController.computeRecallPosition(
                anchor = prevAnchor,
                fullWidth = nextMetrics.windowWidthPx,
                fullHeight = nextMetrics.windowHeightPx,
                safeBounds = bounds,
                marginPx = (18f * density).roundToInt(),
                slotIndex = slotIndex,
                currentX = params.x,
            )
            params.width = nextMetrics.windowWidthPx
            params.height = nextMetrics.windowHeightPx
            params.x = rx
            params.y = ry
            physics.setPosition(rx.toFloat(), ry.toFloat())
            try {
                windowManager.updateViewLayout(view, params)
            } catch (_: Exception) {
            }
            instanceConfig = instanceConfig.copy(
                lastPosX = rx,
                lastPosY = ry,
                hideAnchor = null,
            )
            persistAppConfig()
        }

        fun pat() {
            exitHideImmediatelyForInteraction("patpat")
            pendingHideAnchor = null
            recallWalkActive = false
            val bounds = computeScreenBounds()
            val patCommands = socialCoordinator.onPetPatted(
                petId = petId,
                cats = buildSocialSnapshots(bounds),
                lowDisturbanceMode = appConfig.lowDisturbanceMode,
            )
            petState = petState.pat()
            repository.saveState(petId, petState)
            soundPlayer?.play(PetSoundEvent.PURR)
            recordCompanionInteraction(InteractionKind.PAT)
            val params = petParams
            if (params != null && !appConfig.lowDisturbanceMode) {
                physics.spawnHearts(
                    params.width,
                    params.height,
                    density,
                    count = 3,
                    fxStyle = appConfig.interactionFx,
                )
            }
            setState(
                stateName = "patpat",
                bubbleText = scheduler.pickLine("pat"),
                manualInteractionInDnd = appConfig.lowDisturbanceMode,
            )
            applySocialCommands(
                patCommands.filterNot { it is SocialCommand.StopAndPose && it.petId == petId },
            )
            refreshNotification()
        }

        fun feed(snackType: String) {
            if (!overlayAttached) return
            exitHideImmediatelyForInteraction("feed")
            val (amount, lineKey) = when (snackType) {
                "treat" -> 26 to "feed_treat"
                "cucumber" -> 14 to "feed_cucumber"
                else -> 18 to "feed_fish"
            }
            petState = petState.feed(amount)
            repository.saveState(petId, petState)
            soundPlayer?.play(PetSoundEvent.CRUNCH)
            recordCompanionInteraction(InteractionKind.FEED)
            val params = petParams
            if (params != null && !appConfig.lowDisturbanceMode) {
                physics.spawnHearts(
                    params.width,
                    params.height,
                    density,
                    count = 2,
                    fxStyle = appConfig.interactionFx,
                )
            }
            setState(
                stateName = "feed",
                bubbleText = scheduler.pickLine(lineKey),
                manualInteractionInDnd = appConfig.lowDisturbanceMode,
            )
            refreshNotification()
        }

        fun triggerEasterEgg(stateName: String?) {
            if (!overlayAttached) return
            interruptSocialFor(petId)
            val (chosen, line) = if (stateName != null) {
                stateName to scheduler.pickLine(stateName)
            } else {
                scheduler.chooseEasterEgg()
            }
            exitHideImmediatelyForInteraction(chosen)
            setState(
                stateName = chosen,
                bubbleText = line,
                autonomousDurationSec = scheduler.durationForState(chosen),
                manualInteractionInDnd = appConfig.lowDisturbanceMode,
            )
        }

        fun triggerPose(stateKey: String) {
            if (!overlayAttached) return
            if (!stateKey.startsWith("edge_peek_")) {
                exitHideImmediatelyForInteraction(stateKey)
            }
            when (stateKey) {
                "easter_pillow", "easter_sploot", "easter_belly" -> triggerEasterEgg(stateKey)
                "sulk" -> setState(
                    stateName = "sulk",
                    autoReturnSec = 3.0f,
                    bubbleText = scheduler.pickLine("sulk"),
                    manualInteractionInDnd = appConfig.lowDisturbanceMode,
                )

                else -> setState(
                    stateName = stateKey,
                    manualInteractionInDnd = appConfig.lowDisturbanceMode,
                )
            }
        }

        fun maybeShowBubble(message: String, force: Boolean = false, durationMs: Long = 3200L) {
            if (!force && !appConfig.bubbleEnabled) return
            val params = petParams ?: return
            bubbleController.show(
                message = message,
                petX = params.x,
                petY = params.y,
                petWidth = params.width,
                bounds = computeScreenBounds(),
                durationMs = durationMs,
            )
        }

        private fun updatePersistedPosition() {
            val params = petParams ?: return
            instanceConfig = instanceConfig.copy(
                lastPosX = params.x,
                lastPosY = params.y,
                hideAnchor = if (hideStage != HideStage.NONE) hideAnchor else null,
            )
            persistAppConfig()
        }

        fun toSnapshot(): PetInstanceSnapshot = PetInstanceSnapshot(
            petId = petId,
            petName = manifest.petName,
            iconAssetPath = manifest.resolveIconAssetPath(),
            currentState = currentStateName,
            currentStateLabel = currentSpec.label,
            petState = petState,
            instanceConfig = instanceConfig,
            attached = overlayAttached,
            hideStage = hideStage,
            isSocialActive = socialCoordinator.isParticipant(petId),
        )

        // ---- PetOverlayView.GestureListener ----

        override fun onSingleTap() {
            if (hideStage != HideStage.NONE && hideAnchor != null) {
                cancelKeyboardLingerReturn()
                keyboardAutoDodged = false
                preKeyboardHideAnchor = null
                preKeyboardPosX = null
                when (EdgeHideController.onTapExposed(hideStage)) {
                    HideTapAction.PEEK -> {
                        peekFromEdge(AUTO_PEEK_HOLD_MS)
                        return
                    }

                    HideTapAction.RECALL -> {
                        recallFromHide(announce = false)
                        publishSnapshot()
                        return
                    }

                    HideTapAction.NONE -> Unit
                }
            }
            pat()
        }

        override fun onDoubleTap() {
            if (hideStage != HideStage.NONE) {
                recallFromHide(announce = false)
                publishSnapshot()
                return
            }
            triggerEasterEgg(null)
        }

        override fun onLongPress() {
            quickMenuOverlay?.show(petId, PetRuntimeBus.snapshot)
        }

        override fun onDragStart(rawX: Float, rawY: Float) {
            val view = petView ?: return
            interruptSocialFor(petId)
            flipHorizontal = false
            activeHideTransition = null
            pendingHideAnchor = null
            recallWalkActive = false
            cancelKeyboardLingerReturn()
            keyboardAutoDodged = false
            preKeyboardHideAnchor = null
            preKeyboardPosX = null
            isDragging = true
            lastDragRawX = rawX
            lastDragRawY = rawY

            if (hideStage != HideStage.NONE && hideAnchor != null) {
                dragStartedFromHidden = true
                return
            }
            dragStartedFromHidden = false
            val (ax, ay) = view.computeDragAnchorOffset()
            dragAnchorX = ax
            dragAnchorY = ay
            dragAnchorRatioX = ax.toFloat() / view.width.coerceAtLeast(1).toFloat()
            dragAnchorRatioY = ay.toFloat() / view.height.coerceAtLeast(1).toFloat()
            val bubble = if (scheduler.shouldShowDragBubble()) scheduler.pickLine("drag") else null
            setState("drag", bubbleText = bubble)
            applyPosition(rawX - dragAnchorX, rawY - dragAnchorY)
        }

        override fun onDragMove(rawX: Float, rawY: Float, totalDeltaX: Float, totalDeltaY: Float) {
            if (!isDragging) return
            lastDragRawX = rawX
            lastDragRawY = rawY

            if (dragStartedFromHidden) {
                val anchor = hideAnchor
                if (anchor != null && EdgeHideController.shouldRecallOnDrag(anchor, totalDeltaX, totalDeltaY, 24f * density)) {
                    dragStartedFromHidden = false
                    cancelDndTimers()
                    hideStage = HideStage.NONE
                    hideAnchor = null
                    currentHideLayout = null
                    currentClipOffsetX = 0f
                    currentClipOffsetY = 0f
                    currentHideClipProgress = 0f
                    currentBaseRotationDegrees = 0f
                    currentTiltDegrees = 0f
                    val dragSpec = manifest.resolveState("drag")
                    currentMetrics = computeMetricsFor(dragSpec, instanceConfig.scalePercent)
                    val params = petParams
                    val view = petView
                    if (params != null && view != null) {
                        params.width = currentMetrics.windowWidthPx
                        params.height = currentMetrics.windowHeightPx
                        dragAnchorRatioX = 0.5f
                        dragAnchorRatioY = 0.28f
                        dragAnchorX = (params.width * dragAnchorRatioX).roundToInt()
                        dragAnchorY = (params.height * dragAnchorRatioY).roundToInt()
                        params.x = (rawX - dragAnchorX).roundToInt()
                        params.y = (rawY - dragAnchorY).roundToInt()
                        try {
                            windowManager.updateViewLayout(view, params)
                        } catch (_: Exception) {
                        }
                    }
                    setState("drag")
                    applyPosition(rawX - dragAnchorX, rawY - dragAnchorY)
                }
                return
            }

            applyPosition(rawX - dragAnchorX, rawY - dragAnchorY)
        }

        override fun onDragEnd() {
            if (!isDragging) return
            isDragging = false
            if (dragStartedFromHidden) {
                dragStartedFromHidden = false
                return
            }

            val bounds = computeScreenBounds()
            val snapAnchor = EdgeHideController.detectSnapAnchorOnDrop(
                x = physics.posX,
                y = physics.posY,
                fullWidth = currentFullWidth(),
                fullHeight = currentFullHeight(),
                safeBounds = bounds,
                edgeThresholdPx = 28f * density,
                occupiedAnchors = occupiedHideAnchors(excludePetId = petId),
            )
            if (snapAnchor != null) {
                pendingDndSettle = false
                enterHide(snapAnchor, HideStage.HIDDEN, persist = true, animate = true, fromDrag = true)
                publishSnapshot()
                return
            }

            physics.startFall()
            setState("fall")
        }
    }

    private data class ActiveDuoOverlay(
        val sceneKey: String,
        val spec: DuoSceneSpec,
        val primaryId: String,
        val partnerId: String,
        val view: DuoOverlayView,
        val params: WindowManager.LayoutParams,
        val physics: PhysicsEngine = PhysicsEngine(),
        var frameIndex: Int = 0,
        val endsAtMs: Long,
    )

    private data class HideTransition(
        val startTimeMs: Long,
        val durationMs: Long,
        val fromX: Float,
        val fromY: Float,
        val fromWidth: Int,
        val fromHeight: Int,
        val fromClipOffsetX: Float,
        val fromClipOffsetY: Float,
        val fromClipProgress: Float,
        val fromBaseRotationDegrees: Float,
        val fromTiltDegrees: Float,
        val toX: Float,
        val toY: Float,
        val toWidth: Int,
        val toHeight: Int,
        val toClipOffsetX: Float,
        val toClipOffsetY: Float,
        val toClipProgress: Float,
        val toBaseRotationDegrees: Float,
        val toTiltDegrees: Float,
        val useInOutEase: Boolean = false,
        val onComplete: () -> Unit = {},
    )

    // ---- Notifications ----

    private fun createNotificationChannels() {
        val serviceChannel = NotificationChannel(
            CHANNEL_SERVICE,
            getString(R.string.notif_channel_service),
            NotificationManager.IMPORTANCE_LOW,
        ).apply {
            description = getString(R.string.notif_channel_service_desc)
            setShowBadge(false)
        }
        val reminderChannel = NotificationChannel(
            CHANNEL_REMINDER,
            getString(R.string.notif_channel_reminder),
            NotificationManager.IMPORTANCE_DEFAULT,
        ).apply {
            description = getString(R.string.notif_channel_reminder_desc)
        }
        notificationManager.createNotificationChannel(serviceChannel)
        notificationManager.createNotificationChannel(reminderChannel)
    }

    private fun buildServiceNotification(): Notification {
        val openAppIntent = PendingIntent.getActivity(
            this,
            100,
            Intent(this, MainActivity::class.java).apply {
                addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val toggleVisibilityIntent = PendingIntent.getService(
            this,
            103,
            Intent(this, PetOverlayService::class.java).apply {
                action = ACTION_TOGGLE_ALL_HIDDEN
            },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val toggleInteractiveIntent = PendingIntent.getService(
            this,
            101,
            Intent(this, PetOverlayService::class.java).apply {
                action = ACTION_TOGGLE_TOUCH_INTERACTIVE
            },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val recallIntent = PendingIntent.getService(
            this,
            102,
            Intent(this, PetOverlayService::class.java).apply { action = ACTION_RECALL_ALL },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val restoreNotificationIntent = PendingIntent.getService(
            this,
            104,
            Intent(this, PetOverlayService::class.java).apply { action = ACTION_RESTORE_NOTIFICATION },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val pomoSuffix = if (::companionTools.isInitialized) {
            when (companionTools.pomodoroPhase) {
                PomodoroPhase.WORK -> " · 🍅专注中"
                PomodoroPhase.BREAK -> " · ☕休息中"
                PomodoroPhase.IDLE -> ""
            }
        } else {
            ""
        }
        val visibilityActionLabel = notificationVisibilityActionLabel(!allPetsHidden)
        val interactiveSuffix = if (appConfig.touchInteractive) "" else " · 已关闭互动"
        val interactiveActionLabel = notificationInteractiveActionLabel(appConfig.touchInteractive)

        val activeNames = controllers.values
            .filter { it.overlayAttached }
            .joinToString(" & ") { it.manifest.petName }
            .ifEmpty { "小咪" }
        val primaryState = controllers[primaryPetId]?.petState ?: PetState()
        val contentTitle = if (allPetsHidden) {
            "${activeNames}已隐藏（点「显示」随时回来）"
        } else {
            "${activeNames}正在桌面陪你$interactiveSuffix$pomoSuffix"
        }

        return NotificationCompat.Builder(this, CHANNEL_SERVICE)
            .setSmallIcon(R.drawable.ic_pet_notification)
            .setContentTitle(contentTitle)
            .setContentText("心情 ${primaryState.mood} | 饱食 ${primaryState.hunger} | 亲密 ${primaryState.affection}")
            .setOngoing(true)
            .setAutoCancel(false)
            .setSilent(true)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .setContentIntent(openAppIntent)
            .setDeleteIntent(restoreNotificationIntent)
            .addAction(0, visibilityActionLabel, toggleVisibilityIntent)
            .addAction(0, "召唤", recallIntent)
            .addAction(0, interactiveActionLabel, toggleInteractiveIntent)
            .build()
            .apply {
                flags = flags or Notification.FLAG_ONGOING_EVENT or Notification.FLAG_NO_CLEAR
            }
    }

    private fun startForegroundCompat() {
        val notif = buildServiceNotification()
        val fgsType = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
        } else {
            0
        }
        ServiceCompat.startForeground(this, SERVICE_NOTIFICATION_ID, notif, fgsType)
    }

    private fun refreshNotification() {
        try {
            notificationManager.notify(SERVICE_NOTIFICATION_ID, buildServiceNotification())
        } catch (_: Exception) {
        }
    }

    private fun postReminderNotification(title: String, message: String) {
        val openIntent = PendingIntent.getActivity(
            this,
            300,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val notif = NotificationCompat.Builder(this, CHANNEL_REMINDER)
            .setSmallIcon(R.drawable.ic_pet_notification)
            .setContentTitle("小咪 · $title")
            .setContentText(message)
            .setAutoCancel(true)
            .setContentIntent(openIntent)
            .build()
        try {
            notificationManager.notify(++notificationIdCounter, notif)
        } catch (_: Exception) {
        }
    }

    companion object {
        private const val MOTION_INTERVAL_MS = 20L
        private const val DECAY_INTERVAL_MS = 5 * 60 * 1000L
        private const val AUTO_PEEK_MIN_MS = 18_000L
        private const val AUTO_PEEK_MAX_MS = 40_000L
        private const val AUTO_PEEK_HOLD_MS = 3_500L
        private const val DND_FEEDBACK_RETURN_MS = 2_500L
        private const val KEYBOARD_OPEN_DEBOUNCE_MS = 30L
        private const val KEYBOARD_CLOSE_DEBOUNCE_MS = 280L
        private const val SCENE_HIDE_DEBOUNCE_MS = 60L
        private const val SCENE_SHOW_DEBOUNCE_MS = 400L
        private const val EDGE_AUTO_HIDE_CHANCE = 0.25f
        private const val BASE_DUO_DP = 240f
        private const val DUO_FADE_DURATION_MS = 150L

        private const val SERVICE_NOTIFICATION_ID = 1001
        private const val CHANNEL_SERVICE = "xiaomi_pet_service"
        private const val CHANNEL_REMINDER = "xiaomi_pet_reminder"

        private val NON_AUTONOMOUS_STATES = setOf("drag", "fall", "patpat", "feed", "sulk")

        const val ACTION_START = "com.xiaomi.desktoppet.action.START"
        const val ACTION_STOP = "com.xiaomi.desktoppet.action.STOP"
        const val ACTION_FEED = "com.xiaomi.desktoppet.action.FEED"
        const val ACTION_SET_POSE = "com.xiaomi.desktoppet.action.SET_POSE"
        const val ACTION_TRIGGER_EASTER = "com.xiaomi.desktoppet.action.TRIGGER_EASTER"
        const val ACTION_SET_SCALE = "com.xiaomi.desktoppet.action.SET_SCALE"
        const val ACTION_SET_SCALE_PERCENT = "com.xiaomi.desktoppet.action.SET_SCALE_PERCENT"
        const val ACTION_SET_PET_VISIBLE = "com.xiaomi.desktoppet.action.SET_PET_VISIBLE"
        const val ACTION_SET_LOW_DISTURBANCE = "com.xiaomi.desktoppet.action.SET_LOW_DISTURBANCE"
        const val ACTION_HIDE_EDGE = "com.xiaomi.desktoppet.action.HIDE_EDGE"
        const val ACTION_HIDE_TOP = "com.xiaomi.desktoppet.action.HIDE_TOP"
        const val ACTION_HIDE_CORNER = "com.xiaomi.desktoppet.action.HIDE_CORNER"
        const val ACTION_SET_AVOID_KEYBOARD = "com.xiaomi.desktoppet.action.SET_AVOID_KEYBOARD"
        const val ACTION_SET_TOUCH_INTERACTIVE = "com.xiaomi.desktoppet.action.SET_TOUCH_INTERACTIVE"
        const val ACTION_TOGGLE_TOUCH_INTERACTIVE = "com.xiaomi.desktoppet.action.TOGGLE_TOUCH_INTERACTIVE"
        const val ACTION_SET_ALL_HIDDEN = "com.xiaomi.desktoppet.action.SET_ALL_HIDDEN"
        const val ACTION_TOGGLE_ALL_HIDDEN = "com.xiaomi.desktoppet.action.TOGGLE_ALL_HIDDEN"
        const val ACTION_RESTORE_NOTIFICATION = "com.xiaomi.desktoppet.action.RESTORE_NOTIFICATION"
        const val ACTION_RECALL_PET = "com.xiaomi.desktoppet.action.RECALL_PET"
        const val ACTION_RECALL_ALL = "com.xiaomi.desktoppet.action.RECALL_ALL"
        const val ACTION_RECALL_CORNER = "com.xiaomi.desktoppet.action.RECALL_CORNER"
        const val ACTION_SET_BUBBLE_ENABLED = "com.xiaomi.desktoppet.action.SET_BUBBLE_ENABLED"
        const val ACTION_TOGGLE_POMODORO = "com.xiaomi.desktoppet.action.TOGGLE_POMODORO"
        const val ACTION_SET_WATER_REMINDER = "com.xiaomi.desktoppet.action.SET_WATER_REMINDER"
        const val ACTION_TRIGGER_DUO_INTERACTION = "com.xiaomi.desktoppet.action.TRIGGER_DUO_INTERACTION"
        const val ACTION_START_TOUCH_CHASE = "com.xiaomi.desktoppet.action.START_TOUCH_CHASE"
        const val ACTION_RELOAD_PETS = "com.xiaomi.desktoppet.action.RELOAD_PETS"
        const val ACTION_SET_SOUND_FX = "com.xiaomi.desktoppet.action.SET_SOUND_FX"
        const val ACTION_SET_ACCESSORY = "com.xiaomi.desktoppet.action.SET_ACCESSORY"
        const val ACTION_SET_INTERACTION_FX = "com.xiaomi.desktoppet.action.SET_INTERACTION_FX"

        const val EXTRA_PET_ID = "pet_id"
        const val EXTRA_SNACK_TYPE = "snack_type"
        const val EXTRA_POSE = "pose"
        const val EXTRA_SCALE = "scale"
        const val EXTRA_SCALE_PERCENT = "scale_percent"
        const val EXTRA_ENABLED = "enabled"
        const val EXTRA_HIDE_ANCHOR = "hide_anchor"
        const val EXTRA_ACCESSORY_ID = "accessory_id"
        const val EXTRA_INTERACTION_FX = "interaction_fx"
        const val EXTRA_DUO_SCENE_KEY = "duo_scene_key"

        internal fun resolveOverlayTouchFlags(interactive: Boolean): Int {
            return if (interactive) {
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                    WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
                    WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN
            } else {
                // Omit FLAG_NOT_TOUCH_MODAL when non-touchable for clean click-through on Android 12+ OEMs.
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                    WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                    WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN
            }
        }

        internal fun computeSafePassThroughAlpha(
            systemMaxOpacity: Float?,
            multiWindowOverlapSafe: Boolean,
        ): Float {
            val maxOp = if (systemMaxOpacity != null && systemMaxOpacity.isFinite()) {
                systemMaxOpacity.coerceIn(0.1f, 1.0f)
            } else {
                0.8f
            }
            // Keep non-overlapping cats near Android 12+'s 0.80 touch-through ceiling (0.78) so they stay crisp.
            // Only when two overlay windows actually intersect do we drop to 1 - sqrt(1 - safeSingle) (~0.53)
            // so their combined opacity 1 - (1 - a)^2 stays strictly below systemMaxOpacity.
            val safeSingle = (maxOp - 0.02f).coerceIn(0.1f, 0.78f)
            if (!multiWindowOverlapSafe) return safeSingle
            val overlapSafe = (1.0 - kotlin.math.sqrt((1.0 - safeSingle).coerceAtLeast(0.05))).toFloat()
            return overlapSafe.coerceIn(0.1f, safeSingle)
        }

        internal fun rectsOverlap(
            x1: Int,
            y1: Int,
            w1: Int,
            h1: Int,
            x2: Int,
            y2: Int,
            w2: Int,
            h2: Int,
        ): Boolean {
            if (w1 <= 0 || h1 <= 0 || w2 <= 0 || h2 <= 0) return false
            return x1 < x2 + w2 && x1 + w1 > x2 && y1 < y2 + h2 && y1 + h1 > y2
        }

        internal fun notificationVisibilityActionLabel(showing: Boolean): String =
            if (showing) "隐藏" else "显示"

        internal fun notificationInteractiveActionLabel(interactive: Boolean): String =
            if (interactive) "关闭互动" else "开启互动"

        internal fun mainPanelInteractiveButtonLabel(interactive: Boolean): String =
            if (interactive) "🐾 关闭互动" else "🐾 允许互动"

        fun sendCommand(context: Context, action: String, extras: (Intent.() -> Unit)? = null) {
            val intent = Intent(context, PetOverlayService::class.java).apply {
                this.action = action
                extras?.invoke(this)
            }
            if (action == ACTION_STOP) {
                context.stopService(intent)
            } else {
                ContextCompat.startForegroundService(context, intent)
            }
        }
    }
}
