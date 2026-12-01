package com.xiaomi.desktoppet.data

import android.content.Context
import com.xiaomi.desktoppet.model.PetConfig
import com.xiaomi.desktoppet.model.PetState

class PetPreferencesRepository(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    fun loadState(): PetState = PetState.fromJson(prefs.getString(KEY_STATE_JSON, null))

    fun saveState(state: PetState) {
        prefs.edit().putString(KEY_STATE_JSON, state.clamped().toJson()).apply()
    }

    fun loadConfig(): PetConfig {
        val hasPos = prefs.getBoolean(KEY_HAS_LAST_POS, false)
        return PetConfig(
            scale = prefs.getFloat(KEY_SCALE, 0.72f),
            bubbleEnabled = prefs.getBoolean(KEY_BUBBLE_ENABLED, false),
            lastPosX = if (hasPos) prefs.getInt(KEY_LAST_POS_X, 0) else null,
            lastPosY = if (hasPos) prefs.getInt(KEY_LAST_POS_Y, 0) else null,
            waterIntervalMin = prefs.getInt(KEY_WATER_INTERVAL_MIN, 45),
            pomodoroWorkMin = prefs.getInt(KEY_POMODORO_WORK_MIN, 25),
            pomodoroBreakMin = prefs.getInt(KEY_POMODORO_BREAK_MIN, 5),
            waterReminderEnabled = prefs.getBoolean(KEY_WATER_ENABLED, false),
        ).clamped()
    }

    fun saveConfig(config: PetConfig) {
        val safe = config.clamped()
        val editor = prefs.edit()
            .putFloat(KEY_SCALE, safe.scale)
            .putBoolean(KEY_BUBBLE_ENABLED, safe.bubbleEnabled)
            .putInt(KEY_WATER_INTERVAL_MIN, safe.waterIntervalMin)
            .putInt(KEY_POMODORO_WORK_MIN, safe.pomodoroWorkMin)
            .putInt(KEY_POMODORO_BREAK_MIN, safe.pomodoroBreakMin)
            .putBoolean(KEY_WATER_ENABLED, safe.waterReminderEnabled)

        if (safe.lastPosX != null && safe.lastPosY != null) {
            editor
                .putBoolean(KEY_HAS_LAST_POS, true)
                .putInt(KEY_LAST_POS_X, safe.lastPosX)
                .putInt(KEY_LAST_POS_Y, safe.lastPosY)
        } else {
            editor.putBoolean(KEY_HAS_LAST_POS, false)
        }
        editor.apply()
    }

    companion object {
        private const val PREFS_NAME = "xiaomi_pet_prefs"
        private const val KEY_STATE_JSON = "pet_state_json"
        private const val KEY_SCALE = "scale"
        private const val KEY_BUBBLE_ENABLED = "bubble_enabled"
        private const val KEY_HAS_LAST_POS = "has_last_pos"
        private const val KEY_LAST_POS_X = "last_pos_x"
        private const val KEY_LAST_POS_Y = "last_pos_y"
        private const val KEY_WATER_INTERVAL_MIN = "water_interval_min"
        private const val KEY_POMODORO_WORK_MIN = "pomodoro_work_min"
        private const val KEY_POMODORO_BREAK_MIN = "pomodoro_break_min"
        private const val KEY_WATER_ENABLED = "water_enabled"
    }
}
