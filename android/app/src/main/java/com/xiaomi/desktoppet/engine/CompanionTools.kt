package com.xiaomi.desktoppet.engine

import android.os.Handler
import android.os.Looper
import android.os.SystemClock

enum class PomodoroPhase {
    IDLE,
    WORK,
    BREAK,
}

class CompanionTools(
    private val scheduler: BehaviorScheduler,
    var workMin: Int = 25,
    var breakMin: Int = 5,
    var waterIntervalMin: Int = 45,
    private val onReminder: (title: String, message: String) -> Unit,
    private val onStatusChanged: () -> Unit,
) {
    private val handler = Handler(Looper.getMainLooper())

    var pomodoroPhase: PomodoroPhase = PomodoroPhase.IDLE
        private set

    var waterEnabled: Boolean = false
        private set

    private var pomodoroEndElapsedMs: Long = 0L

    private val pomodoroRunnable: Runnable = object : Runnable {
        override fun run() {
            when (pomodoroPhase) {
                PomodoroPhase.WORK -> {
                    pomodoroPhase = PomodoroPhase.BREAK
                    val breakMs = breakMin.coerceAtLeast(1) * 60_000L
                    pomodoroEndElapsedMs = SystemClock.elapsedRealtime() + breakMs
                    handler.postDelayed(this, breakMs)
                    onStatusChanged()
                    onReminder("专注结束", scheduler.pickLine("pomodoro_work_done"))
                }

                PomodoroPhase.BREAK -> {
                    pomodoroPhase = PomodoroPhase.IDLE
                    pomodoroEndElapsedMs = 0L
                    onStatusChanged()
                    onReminder("休息结束", scheduler.pickLine("pomodoro_break_done"))
                }

                PomodoroPhase.IDLE -> Unit
            }
        }
    }

    private val waterRunnable = object : Runnable {
        override fun run() {
            if (!waterEnabled) return
            onReminder("喝水提醒", scheduler.pickLine("water_reminder"))
            val intervalMs = waterIntervalMin.coerceAtLeast(1) * 60_000L
            handler.postDelayed(this, intervalMs)
        }
    }

    val pomodoroActive: Boolean
        get() = pomodoroPhase != PomodoroPhase.IDLE

    fun remainingPomodoroMinutes(): Int {
        if (!pomodoroActive) return 0
        val remMs = (pomodoroEndElapsedMs - SystemClock.elapsedRealtime()).coerceAtLeast(0L)
        return ((remMs + 59_999L) / 60_000L).toInt().coerceAtLeast(1)
    }

    fun startPomodoro() {
        handler.removeCallbacks(pomodoroRunnable)
        val workMs = workMin.coerceAtLeast(1) * 60_000L
        pomodoroPhase = PomodoroPhase.WORK
        pomodoroEndElapsedMs = SystemClock.elapsedRealtime() + workMs
        handler.postDelayed(pomodoroRunnable, workMs)
        onStatusChanged()
        onReminder("番茄钟开始", scheduler.pickLine("pomodoro_start"))
    }

    fun cancelPomodoro() {
        handler.removeCallbacks(pomodoroRunnable)
        if (pomodoroPhase != PomodoroPhase.IDLE) {
            pomodoroPhase = PomodoroPhase.IDLE
            pomodoroEndElapsedMs = 0L
            onStatusChanged()
        }
    }

    fun togglePomodoro() {
        if (pomodoroActive) cancelPomodoro() else startPomodoro()
    }

    fun setWaterReminder(enabled: Boolean) {
        waterEnabled = enabled
        handler.removeCallbacks(waterRunnable)
        if (enabled) {
            val intervalMs = waterIntervalMin.coerceAtLeast(1) * 60_000L
            handler.postDelayed(waterRunnable, intervalMs)
        }
        onStatusChanged()
    }

    fun stopAll() {
        handler.removeCallbacks(pomodoroRunnable)
        handler.removeCallbacks(waterRunnable)
        pomodoroPhase = PomodoroPhase.IDLE
        pomodoroEndElapsedMs = 0L
        waterEnabled = false
    }
}
