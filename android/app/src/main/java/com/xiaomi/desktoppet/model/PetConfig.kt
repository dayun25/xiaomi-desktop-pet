package com.xiaomi.desktoppet.model

data class PetConfig(
    val scale: Float = 0.72f,
    val bubbleEnabled: Boolean = false,
    val lastPosX: Int? = null,
    val lastPosY: Int? = null,
    val waterIntervalMin: Int = 45,
    val pomodoroWorkMin: Int = 25,
    val pomodoroBreakMin: Int = 5,
    val waterReminderEnabled: Boolean = false,
) {
    fun clamped(): PetConfig = copy(
        scale = scale.coerceIn(0.4f, 1.6f),
        waterIntervalMin = waterIntervalMin.coerceIn(1, 480),
        pomodoroWorkMin = pomodoroWorkMin.coerceIn(1, 180),
        pomodoroBreakMin = pomodoroBreakMin.coerceIn(1, 60),
    )

    companion object {
        val SUPPORTED_SCALES: List<Float> = listOf(0.5f, 0.72f, 0.9f, 1.1f)
    }
}
