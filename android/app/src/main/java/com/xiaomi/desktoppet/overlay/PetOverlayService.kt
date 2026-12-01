package com.xiaomi.desktoppet.overlay

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.content.res.Configuration
import android.graphics.PixelFormat
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import android.util.DisplayMetrics
import android.view.Gravity
import android.view.WindowInsets
import android.view.WindowManager
import android.widget.Toast
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import com.xiaomi.desktoppet.R
import com.xiaomi.desktoppet.data.PetPreferencesRepository
import com.xiaomi.desktoppet.engine.BehaviorScheduler
import com.xiaomi.desktoppet.engine.CompanionTools
import com.xiaomi.desktoppet.engine.PhysicsEngine
import com.xiaomi.desktoppet.engine.PhysicsEvent
import com.xiaomi.desktoppet.engine.PomodoroPhase
import com.xiaomi.desktoppet.engine.ScreenBounds
import com.xiaomi.desktoppet.model.ManifestParser
import com.xiaomi.desktoppet.model.PetConfig
import com.xiaomi.desktoppet.model.PetManifest
import com.xiaomi.desktoppet.model.PetState
import com.xiaomi.desktoppet.model.StateSpec
import com.xiaomi.desktoppet.ui.MainActivity
import kotlin.math.abs
import kotlin.math.roundToInt

class PetOverlayService : Service(), PetOverlayView.GestureListener, QuickMenuOverlay.Callbacks {

    private lateinit var windowManager: WindowManager
    private lateinit var notificationManager: NotificationManager
    private lateinit var repository: PetPreferencesRepository
    private lateinit var manifest: PetManifest
    private lateinit var spriteCache: SpriteCache
    private lateinit var scheduler: BehaviorScheduler
    private lateinit var companionTools: CompanionTools

    private val physics = PhysicsEngine()
    private val mainHandler = Handler(Looper.getMainLooper())

    private var petView: PetOverlayView? = null
    private var petParams: WindowManager.LayoutParams? = null
    private var bubbleController: BubbleOverlayController? = null
    private var quickMenuOverlay: QuickMenuOverlay? = null

    private var petState: PetState = PetState()
    private var config: PetConfig = PetConfig()

    private var currentStateName: String = "stand"
    private lateinit var currentSpec: StateSpec
    private var frameIndex: Int = 0
    private var repeatRemaining: Int = 1
    private var isDragging: Boolean = false
    private var dragAnchorX: Int = 0
    private var dragAnchorY: Int = 0
    private var motionActive: Boolean = false
    private var returnTimerActive: Boolean = false
    private var autonomousEndElapsedMs: Long = 0L
    private var overlayAttached: Boolean = false
    private var notificationIdCounter: Int = 2000

    private val density: Float
        get() = resources.displayMetrics.density.coerceAtLeast(1f)

    private val animRunnable = object : Runnable {
        override fun run() {
            advanceFrame()
            val intervalMs = (1000.0 / currentSpec.fps.coerceAtLeast(0.5f)).roundToInt().coerceAtLeast(16)
            mainHandler.postDelayed(this, intervalMs.toLong())
        }
    }

    private val motionRunnable = object : Runnable {
        override fun run() {
            stepMotion()
            if (motionActive) {
                mainHandler.postDelayed(this, MOTION_INTERVAL_MS)
            }
        }
    }

    private val autonomousRunnable = Runnable {
        if (isDragging || currentStateName in NON_AUTONOMOUS_STATES) return@Runnable
        val decision = scheduler.nextDecision(currentStateName, petState)
        setState(
            stateName = decision.nextState,
            bubbleText = decision.bubbleText,
            autonomousDurationSec = decision.durationSec,
        )
    }

    private val returnToStandRunnable = Runnable {
        returnTimerActive = false
        if (!isDragging && currentStateName != "fall") {
            setState("stand")
        }
    }

    private val decayRunnable = object : Runnable {
        override fun run() {
            petState = petState.tickDecay()
            repository.saveState(petState)
            refreshNotification()
            publishSnapshot()
            mainHandler.postDelayed(this, DECAY_INTERVAL_MS)
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        windowManager = getSystemService(WINDOW_SERVICE) as WindowManager
        notificationManager = getSystemService(NOTIFICATION_SERVICE) as NotificationManager
        repository = PetPreferencesRepository(this)
        createNotificationChannels()

        petState = repository.loadState()
        config = repository.loadConfig()

        // Always enter foreground promptly to satisfy Android 8+ startForegroundService contract.
        startForegroundCompat()

        if (!Settings.canDrawOverlays(this)) {
            Toast.makeText(this, "请先在系统设置中开启“悬浮窗权限”", Toast.LENGTH_LONG).show()
            stopSelf()
            return
        }

        val loadedManifest = loadManifestFromAssets()
        if (loadedManifest == null) {
            Toast.makeText(this, "未找到小咪素材清单，请重新安装", Toast.LENGTH_LONG).show()
            stopSelf()
            return
        }
        manifest = loadedManifest
        spriteCache = SpriteCache(assets)
        scheduler = BehaviorScheduler(availableStates = manifest.states.keys)
        companionTools = CompanionTools(
            scheduler = scheduler,
            workMin = config.pomodoroWorkMin,
            breakMin = config.pomodoroBreakMin,
            waterIntervalMin = config.waterIntervalMin,
            onReminder = { title, message -> handleReminder(title, message) },
            onStatusChanged = {
                refreshNotification()
                publishSnapshot()
            },
        )
        if (config.waterReminderEnabled) {
            companionTools.setWaterReminder(true)
        }

        bubbleController = BubbleOverlayController(this, windowManager)
        quickMenuOverlay = QuickMenuOverlay(this, windowManager, this)

        attachPetOverlay()
        setState("stand")
        mainHandler.postDelayed(decayRunnable, DECAY_INTERVAL_MS)
        refreshNotification()
        publishSnapshot()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (!overlayAttached) {
            // Initialization failed (e.g. missing overlay permission).
            return START_NOT_STICKY
        }

        when (intent?.action) {
            ACTION_STOP -> {
                stopSelf()
                return START_NOT_STICKY
            }

            ACTION_FEED -> {
                val snack = intent.getStringExtra(EXTRA_SNACK_TYPE) ?: "fish"
                feed(snack)
            }

            ACTION_SET_POSE -> {
                val pose = intent.getStringExtra(EXTRA_POSE) ?: "stand"
                triggerPose(pose)
            }

            ACTION_TRIGGER_EASTER -> {
                triggerEasterEgg(null)
            }

            ACTION_SET_SCALE -> {
                val scale = intent.getFloatExtra(EXTRA_SCALE, config.scale)
                setScale(scale)
            }

            ACTION_SET_BUBBLE_ENABLED -> {
                val enabled = intent.getBooleanExtra(EXTRA_ENABLED, config.bubbleEnabled)
                setBubbleEnabled(enabled)
            }

            ACTION_TOGGLE_POMODORO -> {
                companionTools.togglePomodoro()
            }

            ACTION_SET_WATER_REMINDER -> {
                val enabled = intent.getBooleanExtra(EXTRA_ENABLED, !companionTools.waterEnabled)
                setWaterReminder(enabled)
            }

            ACTION_RECALL_CORNER -> {
                recallToCorner(announce = true)
            }
        }
        return START_STICKY
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        if (!overlayAttached) return
        val params = petParams ?: return
        val bounds = computeScreenBounds()
        val (cx, cy) = bounds.clampPosition(
            x = physics.posX.roundToInt(),
            y = bounds.groundYFor(params.height),
            petWidthPx = params.width,
            petHeightPx = params.height,
        )
        applyPosition(cx.toFloat(), cy.toFloat())
        persistPosition()
    }

    override fun onDestroy() {
        mainHandler.removeCallbacksAndMessages(null)
        motionActive = false
        if (::companionTools.isInitialized) {
            companionTools.stopAll()
        }
        quickMenuOverlay?.dismiss()
        bubbleController?.destroy()
        petView?.let { view ->
            view.cancelPendingGestures()
            if (overlayAttached) {
                try {
                    windowManager.removeView(view)
                } catch (_: Exception) {
                }
            }
        }
        overlayAttached = false
        if (::spriteCache.isInitialized) {
            spriteCache.clear()
        }
        if (::repository.isInitialized) {
            persistPosition()
            repository.saveState(petState)
        }
        PetRuntimeBus.publish(
            PetRuntimeBus.snapshot.copy(
                running = false,
                petState = petState,
                config = config,
                pomodoroPhase = PomodoroPhase.IDLE,
                pomodoroRemainingMin = 0,
            ),
        )
        super.onDestroy()
    }

    private fun loadManifestFromAssets(): PetManifest? {
        return try {
            val json = assets.open("manifest.json").bufferedReader(Charsets.UTF_8).use { it.readText() }
            ManifestParser.parse(json) { relPath ->
                try {
                    assets.open(relPath).use { true }
                } catch (_: Exception) {
                    false
                }
            }
        } catch (_: Exception) {
            null
        }
    }

    private fun targetPetSizePx(scale: Float): Pair<Int, Int> {
        val aspect = manifest.canvasHeight.toFloat() / manifest.canvasWidth.toFloat().coerceAtLeast(1f)
        val widthPx = (BASE_PET_DP * scale * density).roundToInt().coerceAtLeast(64)
        val heightPx = (widthPx * aspect).roundToInt().coerceAtLeast(64)
        return widthPx to heightPx
    }

    private fun attachPetOverlay() {
        val (petW, petH) = targetPetSizePx(config.scale)
        val bounds = computeScreenBounds()

        val initialPos = if (config.lastPosX != null && config.lastPosY != null) {
            bounds.clampPosition(config.lastPosX!!, config.lastPosY!!, petW, petH)
        } else {
            val cornerX = bounds.right - petW - (18f * density).roundToInt()
            val cornerY = bounds.groundYFor(petH)
            bounds.clampPosition(cornerX, cornerY, petW, petH)
        }

        val view = PetOverlayView(this, this)
        val params = WindowManager.LayoutParams(
            petW,
            petH,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = initialPos.first
            y = initialPos.second
        }

        windowManager.addView(view, params)
        petView = view
        petParams = params
        overlayAttached = true
        physics.setPosition(initialPos.first.toFloat(), initialPos.second.toFloat())
    }

    private fun computeScreenBounds(): ScreenBounds {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val metrics = windowManager.currentWindowMetrics
            val rect = metrics.bounds
            val insets = metrics.windowInsets.getInsetsIgnoringVisibility(
                WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout(),
            )
            ScreenBounds(
                left = rect.left + insets.left,
                top = rect.top + insets.top,
                right = rect.right - insets.right,
                bottom = rect.bottom - insets.bottom,
            )
        } else {
            val dm = DisplayMetrics()
            @Suppress("DEPRECATION")
            windowManager.defaultDisplay.getRealMetrics(dm)
            val statusBarH = getSystemDimenPx("status_bar_height", (24f * density).roundToInt())
            val navBarH = getSystemDimenPx("navigation_bar_height", (42f * density).roundToInt())
            ScreenBounds(
                left = 0,
                top = statusBarH,
                right = dm.widthPixels,
                bottom = (dm.heightPixels - navBarH).coerceAtLeast(statusBarH + 200),
            )
        }
    }

    private fun getSystemDimenPx(name: String, fallback: Int): Int {
        val id = resources.getIdentifier(name, "dimen", "android")
        return if (id > 0) resources.getDimensionPixelSize(id) else fallback
    }

    private fun applyPosition(x: Float, y: Float) {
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
        bubbleController?.reposition(targetX, targetY, params.width, computeScreenBounds())
    }

    private fun setState(
        stateName: String,
        autoReturnSec: Float? = null,
        bubbleText: String? = null,
        autonomousDurationSec: Float? = null,
    ) {
        mainHandler.removeCallbacks(returnToStandRunnable)
        returnTimerActive = false
        mainHandler.removeCallbacks(animRunnable)
        mainHandler.removeCallbacks(autonomousRunnable)

        val spec = manifest.resolveState(stateName)
        currentStateName = stateName
        currentSpec = spec
        frameIndex = 0
        repeatRemaining = spec.repeat.coerceAtLeast(1)

        renderCurrentFrame()
        val intervalMs = (1000.0 / spec.fps.coerceAtLeast(0.5f)).roundToInt().coerceAtLeast(16)
        mainHandler.postDelayed(animRunnable, intervalMs.toLong())

        if (stateName !in NON_AUTONOMOUS_STATES) {
            val delaySec = autonomousDurationSec ?: scheduler.randomDuration(5.0f, 10.0f)
            val delayMs = (delaySec * 1000f).roundToInt().coerceAtLeast(1000).toLong()
            autonomousEndElapsedMs = SystemClock.elapsedRealtime() + delayMs
            mainHandler.postDelayed(autonomousRunnable, delayMs)
        } else {
            autonomousEndElapsedMs = 0L
        }

        if (autoReturnSec != null && autoReturnSec > 0f) {
            returnTimerActive = true
            mainHandler.postDelayed(
                returnToStandRunnable,
                (autoReturnSec * 1000f).roundToInt().coerceAtLeast(100).toLong(),
            )
        }

        syncMotionLoop()
        if (!bubbleText.isNullOrBlank()) {
            maybeShowBubble(bubbleText)
        }
        publishSnapshot()
    }

    private fun renderCurrentFrame() {
        val view = petView ?: return
        val params = petParams ?: return
        if (currentSpec.frames.isEmpty()) return
        val idx = frameIndex % currentSpec.frames.size
        val bmp = spriteCache.loadFrame(currentSpec.frames[idx])
        val ratioX = params.width.toFloat() / manifest.canvasWidth.toFloat().coerceAtLeast(1f)
        val ratioY = params.height.toFloat() / manifest.canvasHeight.toFloat().coerceAtLeast(1f)
        view.updateFrame(
            bitmap = bmp,
            anchorOffsetXPx = currentSpec.anchorOffsetX * ratioX,
            anchorOffsetYPx = currentSpec.anchorOffsetY * ratioY,
            heartParticles = physics.hearts,
        )
    }

    private fun advanceFrame() {
        val count = currentSpec.frames.size
        if (count <= 0) return
        val next = frameIndex + 1
        if (next >= count) {
            if (currentSpec.loop) {
                frameIndex = 0
            } else {
                repeatRemaining -= 1
                if (repeatRemaining <= 0) {
                    if (!returnTimerActive) {
                        setState("stand")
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

    private fun syncMotionLoop() {
        val needsMotion =
            currentStateName == "walk_left" ||
                currentStateName == "walk_right" ||
                currentStateName == "fall" ||
                physics.hearts.isNotEmpty()

        if (needsMotion && !motionActive) {
            motionActive = true
            mainHandler.removeCallbacks(motionRunnable)
            mainHandler.postDelayed(motionRunnable, MOTION_INTERVAL_MS)
        } else if (!needsMotion && motionActive) {
            motionActive = false
            mainHandler.removeCallbacks(motionRunnable)
        }
    }

    private fun stepMotion() {
        val params = petParams ?: return
        val bounds = computeScreenBounds()
        val hadHearts = physics.hearts.isNotEmpty()

        val events = physics.step(
            dtSec = MOTION_INTERVAL_MS / 1000f,
            currentState = currentStateName,
            moveVxDpPerSec = currentSpec.moveVx,
            petWidthPx = params.width,
            petHeightPx = params.height,
            bounds = bounds,
            density = density,
        )

        applyPosition(physics.posX, physics.posY)

        if (hadHearts || physics.hearts.isNotEmpty()) {
            petView?.updateHearts(physics.hearts)
        }

        for (event in events) {
            when (event) {
                is PhysicsEvent.ReverseWalk -> {
                    val remainingMs = autonomousEndElapsedMs - SystemClock.elapsedRealtime()
                    val remainingSec = if (remainingMs > 500L) remainingMs / 1000f else 4.0f
                    setState(event.nextState, autonomousDurationSec = remainingSec)
                }

                is PhysicsEvent.Landed -> {
                    persistPosition()
                    if (scheduler.shouldSulkAfterFall(event.dropDistanceDp)) {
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

        syncMotionLoop()
    }

    private fun pat() {
        petState = petState.pat()
        repository.saveState(petState)
        val params = petParams
        if (params != null) {
            physics.spawnHearts(params.width, params.height, density, count = 3)
        }
        setState("patpat", bubbleText = scheduler.pickLine("pat"))
        refreshNotification()
    }

    private fun feed(snackType: String) {
        val (amount, lineKey) = if (snackType == "treat") {
            26 to "feed_treat"
        } else {
            18 to "feed_fish"
        }
        petState = petState.feed(amount)
        repository.saveState(petState)
        val params = petParams
        if (params != null) {
            physics.spawnHearts(params.width, params.height, density, count = 2)
        }
        setState("feed", bubbleText = scheduler.pickLine(lineKey))
        refreshNotification()
    }

    private fun triggerEasterEgg(stateName: String?) {
        val (chosen, line) = if (stateName != null) {
            stateName to scheduler.pickLine(stateName)
        } else {
            scheduler.chooseEasterEgg()
        }
        setState(
            stateName = chosen,
            bubbleText = line,
            autonomousDurationSec = scheduler.randomDuration(9.0f, 14.0f),
        )
    }

    private fun triggerPose(stateKey: String) {
        when (stateKey) {
            "easter_pillow", "easter_sploot", "easter_belly" -> triggerEasterEgg(stateKey)
            "sulk" -> setState("sulk", autoReturnSec = 3.0f, bubbleText = scheduler.pickLine("sulk"))
            else -> setState(stateKey)
        }
    }

    private fun setScale(newScale: Float) {
        val clamped = newScale.coerceIn(0.4f, 1.6f)
        if (abs(clamped - config.scale) < 0.005f) return
        val view = petView ?: return
        val params = petParams ?: return

        val oldBottomCenterX = params.x + params.width * 0.5f
        val oldBottomY = params.y + params.height

        config = config.copy(scale = clamped).clamped()
        val (newW, newH) = targetPetSizePx(config.scale)
        val bounds = computeScreenBounds()
        val (cx, cy) = bounds.clampPosition(
            x = (oldBottomCenterX - newW * 0.5f).roundToInt(),
            y = oldBottomY - newH,
            petWidthPx = newW,
            petHeightPx = newH,
        )
        params.width = newW
        params.height = newH
        params.x = cx
        params.y = cy
        physics.setPosition(cx.toFloat(), cy.toFloat())
        if (overlayAttached) {
            try {
                windowManager.updateViewLayout(view, params)
            } catch (_: Exception) {
            }
        }
        renderCurrentFrame()
        persistPosition()
        publishSnapshot()
    }

    private fun setBubbleEnabled(enabled: Boolean) {
        config = config.copy(bubbleEnabled = enabled).clamped()
        repository.saveConfig(config)
        if (!enabled) {
            bubbleController?.hide()
        }
        publishSnapshot()
    }

    private fun setWaterReminder(enabled: Boolean) {
        config = config.copy(waterReminderEnabled = enabled).clamped()
        repository.saveConfig(config)
        companionTools.setWaterReminder(enabled)
    }

    private fun recallToCorner(announce: Boolean) {
        val params = petParams ?: return
        val bounds = computeScreenBounds()
        val cornerX = bounds.right - params.width - (18f * density).roundToInt()
        val cornerY = bounds.groundYFor(params.height)
        val (cx, cy) = bounds.clampPosition(cornerX, cornerY, params.width, params.height)
        isDragging = false
        applyPosition(cx.toFloat(), cy.toFloat())
        setState("stand", bubbleText = if (announce) scheduler.pickLine("recall") else null)
        persistPosition()
    }

    private fun maybeShowBubble(message: String, force: Boolean = false, durationMs: Long = 3200L) {
        if (!force && !config.bubbleEnabled) return
        val params = petParams ?: return
        bubbleController?.show(
            message = message,
            petX = params.x,
            petY = params.y,
            petWidth = params.width,
            bounds = computeScreenBounds(),
            durationMs = durationMs,
        )
    }

    private fun handleReminder(title: String, message: String) {
        maybeShowBubble(message, force = true, durationMs = 4800L)
        postReminderNotification(title, message)
    }

    private fun persistPosition() {
        val params = petParams
        if (params != null) {
            config = config.copy(lastPosX = params.x, lastPosY = params.y).clamped()
        }
        repository.saveConfig(config)
    }

    private fun publishSnapshot() {
        val label = if (::currentSpec.isInitialized) currentSpec.label else "发呆"
        val pomoPhase = if (::companionTools.isInitialized) companionTools.pomodoroPhase else PomodoroPhase.IDLE
        val pomoRem = if (::companionTools.isInitialized) companionTools.remainingPomodoroMinutes() else 0
        val water = if (::companionTools.isInitialized) companionTools.waterEnabled else config.waterReminderEnabled
        PetRuntimeBus.publish(
            PetRuntimeSnapshot(
                running = overlayAttached,
                currentState = currentStateName,
                currentStateLabel = label,
                petState = petState,
                config = config,
                pomodoroPhase = pomoPhase,
                pomodoroRemainingMin = pomoRem,
                waterEnabled = water,
            ),
        )
    }

    // ---- PetOverlayView.GestureListener ----

    override fun onSingleTap() {
        pat()
    }

    override fun onDoubleTap() {
        triggerEasterEgg(null)
    }

    override fun onLongPress() {
        quickMenuOverlay?.show(PetRuntimeBus.snapshot)
    }

    override fun onDragStart(rawX: Float, rawY: Float) {
        val view = petView ?: return
        isDragging = true
        val (ax, ay) = view.computeDragAnchorOffset()
        dragAnchorX = ax
        dragAnchorY = ay
        val bubble = if (scheduler.shouldShowDragBubble()) scheduler.pickLine("drag") else null
        setState("drag", bubbleText = bubble)
        applyPosition(rawX - dragAnchorX, rawY - dragAnchorY)
    }

    override fun onDragMove(rawX: Float, rawY: Float) {
        if (!isDragging) return
        applyPosition(rawX - dragAnchorX, rawY - dragAnchorY)
    }

    override fun onDragEnd() {
        if (!isDragging) return
        isDragging = false
        physics.startFall()
        setState("fall")
    }

    // ---- QuickMenuOverlay.Callbacks ----

    override fun onFeed(snackType: String) = feed(snackType)

    override fun onSelectPose(stateKey: String) = triggerPose(stateKey)

    override fun onTogglePomodoro() = companionTools.togglePomodoro()

    override fun onToggleWaterReminder() = setWaterReminder(!companionTools.waterEnabled)

    override fun onSelectScale(scale: Float) = setScale(scale)

    override fun onRecallCorner() = recallToCorner(announce = true)

    override fun onOpenSettings() {
        val intent = Intent(this, MainActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        }
        startActivity(intent)
    }

    override fun onHidePet() = stopSelf()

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

        val feedIntent = PendingIntent.getService(
            this,
            101,
            Intent(this, PetOverlayService::class.java).apply {
                action = ACTION_FEED
                putExtra(EXTRA_SNACK_TYPE, "fish")
            },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val recallIntent = PendingIntent.getService(
            this,
            102,
            Intent(this, PetOverlayService::class.java).apply { action = ACTION_RECALL_CORNER },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

        val stopIntent = PendingIntent.getService(
            this,
            103,
            Intent(this, PetOverlayService::class.java).apply { action = ACTION_STOP },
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

        return NotificationCompat.Builder(this, CHANNEL_SERVICE)
            .setSmallIcon(R.drawable.ic_pet_notification)
            .setContentTitle("小咪正在桌面陪你$pomoSuffix")
            .setContentText("心情 ${petState.mood} | 饱食 ${petState.hunger} | 亲密 ${petState.affection}")
            .setOngoing(true)
            .setSilent(true)
            .setContentIntent(openAppIntent)
            .addAction(0, "喂小鱼干", feedIntent)
            .addAction(0, "召回", recallIntent)
            .addAction(0, "收起", stopIntent)
            .build()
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
        private const val BASE_PET_DP = 160f
        private const val MOTION_INTERVAL_MS = 20L
        private const val DECAY_INTERVAL_MS = 5 * 60 * 1000L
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
        const val ACTION_SET_BUBBLE_ENABLED = "com.xiaomi.desktoppet.action.SET_BUBBLE_ENABLED"
        const val ACTION_TOGGLE_POMODORO = "com.xiaomi.desktoppet.action.TOGGLE_POMODORO"
        const val ACTION_SET_WATER_REMINDER = "com.xiaomi.desktoppet.action.SET_WATER_REMINDER"
        const val ACTION_RECALL_CORNER = "com.xiaomi.desktoppet.action.RECALL_CORNER"

        const val EXTRA_SNACK_TYPE = "snack_type"
        const val EXTRA_POSE = "pose"
        const val EXTRA_SCALE = "scale"
        const val EXTRA_ENABLED = "enabled"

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
