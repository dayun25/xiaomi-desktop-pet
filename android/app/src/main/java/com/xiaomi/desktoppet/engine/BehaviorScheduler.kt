package com.xiaomi.desktoppet.engine

import com.xiaomi.desktoppet.model.PetManifest
import com.xiaomi.desktoppet.model.PetState
import kotlin.random.Random

data class BehaviorDecision(
    val nextState: String,
    val durationSec: Float,
    val bubbleText: String? = null,
    val targetX: Float? = null,
    val extendCurrent: Boolean = false,
)

class BehaviorScheduler(
    availableStates: Collection<String>? = null,
    private val rng: Random = Random.Default,
    petName: String = PetManifest.DEFAULT_PET_NAME,
) {
    private val available: Set<String>? = availableStates?.toSet()
    val petName: String = petName.trim().ifEmpty { PetManifest.DEFAULT_PET_NAME }

    private fun isAvailable(stateName: String): Boolean =
        available == null || available.contains(stateName)

    fun pickLine(category: String): String {
        val lines = BUBBLE_LINES[category] ?: BUBBLE_LINES.getValue("pat")
        val chosen = lines[rng.nextInt(lines.size)]
        return if (petName != PetManifest.DEFAULT_PET_NAME) {
            chosen.replace(PetManifest.DEFAULT_PET_NAME, petName)
        } else {
            chosen
        }
    }

    fun chooseEasterEgg(): Pair<String, String> {
        val candidates = PetManifest.EASTER_STATE_NAMES.filter { isAvailable(it) }
        if (candidates.isEmpty()) {
            val fallback = if (isAvailable("sleep")) "sleep" else "stand"
            return fallback to pickLine("easter_pillow")
        }
        val chosen = candidates[rng.nextInt(candidates.size)]
        return chosen to pickLine(chosen)
    }

    fun randomDuration(minSec: Float, maxSec: Float): Float {
        if (maxSec <= minSec) return minSec
        return minSec + rng.nextFloat() * (maxSec - minSec)
    }

    fun durationForState(stateName: String): Float = when {
        stateName == "stand" -> randomDuration(STAND_MIN_SEC, STAND_MAX_SEC)
        stateName == "walk_left" || stateName == "walk_right" -> randomDuration(WALK_MIN_SEC, WALK_MAX_SEC)
        stateName in PetManifest.EASTER_STATE_NAMES -> randomDuration(REST_MIN_SEC, REST_MAX_SEC)
        stateName == "sleep" -> randomDuration(SLEEP_MIN_SEC, SLEEP_MAX_SEC)
        stateName == "sulk" -> randomDuration(SULK_MIN_SEC, SULK_MAX_SEC)
        else -> randomDuration(STAND_MIN_SEC, STAND_MAX_SEC)
    }

    fun candidateWeights(
        currentState: String,
        petState: PetState,
        currentX: Float? = null,
        petWidthPx: Float? = null,
        minX: Float? = null,
        maxX: Float? = null,
        dayPeriod: DayPeriod = ContextAwarenessEngine.classifyDayPeriod(),
        lowBattery: Boolean = false,
    ): LinkedHashMap<String, Float> {
        val isHungry = petState.hunger < HUNGRY_THRESHOLD
        val isHappy = petState.mood >= HAPPY_THRESHOLD
        val weights = LinkedHashMap<String, Float>()

        when {
            currentState == "stand" -> {
                if (isHungry) {
                    weights["stand"] = 0.42f
                    weights["sleep"] = 0.28f
                    weights["easter_sploot"] = 0.14f
                    weights["easter_pillow"] = 0.05f
                    weights["easter_belly"] = 0.01f
                    weights["walk_left"] = 0.05f
                    weights["walk_right"] = 0.05f
                } else if (isHappy) {
                    weights["stand"] = 0.20f
                    weights["walk_left"] = 0.23f
                    weights["walk_right"] = 0.23f
                    weights["easter_sploot"] = 0.11f
                    weights["easter_belly"] = 0.10f
                    weights["easter_pillow"] = 0.05f
                    weights["sleep"] = 0.08f
                } else {
                    weights["stand"] = 0.30f
                    weights["walk_left"] = 0.18f
                    weights["walk_right"] = 0.18f
                    weights["easter_sploot"] = 0.13f
                    weights["easter_belly"] = 0.04f
                    weights["easter_pillow"] = 0.05f
                    weights["sleep"] = 0.12f
                }

                // Filter out walks when there is no room in that direction.
                if (currentX != null && petWidthPx != null && minX != null && maxX != null) {
                    val minStride = maxOf(24f, petWidthPx * 0.25f)
                    val leftSpace = (currentX - minX).coerceAtLeast(0f)
                    val rightSpace = ((maxX - petWidthPx) - currentX).coerceAtLeast(0f)
                    if (leftSpace < minStride) {
                        weights.remove("walk_left")
                    }
                    if (rightSpace < minStride) {
                        weights.remove("walk_right")
                    }
                }
            }

            currentState == "walk_left" || currentState == "walk_right" -> {
                // Stop and sit or rest cleanly instead of bouncing straight back.
                if (isHungry) {
                    weights["stand"] = 0.68f
                    weights["easter_sploot"] = 0.26f
                    weights["easter_pillow"] = 0.05f
                    weights["easter_belly"] = 0.01f
                } else if (isHappy) {
                    weights["stand"] = 0.54f
                    weights["easter_sploot"] = 0.25f
                    weights["easter_belly"] = 0.13f
                    weights["easter_pillow"] = 0.08f
                } else {
                    weights["stand"] = 0.62f
                    weights["easter_sploot"] = 0.28f
                    weights["easter_pillow"] = 0.06f
                    weights["easter_belly"] = 0.04f
                }
            }

            currentState in PetManifest.EASTER_STATE_NAMES -> {
                // Keep a single rest pose in one rest session, transition directly to sleep, or sit up.
                if (isHungry) {
                    weights[currentState] = 0.30f
                    weights["sleep"] = 0.48f
                    weights["stand"] = 0.22f
                } else if (isHappy) {
                    weights[currentState] = 0.38f
                    weights["sleep"] = 0.26f
                    weights["stand"] = 0.36f
                } else {
                    weights[currentState] = 0.34f
                    weights["sleep"] = 0.38f
                    weights["stand"] = 0.28f
                }
            }

            currentState == "sleep" -> {
                // Keep sleeping or wake naturally to stand.
                if (isHungry) {
                    weights["sleep"] = 0.58f
                    weights["stand"] = 0.42f
                } else if (isHappy) {
                    weights["sleep"] = 0.35f
                    weights["stand"] = 0.65f
                } else {
                    weights["sleep"] = 0.45f
                    weights["stand"] = 0.55f
                }
            }

            else -> {
                weights["stand"] = 1.0f
            }
        }

        if (lowBattery && currentState == "stand" && isAvailable("sulk") && !weights.containsKey("sulk")) {
            weights["sulk"] = 0.12f
        }

        val contextAdjusted = ContextAwarenessEngine.adjustBehaviorWeights(weights, dayPeriod)
        if (lowBattery) {
            for ((state, weight) in contextAdjusted.entries) {
                val multiplier = when (state) {
                    "sleep" -> 1.8f
                    "sulk" -> 1.5f
                    "walk_left", "walk_right", "walk" -> 0.5f
                    "beg" -> 0.6f
                    else -> 1.0f
                }
                contextAdjusted[state] = weight * multiplier
            }
        }

        // Keep only available states; if rest pose is missing, preserve existing rest fallback.
        val filtered = LinkedHashMap<String, Float>()
        for ((state, weight) in contextAdjusted) {
            if (weight > 0f && isAvailable(state)) {
                filtered[state] = weight
            }
        }
        if (filtered.isEmpty()) {
            val fallback = when {
                isAvailable("stand") -> "stand"
                isAvailable("sleep") -> "sleep"
                else -> available?.firstOrNull() ?: "stand"
            }
            filtered[fallback] = 1.0f
        }
        return filtered
    }

    fun nextDecision(
        currentState: String,
        petState: PetState,
        currentX: Float? = null,
        petWidthPx: Float? = null,
        minX: Float? = null,
        maxX: Float? = null,
        walkSpeedPxPerSec: Float? = null,
        dayPeriod: DayPeriod = ContextAwarenessEngine.classifyDayPeriod(),
        lowBattery: Boolean = false,
    ): BehaviorDecision {
        val isHungry = petState.hunger < HUNGRY_THRESHOLD
        val candidates = candidateWeights(
            currentState = currentState,
            petState = petState,
            currentX = currentX,
            petWidthPx = petWidthPx,
            minX = minX,
            maxX = maxX,
            dayPeriod = dayPeriod,
            lowBattery = lowBattery,
        )

        val totalWeight = candidates.values.sum().coerceAtLeast(0.0001f)
        var cursor = rng.nextFloat() * totalWeight
        var chosen = candidates.keys.last()
        for ((state, weight) in candidates) {
            cursor -= weight
            if (cursor <= 0f) {
                chosen = state
                break
            }
        }

        val duration = durationForState(chosen)
        val extendCurrent = chosen == currentState &&
            (chosen == "stand" || chosen == "sleep" || chosen in PetManifest.EASTER_STATE_NAMES)

        val targetX = if (
            (chosen == "walk_left" || chosen == "walk_right") &&
            currentX != null &&
            petWidthPx != null &&
            minX != null &&
            maxX != null
        ) {
            computeReachableWalkTarget(
                directionState = chosen,
                currentX = currentX,
                petWidthPx = petWidthPx,
                minX = minX,
                maxX = maxX,
                durationSec = duration,
                walkSpeedPxPerSec = walkSpeedPxPerSec ?: maxOf(45f, petWidthPx * 0.45f),
            )
        } else {
            null
        }

        val bubble = when {
            isHungry && !extendCurrent && (chosen == "sleep" || chosen == "stand") && rng.nextFloat() < 0.35f ->
                pickLine("hungry")
            !extendCurrent && chosen in PetManifest.EASTER_STATE_NAMES && rng.nextFloat() < 0.35f ->
                pickLine(chosen)
            else -> null
        }

        return BehaviorDecision(
            nextState = chosen,
            durationSec = duration,
            bubbleText = bubble,
            targetX = targetX,
            extendCurrent = extendCurrent,
        )
    }

    fun nextDecision(currentState: String, petState: PetState): BehaviorDecision =
        nextDecision(
            currentState = currentState,
            petState = petState,
            currentX = null,
            petWidthPx = null,
            minX = null,
            maxX = null,
            walkSpeedPxPerSec = null,
        )

    private fun computeReachableWalkTarget(
        directionState: String,
        currentX: Float,
        petWidthPx: Float,
        minX: Float,
        maxX: Float,
        durationSec: Float,
        walkSpeedPxPerSec: Float,
    ): Float {
        val rightLimit = maxOf(minX, maxX - petWidthPx)
        val clampedStart = currentX.coerceIn(minX, rightLimit)
        val speed = walkSpeedPxPerSec.coerceAtLeast(10f)
        val maxReachable = (speed * durationSec).coerceAtLeast(24f)
        val minStride = maxOf(24f, petWidthPx * 0.25f)

        return if (directionState == "walk_left") {
            val space = (clampedStart - minX).coerceAtLeast(0f)
            val maxDist = minOf(space, maxReachable)
            val minDist = minOf(maxDist, minStride)
            val dist = randomDuration(minDist, maxDist)
            (clampedStart - dist).coerceIn(minX, rightLimit)
        } else {
            val space = (rightLimit - clampedStart).coerceAtLeast(0f)
            val maxDist = minOf(space, maxReachable)
            val minDist = minOf(maxDist, minStride)
            val dist = randomDuration(minDist, maxDist)
            (clampedStart + dist).coerceIn(minX, rightLimit)
        }
    }

    fun shouldSulkAfterFall(dropDistanceDp: Float): Boolean {
        if (dropDistanceDp <= HIGH_FALL_THRESHOLD_DP) return false
        return rng.nextFloat() < HIGH_FALL_SULK_PROBABILITY
    }

    fun shouldShowDragBubble(): Boolean = rng.nextFloat() < 0.45f

    companion object {
        const val HUNGRY_THRESHOLD = 35
        const val HAPPY_THRESHOLD = 80

        const val STAND_MIN_SEC = 90.0f
        const val STAND_MAX_SEC = 210.0f
        const val WALK_MIN_SEC = 8.0f
        const val WALK_MAX_SEC = 20.0f
        const val REST_MIN_SEC = 120.0f
        const val REST_MAX_SEC = 300.0f
        const val SLEEP_MIN_SEC = 180.0f
        const val SLEEP_MAX_SEC = 420.0f
        const val SULK_MIN_SEC = 4.0f
        const val SULK_MAX_SEC = 8.0f

        const val HIGH_FALL_THRESHOLD_DP = 260.0f
        const val HIGH_FALL_SULK_PROBABILITY = 0.30f

        fun resolveWalkBoundary(
            state: String,
            x: Float,
            width: Int,
            minX: Int,
            maxX: Int,
            stopAtBoundary: Boolean = true,
        ): Pair<String, Float> {
            val leftLimit = minX.toFloat()
            val rightLimit = maxOf(minX, maxX - width).toFloat()

            if (state == "walk_left" && x <= leftLimit) {
                return (if (stopAtBoundary) "stand" else "walk_right") to leftLimit
            }
            if (state == "walk_right" && x >= rightLimit) {
                return (if (stopAtBoundary) "stand" else "walk_left") to rightLimit
            }
            return state to x.coerceIn(leftLimit, rightLimit)
        }

        val BUBBLE_LINES: Map<String, List<String>> = mapOf(
            "pat" to listOf(
                "呼噜噜~ 好舒服呀",
                "蹭蹭你的手心~",
                "小咪最喜欢被顺毛啦",
                "再多摸两下嘛~",
                "眯起眼睛享受中…",
            ),
            "feed_fish" to listOf(
                "小鱼干！咔嚓咔嚓~",
                "真香呀，小咪干饭时间！",
                "谢谢投喂小鱼干~",
            ),
            "feed_treat" to listOf(
                "是猫条！舔舔舔~",
                "小咪最爱的猫条到啦！",
                "好吃到尾巴都在晃~",
            ),
            "feed_cucumber" to listOf(
                "清脆黄瓜粒！咔滋咔滋~",
                "小咪嚼黄瓜粒好开心！",
                "脆脆甜甜的黄瓜粒真清爽~",
            ),
            "beg" to listOf(
                "喵呜？在吃什么好吃的，给小咪分一口嘛~",
                "守在旁边眼巴巴等着小零食…",
            ),
            "groom" to listOf(
                "舔舔小爪子，把自己洗得香喷喷~",
                "饭后认真理毛中…",
            ),
            "play_fight" to listOf(
                "接招！猫猫拳出击~",
                "来玩扑腾摔跤呀！",
            ),
            "feed" to listOf(
                "啊呜啊呜，吃饱饱~",
                "小咪开心干饭中~",
            ),
            "drag" to listOf(
                "诶诶？小咪浮起来了！",
                "轻一点拎人家嘛~",
                "要带小咪去哪儿呀？",
            ),
            "fall" to listOf(
                "安全着陆！猫猫体操满分~",
                "喵呜，四脚稳稳着地",
                "落地成功，抖抖毛~",
            ),
            "sulk" to listOf(
                "摔了一下，背过去不理你两秒钟…",
                "哼，小咪有点委屈，摸摸才好",
                "空降太高啦！我要生一会儿小脾气",
            ),
            "hungry" to listOf(
                "肚子咕噜噜响了…想吃小鱼干",
                "有点饿了，先趴着省点力气~",
                "悄悄瞄一眼小鱼干罐子…",
            ),
            "easter_sploot" to listOf(
                "地板凉凉的，大字趴最舒服~",
                "变成一块摊平的小咪地毯",
            ),
            "easter_belly" to listOf(
                "翻个肚皮，今天心情特别好~",
                "雪白肚皮只给最信任的人看哦",
            ),
            "easter_pillow" to listOf(
                "枕着樱桃小枕头眯一会儿~",
                "小枕头刚刚好托住下巴~",
            ),
            "pomodoro_start" to listOf(
                "番茄钟开始啦，小咪乖乖陪你专注~",
            ),
            "pomodoro_work_done" to listOf(
                "专注时间到啦！伸个懒腰，休息一会儿吧~",
            ),
            "pomodoro_break_done" to listOf(
                "休息结束啦，和小咪一起继续加油~",
            ),
            "water_reminder" to listOf(
                "坐好久啦，起来喝口温水吧~",
                "小咪提醒：吨吨喝水时间到！",
                "歇一歇眼睛，顺便喝杯水呀~",
            ),
            "recall" to listOf(
                "小咪回来啦，就在屏幕边陪你~",
            ),
        )
    }
}
