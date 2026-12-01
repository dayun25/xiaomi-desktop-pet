package com.xiaomi.desktoppet.engine

import com.xiaomi.desktoppet.model.PetManifest
import com.xiaomi.desktoppet.model.PetState
import kotlin.random.Random

data class BehaviorDecision(
    val nextState: String,
    val durationSec: Float,
    val bubbleText: String? = null,
)

class BehaviorScheduler(
    availableStates: Collection<String>? = null,
    private val rng: Random = Random.Default,
) {
    private val available: Set<String>? = availableStates?.toSet()

    private fun isAvailable(stateName: String): Boolean =
        available == null || available.contains(stateName)

    fun pickLine(category: String): String {
        val lines = BUBBLE_LINES[category] ?: BUBBLE_LINES.getValue("pat")
        return lines[rng.nextInt(lines.size)]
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

    fun randomDuration(minSec: Float, maxSec: Float): Float =
        minSec + rng.nextFloat() * (maxSec - minSec)

    fun nextDecision(currentState: String, petState: PetState): BehaviorDecision {
        val isHungry = petState.hunger < 35
        val isHappy = petState.mood >= 80

        if (currentState != "stand") {
            val duration = randomDuration(4.0f, 8.0f)
            val bubble = if (isHungry && rng.nextFloat() < 0.35f) pickLine("hungry") else null
            return BehaviorDecision(
                nextState = "stand",
                durationSec = duration,
                bubbleText = bubble,
            )
        }

        val weights = linkedMapOf(
            "stand" to 0.22f,
            "walk_left" to 0.20f,
            "walk_right" to 0.20f,
            "sleep" to 0.16f,
            "easter_sploot" to 0.08f,
            "easter_belly" to 0.07f,
            "easter_pillow" to 0.07f,
        )

        if (isHungry) {
            weights["sleep"] = 0.52f
            weights["stand"] = 0.20f
            weights["walk_left"] = 0.07f
            weights["walk_right"] = 0.07f
            weights["easter_sploot"] = 0.05f
            weights["easter_belly"] = 0.03f
            weights["easter_pillow"] = 0.06f
        } else if (isHappy) {
            weights["easter_sploot"] = 0.17f
            weights["easter_belly"] = 0.17f
            weights["easter_pillow"] = 0.10f
            weights["stand"] = 0.16f
            weights["walk_left"] = 0.15f
            weights["walk_right"] = 0.15f
            weights["sleep"] = 0.10f
        }

        val filtered = weights.entries.filter { isAvailable(it.key) }
        if (filtered.isEmpty()) {
            return BehaviorDecision(nextState = "stand", durationSec = 5.0f)
        }

        val totalWeight = filtered.sumOf { it.value.toDouble() }.toFloat().coerceAtLeast(0.0001f)
        var cursor = rng.nextFloat() * totalWeight
        var chosen = filtered.last().key
        for ((state, weight) in filtered) {
            cursor -= weight
            if (cursor <= 0f) {
                chosen = state
                break
            }
        }

        val duration = when {
            chosen == "walk_left" || chosen == "walk_right" -> randomDuration(3.5f, 7.5f)
            chosen == "sleep" -> randomDuration(10.0f, 18.0f)
            chosen in PetManifest.EASTER_STATE_NAMES -> randomDuration(8.0f, 14.0f)
            else -> randomDuration(4.0f, 8.5f)
        }

        val bubble = when {
            isHungry && (chosen == "sleep" || chosen == "stand") && rng.nextFloat() < 0.45f ->
                pickLine("hungry")
            chosen in PetManifest.EASTER_STATE_NAMES && rng.nextFloat() < 0.45f ->
                pickLine(chosen)
            else -> null
        }

        return BehaviorDecision(
            nextState = chosen,
            durationSec = duration,
            bubbleText = bubble,
        )
    }

    fun shouldSulkAfterFall(dropDistanceDp: Float): Boolean {
        if (dropDistanceDp <= HIGH_FALL_THRESHOLD_DP) return false
        return rng.nextFloat() < HIGH_FALL_SULK_PROBABILITY
    }

    fun shouldShowDragBubble(): Boolean = rng.nextFloat() < 0.45f

    companion object {
        const val HIGH_FALL_THRESHOLD_DP = 260.0f
        const val HIGH_FALL_SULK_PROBABILITY = 0.30f

        fun resolveWalkBoundary(
            state: String,
            x: Float,
            width: Int,
            minX: Int,
            maxX: Int,
        ): Pair<String, Float> {
            val leftLimit = minX.toFloat()
            val rightLimit = maxOf(minX, maxX - width).toFloat()

            if (state == "walk_left" && x <= leftLimit) {
                return "walk_right" to leftLimit
            }
            if (state == "walk_right" && x >= rightLimit) {
                return "walk_left" to rightLimit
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
                "小咪回来啦，就在右下角陪你~",
            ),
        )
    }
}
