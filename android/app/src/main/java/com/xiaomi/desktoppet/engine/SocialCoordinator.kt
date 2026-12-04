package com.xiaomi.desktoppet.engine

import com.xiaomi.desktoppet.model.HideAnchor
import kotlin.math.abs
import kotlin.random.Random

data class CatSocialSnapshot(
    val petId: String,
    val visible: Boolean,
    val scalePercent: Int = 72,
    val state: String,
    val x: Float,
    val y: Float,
    val widthPx: Float,
    val heightPx: Float,
    val groundY: Float,
    val bodyLeftRatio: Float = 0.18f,
    val bodyRightRatio: Float = 0.82f,
    val isDragging: Boolean = false,
    val isHiddenAtEdge: Boolean = false,
    val isInGame: Boolean = false,
    val walkStartMs: Long? = null,
    val screenLeft: Float = 0f,
    val screenRight: Float = 1080f,
    val mood: Int = 70,
    val density: Float = 1.0f,
    val hideAnchor: HideAnchor? = null,
    val hideStage: HideStage = if (isHiddenAtEdge) HideStage.HIDDEN else HideStage.NONE,
    val availableStates: Set<String> = SocialCoordinator.DEFAULT_AVAILABLE_STATES,
) {
    val bodyLeftX: Float get() = x + widthPx * bodyLeftRatio
    val bodyRightX: Float get() = x + widthPx * bodyRightRatio
    val bodyCenterX: Float get() = (bodyLeftX + bodyRightX) * 0.5f
    val bodyWidthPx: Float get() = (bodyRightX - bodyLeftX).coerceAtLeast(widthPx * 0.4f)
    val headWidthPx: Float get() = (bodyWidthPx * 0.42f).coerceAtLeast(16f)

    val isEffectivelyVisible: Boolean get() = visible && scalePercent > 0

    val isOnScreenActive: Boolean
        get() = isEffectivelyVisible && !isDragging && !isHiddenAtEdge && !isInGame

    val isIdleForSocial: Boolean
        get() = isOnScreenActive && state !in SocialCoordinator.BUSY_SOCIAL_STATES

    val isNuzzleEligible: Boolean
        get() = isOnScreenActive && state in SocialCoordinator.NUZZLE_ELIGIBLE_STATES

    val isNapSleeper: Boolean
        get() = isOnScreenActive && state in SocialCoordinator.NAP_TRIGGER_STATES

    val isEdgeHiddenForPeekPlay: Boolean
        get() = isEffectivelyVisible &&
            !isDragging &&
            !isInGame &&
            isHiddenAtEdge &&
            hideStage == HideStage.HIDDEN &&
            hideAnchor != null
}

sealed interface SocialScene {
    data class FollowWalk(
        val leaderId: String,
        val followerId: String,
        val direction: Int, // -1 left, +1 right
        val startedAtMs: Long,
        val targetX: Float,
        val leaderStopped: Boolean = false,
    ) : SocialScene

    enum class SpectatePhase {
        APPROACHING,
        WATCHING,
    }

    data class FeedingSpectate(
        val fedPetId: String,
        val spectatorId: String,
        val stopX: Float,
        val phase: SpectatePhase,
        val watchEndMs: Long = 0L,
        val didStealLick: Boolean = false,
        val lickEndMs: Long = 0L,
    ) : SocialScene

    enum class NuzzlePhase {
        APPROACHING,
        NUZZLING,
    }

    data class Nuzzle(
        val approacherId: String,
        val partnerId: String,
        val stopX: Float,
        val phase: NuzzlePhase,
        val startedAtMs: Long,
        val nuzzleEndMs: Long = 0L,
    ) : SocialScene

    enum class GroupNapPhase {
        APPROACHING,
        NAPPING,
    }

    data class GroupNap(
        val sleeperId: String,
        val partnerId: String,
        val stopX: Float,
        val napPose: String,
        val phase: GroupNapPhase,
        val startedAtMs: Long,
        val napDurationMs: Long,
        val napEndMs: Long = 0L,
    ) : SocialScene

    data class Jealousy(
        val favoredId: String,
        val sulkerId: String,
        val startedAtMs: Long,
        val endsAtMs: Long,
    ) : SocialScene

    data class PlayChase(
        val runnerId: String,
        val chaserId: String,
        val direction: Int, // -1 left, +1 right
        val startedAtMs: Long,
        val sprintEndMs: Long,
    ) : SocialScene

    enum class PeekPlayPhase {
        APPROACHING,
        PEEKING,
    }

    data class PeekPlay(
        val hiddenPetId: String,
        val watcherId: String,
        val watchX: Float,
        val anchor: HideAnchor,
        val phase: PeekPlayPhase,
        val startedAtMs: Long,
        val recallAtMs: Long = 0L,
    ) : SocialScene

    enum class PlayFightPhase {
        APPROACHING,
        FIGHTING,
    }

    data class PlayFight(
        val approacherId: String,
        val partnerId: String,
        val stopX: Float,
        val phase: PlayFightPhase,
        val startedAtMs: Long,
        val fightEndMs: Long = 0L,
        val lastFrontSwapMs: Long = 0L,
        val approacherInFront: Boolean = true,
    ) : SocialScene

    data class DuoEaster(
        val sceneKey: String,
        val primaryId: String,
        val partnerId: String,
        val centerX: Float,
        val groundY: Float,
        val avgScale: Float,
        val startedAtMs: Long,
        val endsAtMs: Long,
    ) : SocialScene
}

sealed interface SocialCommand {
    data class WalkTo(
        val petId: String,
        val walkState: String,
        val targetX: Float,
        val speedFactor: Float = 1.0f,
    ) : SocialCommand

    data class StopAndPose(
        val petId: String,
        val poseState: String = "stand",
        val durationSec: Float? = null,
    ) : SocialCommand

    data class CancelSocial(
        val petId: String,
        val resumeAutonomous: Boolean = true,
    ) : SocialCommand

    data class SpawnHearts(
        val petId: String,
        val count: Int = 3,
    ) : SocialCommand

    data class PeekFromEdge(
        val petId: String,
    ) : SocialCommand

    data class RecallFromHide(
        val petId: String,
    ) : SocialCommand

    data class SetFacingFlip(
        val petId: String,
        val flipHorizontal: Boolean,
    ) : SocialCommand

    data class BringToFront(
        val petId: String,
    ) : SocialCommand

    data class StartDuoEaster(
        val sceneKey: String,
        val primaryId: String,
        val partnerId: String,
        val centerX: Float,
        val groundY: Float,
        val avgScale: Float,
        val durationSec: Float,
    ) : SocialCommand

    data class EndDuoEaster(
        val reason: String,
    ) : SocialCommand

    data class SpawnSparks(
        val petId: String,
        val count: Int = 3,
    ) : SocialCommand

    data class ShowSharedBowl(
        val centerX: Float,
        val groundY: Float,
        val avgScale: Float,
    ) : SocialCommand

    data object HideSharedBowl : SocialCommand
}

class SocialCoordinator(
    private val nowMs: () -> Long = { System.currentTimeMillis() },
    private val rng: Random = Random.Default,
    cooldownMinMs: Long = COOLDOWN_MIN_MS,
    cooldownMaxMs: Long = COOLDOWN_MAX_MS,
    private val feedStealLickChance: Float = FEED_STEAL_LICK_CHANCE,
    private var availableDuoScenes: Set<String> = emptySet(),
    private val duoEasterProbability: Float = DEFAULT_DUO_EASTER_PROBABILITY,
    private var duoMinScaleRatio: Float = DEFAULT_DUO_MIN_SCALE_RATIO,
    private var duoMaxScaleRatio: Float = DEFAULT_DUO_MAX_SCALE_RATIO,
    private val hourProvider: () -> Int = {
        java.util.Calendar.getInstance().get(java.util.Calendar.HOUR_OF_DAY)
    },
) {
    private val customCooldown: Boolean = cooldownMinMs != COOLDOWN_MIN_MS || cooldownMaxMs != COOLDOWN_MAX_MS
    private val effectiveCooldownMinMs: Long = cooldownMinMs.coerceAtLeast(0L)
    private val effectiveCooldownMaxMs: Long = cooldownMaxMs.coerceAtLeast(effectiveCooldownMinMs)

    fun isLateNight(): Boolean {
        val h = ((hourProvider() % 24) + 24) % 24
        return h >= 23 || h < 6
    }

    fun armInitialQuietPeriod(baseNowMs: Long = nowMs()) {
        val span = (INITIAL_QUIET_MAX_MS - INITIAL_QUIET_MIN_MS).coerceAtLeast(0L)
        val jitter = if (span == 0L) 0L else rng.nextLong(span + 1L)
        cooldownUntilMs = maxOf(cooldownUntilMs, baseNowMs + INITIAL_QUIET_MIN_MS + jitter)
    }

    var activeScene: SocialScene? = null
        private set

    var cooldownUntilMs: Long = 0L
        private set

    private var lastScanMs: Long = Long.MIN_VALUE
    private val patHistory = LinkedHashMap<String, ArrayDeque<Long>>()

    fun configureDuoAssets(
        sceneKeys: Set<String>,
        minScaleRatio: Float = DEFAULT_DUO_MIN_SCALE_RATIO,
        maxScaleRatio: Float = DEFAULT_DUO_MAX_SCALE_RATIO,
    ) {
        availableDuoScenes = sceneKeys
        duoMinScaleRatio = minOf(minScaleRatio, maxScaleRatio).coerceAtLeast(0.01f)
        duoMaxScaleRatio = maxOf(minScaleRatio, maxScaleRatio).coerceAtLeast(duoMinScaleRatio)
    }

    fun isParticipant(petId: String): Boolean = when (val scene = activeScene) {
        is SocialScene.FollowWalk -> scene.leaderId == petId || scene.followerId == petId
        is SocialScene.FeedingSpectate -> scene.fedPetId == petId || scene.spectatorId == petId
        is SocialScene.Nuzzle -> scene.approacherId == petId || scene.partnerId == petId
        is SocialScene.GroupNap -> scene.sleeperId == petId || scene.partnerId == petId
        is SocialScene.Jealousy -> scene.favoredId == petId || scene.sulkerId == petId
        is SocialScene.PlayChase -> scene.runnerId == petId || scene.chaserId == petId
        is SocialScene.PeekPlay -> scene.hiddenPetId == petId || scene.watcherId == petId
        is SocialScene.PlayFight -> scene.approacherId == petId || scene.partnerId == petId
        is SocialScene.DuoEaster -> scene.primaryId == petId || scene.partnerId == petId
        null -> false
    }

    fun isControlledFollower(petId: String): Boolean = when (val scene = activeScene) {
        is SocialScene.FollowWalk -> scene.followerId == petId
        is SocialScene.FeedingSpectate -> scene.spectatorId == petId
        is SocialScene.Nuzzle -> scene.approacherId == petId || scene.partnerId == petId
        is SocialScene.GroupNap -> scene.partnerId == petId
        is SocialScene.Jealousy -> scene.sulkerId == petId
        is SocialScene.PlayChase -> scene.runnerId == petId || scene.chaserId == petId
        is SocialScene.PeekPlay -> scene.watcherId == petId
        is SocialScene.PlayFight -> scene.approacherId == petId || scene.partnerId == petId
        is SocialScene.DuoEaster -> scene.primaryId == petId || scene.partnerId == petId
        null -> false
    }

    fun cancelAll(
        applyCooldown: Boolean = false,
        endReason: String = "cancelled",
    ): List<SocialCommand> {
        val scene = activeScene ?: return emptyList()
        activeScene = null
        if (applyCooldown) {
            scheduleCooldown()
        }
        return when (scene) {
            is SocialScene.FollowWalk -> listOf(
                SocialCommand.SetFacingFlip(scene.leaderId, false),
                SocialCommand.SetFacingFlip(scene.followerId, false),
                SocialCommand.CancelSocial(scene.followerId, resumeAutonomous = true),
            )
            is SocialScene.FeedingSpectate -> listOf(
                SocialCommand.HideSharedBowl,
                SocialCommand.SetFacingFlip(scene.fedPetId, false),
                SocialCommand.SetFacingFlip(scene.spectatorId, false),
                SocialCommand.CancelSocial(scene.spectatorId, resumeAutonomous = true),
            )
            is SocialScene.Nuzzle -> listOf(
                SocialCommand.SetFacingFlip(scene.approacherId, false),
                SocialCommand.SetFacingFlip(scene.partnerId, false),
                SocialCommand.CancelSocial(scene.approacherId, resumeAutonomous = true),
                SocialCommand.CancelSocial(scene.partnerId, resumeAutonomous = true),
            )
            is SocialScene.GroupNap -> listOf(
                SocialCommand.SetFacingFlip(scene.sleeperId, false),
                SocialCommand.SetFacingFlip(scene.partnerId, false),
                SocialCommand.CancelSocial(scene.partnerId, resumeAutonomous = true),
            )
            is SocialScene.Jealousy -> listOf(
                SocialCommand.SetFacingFlip(scene.favoredId, false),
                SocialCommand.SetFacingFlip(scene.sulkerId, false),
                SocialCommand.CancelSocial(scene.sulkerId, resumeAutonomous = true),
            )
            is SocialScene.PlayChase -> listOf(
                SocialCommand.SetFacingFlip(scene.runnerId, false),
                SocialCommand.SetFacingFlip(scene.chaserId, false),
                SocialCommand.CancelSocial(scene.runnerId, resumeAutonomous = true),
                SocialCommand.CancelSocial(scene.chaserId, resumeAutonomous = true),
            )
            is SocialScene.PeekPlay -> listOf(
                SocialCommand.SetFacingFlip(scene.hiddenPetId, false),
                SocialCommand.SetFacingFlip(scene.watcherId, false),
                SocialCommand.CancelSocial(scene.watcherId, resumeAutonomous = true),
            )
            is SocialScene.PlayFight -> listOf(
                SocialCommand.SetFacingFlip(scene.approacherId, false),
                SocialCommand.SetFacingFlip(scene.partnerId, false),
                SocialCommand.CancelSocial(scene.approacherId, resumeAutonomous = true),
                SocialCommand.CancelSocial(scene.partnerId, resumeAutonomous = true),
            )
            is SocialScene.DuoEaster -> listOf(
                SocialCommand.EndDuoEaster(endReason),
                SocialCommand.SetFacingFlip(scene.primaryId, false),
                SocialCommand.SetFacingFlip(scene.partnerId, false),
                SocialCommand.CancelSocial(scene.primaryId, resumeAutonomous = true),
                SocialCommand.CancelSocial(scene.partnerId, resumeAutonomous = true),
            )
        }
    }

    fun onDuoEasterInterrupted(reason: String = "touch"): List<SocialCommand> {
        val scene = activeScene as? SocialScene.DuoEaster ?: return emptyList()
        activeScene = null
        scheduleCooldown()
        return listOf(
            SocialCommand.EndDuoEaster(reason),
            SocialCommand.SetFacingFlip(scene.primaryId, false),
            SocialCommand.SetFacingFlip(scene.partnerId, false),
            SocialCommand.CancelSocial(scene.primaryId, resumeAutonomous = true),
            SocialCommand.CancelSocial(scene.partnerId, resumeAutonomous = true),
        )
    }

    fun onUserInterrupt(petId: String): List<SocialCommand> {
        val scene = activeScene ?: return emptyList()
        return when (scene) {
            is SocialScene.FollowWalk -> {
                if (petId != scene.leaderId && petId != scene.followerId) return emptyList()
                activeScene = null
                scheduleCooldown()
                listOf(
                    SocialCommand.SetFacingFlip(scene.leaderId, false),
                    SocialCommand.SetFacingFlip(scene.followerId, false),
                    SocialCommand.CancelSocial(
                        scene.followerId,
                        resumeAutonomous = petId != scene.followerId,
                    ),
                )
            }

            is SocialScene.FeedingSpectate -> {
                if (petId != scene.fedPetId && petId != scene.spectatorId) return emptyList()
                activeScene = null
                listOf(
                    SocialCommand.SetFacingFlip(scene.fedPetId, false),
                    SocialCommand.SetFacingFlip(scene.spectatorId, false),
                    SocialCommand.CancelSocial(
                        scene.spectatorId,
                        resumeAutonomous = petId != scene.spectatorId,
                    ),
                )
            }

            is SocialScene.Nuzzle -> {
                if (petId != scene.approacherId && petId != scene.partnerId) return emptyList()
                activeScene = null
                scheduleCooldown()
                val otherId = if (petId == scene.approacherId) scene.partnerId else scene.approacherId
                listOf(
                    SocialCommand.SetFacingFlip(scene.approacherId, false),
                    SocialCommand.SetFacingFlip(scene.partnerId, false),
                    SocialCommand.CancelSocial(petId, resumeAutonomous = false),
                    SocialCommand.CancelSocial(otherId, resumeAutonomous = true),
                )
            }

            is SocialScene.GroupNap -> {
                if (petId != scene.sleeperId && petId != scene.partnerId) return emptyList()
                activeScene = null
                scheduleCooldown()
                listOf(
                    SocialCommand.SetFacingFlip(scene.sleeperId, false),
                    SocialCommand.SetFacingFlip(scene.partnerId, false),
                    SocialCommand.CancelSocial(
                        scene.partnerId,
                        resumeAutonomous = petId != scene.partnerId,
                    ),
                )
            }

            is SocialScene.Jealousy -> {
                if (petId != scene.favoredId && petId != scene.sulkerId) return emptyList()
                activeScene = null
                scheduleCooldown()
                listOf(
                    SocialCommand.SetFacingFlip(scene.favoredId, false),
                    SocialCommand.SetFacingFlip(scene.sulkerId, false),
                    SocialCommand.CancelSocial(
                        scene.sulkerId,
                        resumeAutonomous = petId != scene.sulkerId,
                    ),
                )
            }

            is SocialScene.PlayChase -> {
                if (petId != scene.runnerId && petId != scene.chaserId) return emptyList()
                activeScene = null
                scheduleCooldown()
                val otherId = if (petId == scene.runnerId) scene.chaserId else scene.runnerId
                listOf(
                    SocialCommand.SetFacingFlip(scene.runnerId, false),
                    SocialCommand.SetFacingFlip(scene.chaserId, false),
                    SocialCommand.CancelSocial(petId, resumeAutonomous = false),
                    SocialCommand.CancelSocial(otherId, resumeAutonomous = true),
                )
            }

            is SocialScene.PeekPlay -> {
                if (petId != scene.hiddenPetId && petId != scene.watcherId) return emptyList()
                activeScene = null
                scheduleCooldown()
                listOf(
                    SocialCommand.SetFacingFlip(scene.hiddenPetId, false),
                    SocialCommand.SetFacingFlip(scene.watcherId, false),
                    SocialCommand.CancelSocial(
                        scene.watcherId,
                        resumeAutonomous = petId != scene.watcherId,
                    ),
                )
            }

            is SocialScene.PlayFight -> {
                if (petId != scene.approacherId && petId != scene.partnerId) return emptyList()
                activeScene = null
                scheduleCooldown()
                val otherId = if (petId == scene.approacherId) scene.partnerId else scene.approacherId
                listOf(
                    SocialCommand.SetFacingFlip(scene.approacherId, false),
                    SocialCommand.SetFacingFlip(scene.partnerId, false),
                    SocialCommand.CancelSocial(petId, resumeAutonomous = false),
                    SocialCommand.CancelSocial(otherId, resumeAutonomous = true),
                )
            }

            is SocialScene.DuoEaster -> {
                if (petId != scene.primaryId && petId != scene.partnerId) return emptyList()
                activeScene = null
                scheduleCooldown()
                val otherId = if (petId == scene.primaryId) scene.partnerId else scene.primaryId
                listOf(
                    SocialCommand.EndDuoEaster("user_interrupt"),
                    SocialCommand.SetFacingFlip(scene.primaryId, false),
                    SocialCommand.SetFacingFlip(scene.partnerId, false),
                    SocialCommand.CancelSocial(petId, resumeAutonomous = false),
                    SocialCommand.CancelSocial(otherId, resumeAutonomous = true),
                )
            }
        }
    }

    fun onPetFed(
        fedPetId: String,
        cats: List<CatSocialSnapshot>,
        lowDisturbanceMode: Boolean,
    ): List<SocialCommand> {
        if (lowDisturbanceMode) return emptyList()
        val now = nowMs()
        val byId = cats.associateBy { it.petId }
        val fed = byId[fedPetId] ?: return emptyList()
        if (!fed.isOnScreenActive) {
            return emptyList()
        }

        // Repeated feed while same pet is already being spectated: keep partner's current approach!
        val current = activeScene
        if (current is SocialScene.FeedingSpectate && current.fedPetId == fedPetId) {
            if (current.phase == SocialScene.SpectatePhase.WATCHING) {
                activeScene = current.copy(watchEndMs = now + SPECTATE_WATCH_MS)
            }
            return emptyList()
        }

        val commands = mutableListOf<SocialCommand>()
        if (current != null) {
            commands.addAll(cancelAll(applyCooldown = false))
        }

        val candidate = cats.firstOrNull { partner ->
            partner.petId != fedPetId &&
                partner.isIdleForSocial &&
                isSameGroundBand(fed, partner)
        } ?: return commands

        val stopX = computeContactSpotX(fed, candidate, FEED_SPECTATE_OVERLAP_FRAC) ?: return commands
        val distance = abs(candidate.x - stopX)
        if (distance <= STOP_TOLERANCE_PX) {
            commands.addAll(enterSpectateWatching(fed, candidate, stopX, now))
        } else {
            val walkState = if (stopX < candidate.x) "walk_left" else "walk_right"
            activeScene = SocialScene.FeedingSpectate(
                fedPetId = fedPetId,
                spectatorId = candidate.petId,
                stopX = stopX,
                phase = SocialScene.SpectatePhase.APPROACHING,
            )
            commands.add(
                SocialCommand.WalkTo(
                    petId = candidate.petId,
                    walkState = walkState,
                    targetX = stopX,
                    speedFactor = 1.0f,
                ),
            )
        }
        return commands
    }

    fun onPetPatted(
        petId: String,
        cats: List<CatSocialSnapshot>,
        lowDisturbanceMode: Boolean,
        nowMsOverride: Long? = null,
    ): List<SocialCommand> {
        val now = nowMsOverride ?: nowMs()
        if (lowDisturbanceMode) {
            patHistory.clear()
            return cancelAll(applyCooldown = false, endReason = "dnd")
        }

        val current = activeScene
        if (current is SocialScene.Jealousy) {
            if (petId == current.sulkerId) {
                // Tapping the sulking cat immediately cheers it up!
                activeScene = null
                patHistory.remove(current.favoredId)
                scheduleCooldown(now)
                return listOf(
                    SocialCommand.CancelSocial(petId, resumeAutonomous = false),
                    SocialCommand.StopAndPose(petId, "patpat"),
                    SocialCommand.SpawnHearts(petId, count = 2),
                )
            }
            if (petId == current.favoredId) {
                recordPatTimestamp(petId, now)
                return emptyList()
            }
        }

        val commands = mutableListOf<SocialCommand>()
        if (current != null && isParticipant(petId)) {
            commands.addAll(onUserInterrupt(petId))
        }

        val recentCount = recordPatTimestamp(petId, now)
        if (recentCount < JEALOUSY_PAT_THRESHOLD || activeScene != null) {
            return commands
        }

        val byId = cats.associateBy { it.petId }
        val favored = byId[petId] ?: return commands
        if (!favored.isOnScreenActive) return commands

        val sulker = cats.firstOrNull { partner ->
            partner.petId != petId && partner.isIdleForSocial
        } ?: return commands

        patHistory.remove(petId)
        val sulkPose = if ("sulk" in sulker.availableStates) "sulk" else "stand"
        activeScene = SocialScene.Jealousy(
            favoredId = petId,
            sulkerId = sulker.petId,
            startedAtMs = now,
            endsAtMs = now + JEALOUSY_SULK_DURATION_MS,
        )
        commands.add(
            SocialCommand.StopAndPose(
                petId = sulker.petId,
                poseState = sulkPose,
                durationSec = JEALOUSY_SULK_DURATION_MS / 1000f,
            ),
        )
        return commands
    }

    fun onPetEnteredSleep(
        sleeperId: String,
        sleepState: String,
        cats: List<CatSocialSnapshot>,
        lowDisturbanceMode: Boolean,
    ): List<SocialCommand> {
        if (lowDisturbanceMode) return emptyList()
        if (sleepState !in NAP_TRIGGER_STATES) return emptyList()
        if (activeScene != null) return emptyList()

        val now = nowMs()
        if (now < cooldownUntilMs) return emptyList()

        val sleeper = cats.firstOrNull { it.petId == sleeperId } ?: return emptyList()
        if (!sleeper.isOnScreenActive) return emptyList()
        val effectiveSleeper = if (sleeper.state in NAP_TRIGGER_STATES) sleeper else sleeper.copy(state = sleepState)

        val partner = cats.firstOrNull { candidate ->
            candidate.petId != sleeperId &&
                candidate.isIdleForSocial &&
                isSameGroundBand(effectiveSleeper, candidate)
        } ?: return emptyList()

        return startGroupNap(effectiveSleeper, partner, now)
    }

    fun triggerManualDuoInteraction(
        snapshots: List<CatSocialSnapshot>,
        bounds: ScreenBounds,
        density: Float,
        nowMs: Long = this.nowMs(),
        preferredSceneKey: String? = null,
    ): List<SocialCommand> {
        val active = snapshots.filter { it.isOnScreenActive }
        if (active.size < 2) return emptyList()

        val commands = mutableListOf<SocialCommand>()
        if (activeScene != null) {
            commands.addAll(cancelAll(applyCooldown = false, endReason = "manual_override"))
        }

        val effDensity = density.coerceAtLeast(1f)
        val catA = active[0].copy(
            screenLeft = bounds.left.toFloat(),
            screenRight = bounds.right.toFloat(),
            density = effDensity,
        )
        val catB = active[1].copy(
            screenLeft = bounds.left.toFloat(),
            screenRight = bounds.right.toFloat(),
            density = effDensity,
        )

        if (
            canTriggerDuoEaster(catA.scalePercent, catB.scalePercent, duoMinScaleRatio, duoMaxScaleRatio) &&
            availableDuoScenes.isNotEmpty()
        ) {
            val preferred = listOf("duo_groom", "duo_wrestle", "duo_meal").filter { it in availableDuoScenes }
            val pool = if (preferred.isNotEmpty()) preferred else availableDuoScenes.toList().sorted()
            val chosenScene = if (!preferredSceneKey.isNullOrBlank() && preferredSceneKey in availableDuoScenes) {
                preferredSceneKey
            } else {
                pool[rng.nextInt(pool.size)]
            }
            commands.addAll(startDuoEaster(chosenScene, catA, catB, nowMs))
            return commands
        }

        val hasPlayFight = "play_fight" in catA.availableStates || "play_fight" in catB.availableStates
        val preferPlayFight = when (preferredSceneKey) {
            "duo_wrestle" -> hasPlayFight
            "duo_groom" -> false
            else -> hasPlayFight && rng.nextBoolean()
        }
        val plan1Commands = if (preferPlayFight) {
            startPlayFight(catA, catB, nowMs, allowDuoEaster = false)
                .ifEmpty { startNuzzle(catA, catB, nowMs, allowDuoEaster = false) }
        } else {
            startNuzzle(catA, catB, nowMs, allowDuoEaster = false)
                .ifEmpty { startPlayFight(catA, catB, nowMs, allowDuoEaster = false) }
        }
        commands.addAll(plan1Commands)
        return commands
    }

    fun tick(
        cats: List<CatSocialSnapshot>,
        lowDisturbanceMode: Boolean,
    ): List<SocialCommand> {
        if (lowDisturbanceMode) {
            return cancelAll(applyCooldown = false, endReason = "dnd")
        }

        val now = nowMs()
        val byId = cats.associateBy { it.petId }

        when (val scene = activeScene) {
            is SocialScene.FollowWalk -> return tickFollowWalk(scene, byId, now)
            is SocialScene.FeedingSpectate -> return tickFeedingSpectate(scene, byId, now)
            is SocialScene.Nuzzle -> return tickNuzzle(scene, byId, now)
            is SocialScene.GroupNap -> return tickGroupNap(scene, byId, now)
            is SocialScene.Jealousy -> return tickJealousy(scene, byId, now)
            is SocialScene.PlayChase -> return tickPlayChase(scene, byId, now)
            is SocialScene.PeekPlay -> return tickPeekPlay(scene, byId, now)
            is SocialScene.PlayFight -> return tickPlayFight(scene, byId, now)
            is SocialScene.DuoEaster -> return tickDuoEaster(scene, byId, now)
            null -> Unit
        }

        if (now < cooldownUntilMs) return emptyList()
        if (lastScanMs != Long.MIN_VALUE && (now - lastScanMs) < SCAN_INTERVAL_MS) {
            return emptyList()
        }
        lastScanMs = now

        if (cats.size < 2) return emptyList()

        tryStartFollowWalk(cats, now).let { if (it.isNotEmpty()) return it }
        tryStartPeekPlay(cats, now).let { if (it.isNotEmpty()) return it }
        tryStartGroupNap(cats, now).let { if (it.isNotEmpty()) return it }

        val nuzzlePair = findNuzzlePair(cats)
        val chasePair = if (isLateNight()) null else findPlayChasePair(cats)
        if (nuzzlePair != null && chasePair != null) {
            return if (rng.nextBoolean()) {
                startNuzzle(nuzzlePair.first, nuzzlePair.second, now)
            } else {
                startPlayChase(chasePair.first, chasePair.second, now)
            }
        }
        if (nuzzlePair != null) {
            return startNuzzle(nuzzlePair.first, nuzzlePair.second, now)
        }
        if (chasePair != null) {
            return startPlayChase(chasePair.first, chasePair.second, now)
        }
        return emptyList()
    }

    // ---- Scene 1: FOLLOW_WALK ----

    private fun tryStartFollowWalk(
        cats: List<CatSocialSnapshot>,
        now: Long,
    ): List<SocialCommand> {
        for (leader in cats) {
            if (!leader.isOnScreenActive) continue
            val dir = when (leader.state) {
                "walk_right" -> 1
                "walk_left" -> -1
                else -> 0
            }
            if (dir == 0) continue

            val walkStart = leader.walkStartMs ?: continue
            if ((now - walkStart) < LEADER_MIN_WALK_MS) continue

            val roomAhead = if (dir > 0) {
                leader.screenRight - (leader.x + leader.widthPx)
            } else {
                leader.x - leader.screenLeft
            }
            if (roomAhead < leader.headWidthPx * 0.8f) continue

            val follower = cats.firstOrNull { partner ->
                partner.petId != leader.petId &&
                    partner.isIdleForSocial &&
                    isSameGroundBand(leader, partner) &&
                    isBehindLeader(partner, leader, dir)
            } ?: continue

            val targetX = computeFollowTargetX(leader, follower, dir)
            val dist = abs(targetX - follower.x)
            val speedFactor = computeApproachSpeedFactor(dist, avgHeadWidth(leader, follower))
            activeScene = SocialScene.FollowWalk(
                leaderId = leader.petId,
                followerId = follower.petId,
                direction = dir,
                startedAtMs = now,
                targetX = targetX,
                leaderStopped = false,
            )
            return listOf(
                SocialCommand.WalkTo(
                    petId = follower.petId,
                    walkState = if (dir > 0) "walk_right" else "walk_left",
                    targetX = targetX,
                    speedFactor = speedFactor,
                ),
            )
        }
        return emptyList()
    }

    private fun tickFollowWalk(
        scene: SocialScene.FollowWalk,
        byId: Map<String, CatSocialSnapshot>,
        now: Long,
    ): List<SocialCommand> {
        val leader = byId[scene.leaderId]
        val follower = byId[scene.followerId]

        if (
            leader == null || follower == null ||
            !leader.isOnScreenActive || !follower.isOnScreenActive ||
            !isSameGroundBand(leader, follower)
        ) {
            return cancelAll(applyCooldown = true)
        }

        if (
            (scene.direction > 0 && leader.state == "walk_left") ||
            (scene.direction < 0 && leader.state == "walk_right")
        ) {
            return cancelAll(applyCooldown = true)
        }

        val leaderAtEdge = if (scene.direction > 0) {
            leader.x + leader.widthPx >= leader.screenRight - 2f
        } else {
            leader.x <= leader.screenLeft + 2f
        }
        if (leaderAtEdge && (leader.state == "walk_left" || leader.state == "walk_right")) {
            return cancelAll(applyCooldown = true)
        }

        val leaderWalkingSameDir =
            (scene.direction > 0 && leader.state == "walk_right") ||
                (scene.direction < 0 && leader.state == "walk_left")

        val targetX = computeFollowTargetX(leader, follower, scene.direction)
        val delta = targetX - follower.x
        val signedForwardDelta = delta * scene.direction

        if (!leaderWalkingSameDir) {
            if (signedForwardDelta <= STOP_TOLERANCE_PX) {
                activeScene = null
                scheduleCooldown(now)
                return listOf(SocialCommand.StopAndPose(follower.petId, "stand"))
            }
            val speedFactor = computeApproachSpeedFactor(signedForwardDelta, avgHeadWidth(leader, follower))
            activeScene = scene.copy(targetX = targetX, leaderStopped = true)
            return listOf(
                SocialCommand.WalkTo(
                    petId = follower.petId,
                    walkState = if (scene.direction > 0) "walk_right" else "walk_left",
                    targetX = targetX,
                    speedFactor = speedFactor,
                ),
            )
        }

        if (signedForwardDelta <= STOP_TOLERANCE_PX) {
            activeScene = scene.copy(targetX = targetX, leaderStopped = false)
            return listOf(
                SocialCommand.WalkTo(
                    petId = follower.petId,
                    walkState = if (scene.direction > 0) "walk_right" else "walk_left",
                    targetX = targetX,
                    speedFactor = 0.35f,
                ),
            )
        }

        val speedFactor = computeApproachSpeedFactor(signedForwardDelta, avgHeadWidth(leader, follower))
        activeScene = scene.copy(targetX = targetX, leaderStopped = false)
        return listOf(
            SocialCommand.WalkTo(
                petId = follower.petId,
                walkState = if (scene.direction > 0) "walk_right" else "walk_left",
                targetX = targetX,
                speedFactor = speedFactor,
            ),
        )
    }

    // ---- Scene 2: FEED_SPECTATE (+ occasional steal lick) ----

    private fun enterSpectateWatching(
        fed: CatSocialSnapshot,
        spectator: CatSocialSnapshot,
        stopX: Float,
        now: Long,
    ): List<SocialCommand> {
        if (
            canTriggerDuoEaster(fed.scalePercent, spectator.scalePercent, duoMinScaleRatio, duoMaxScaleRatio) &&
            "duo_meal" in availableDuoScenes &&
            rng.nextFloat() < duoEasterProbability.coerceIn(0f, 1f)
        ) {
            return startDuoEaster("duo_meal", fed, spectator, now)
        }

        val shouldLick = fed.state == "feed" &&
            "feed" in spectator.availableStates &&
            rng.nextFloat() < feedStealLickChance.coerceIn(0f, 1f)
        val watchEnd = now + SPECTATE_WATCH_MS
        val lickEnd = if (shouldLick) minOf(watchEnd, now + FEED_STEAL_LICK_MS) else 0L
        val watchPose = when {
            shouldLick -> "feed"
            "beg" in spectator.availableStates -> "beg"
            else -> "stand"
        }
        val spectatorCenterX = stopX + spectator.widthPx * 0.5f
        val flipTowardFeeder = shouldFlipToFace(spectatorCenterX, fed.bodyCenterX)
        val specBodyLeft = stopX + spectator.widthPx * spectator.bodyLeftRatio
        val specBodyRight = stopX + spectator.widthPx * spectator.bodyRightRatio
        val bowlCenterX = if (spectatorCenterX <= fed.bodyCenterX) {
            (specBodyRight + fed.bodyLeftX) * 0.5f
        } else {
            (fed.bodyRightX + specBodyLeft) * 0.5f
        }
        val floorY = maxOf(fed.groundY + fed.heightPx, spectator.groundY + spectator.heightPx)
        val avgScale = duoAverageScale(fed.scalePercent, spectator.scalePercent)
        activeScene = SocialScene.FeedingSpectate(
            fedPetId = fed.petId,
            spectatorId = spectator.petId,
            stopX = stopX,
            phase = SocialScene.SpectatePhase.WATCHING,
            watchEndMs = watchEnd,
            didStealLick = shouldLick,
            lickEndMs = lickEnd,
        )
        return listOf(
            SocialCommand.SetFacingFlip(spectator.petId, flipTowardFeeder),
            SocialCommand.ShowSharedBowl(bowlCenterX, floorY, avgScale),
            SocialCommand.StopAndPose(
                petId = spectator.petId,
                poseState = watchPose,
            ),
        )
    }

    private fun tickFeedingSpectate(
        scene: SocialScene.FeedingSpectate,
        byId: Map<String, CatSocialSnapshot>,
        now: Long,
    ): List<SocialCommand> {
        val fed = byId[scene.fedPetId]
        val spectator = byId[scene.spectatorId]

        if (
            fed == null || spectator == null ||
            !fed.isOnScreenActive || !spectator.isOnScreenActive
        ) {
            return cancelAll(applyCooldown = false)
        }

        return when (scene.phase) {
            SocialScene.SpectatePhase.APPROACHING -> {
                val dist = abs(spectator.x - scene.stopX)
                if (dist <= STOP_TOLERANCE_PX) {
                    enterSpectateWatching(fed, spectator, scene.stopX, now)
                } else {
                    val walkState = if (scene.stopX < spectator.x) "walk_left" else "walk_right"
                    val speedFactor = computeApproachSpeedFactor(dist, avgHeadWidth(fed, spectator))
                    listOf(
                        SocialCommand.WalkTo(
                            petId = spectator.petId,
                            walkState = walkState,
                            targetX = scene.stopX,
                            speedFactor = speedFactor,
                        ),
                    )
                }
            }

            SocialScene.SpectatePhase.WATCHING -> {
                if (now >= scene.watchEndMs) {
                    activeScene = null
                    listOf(
                        SocialCommand.HideSharedBowl,
                        SocialCommand.SetFacingFlip(spectator.petId, false),
                        SocialCommand.CancelSocial(spectator.petId, resumeAutonomous = true),
                    )
                } else if (scene.didStealLick && scene.lickEndMs > 0L && now >= scene.lickEndMs) {
                    activeScene = scene.copy(lickEndMs = 0L)
                    val restPose = if ("beg" in spectator.availableStates) "beg" else "stand"
                    listOf(SocialCommand.StopAndPose(spectator.petId, restPose))
                } else {
                    emptyList()
                }
            }
        }
    }

    // ---- Scene 3: NUZZLE ----

    private fun findNuzzlePair(cats: List<CatSocialSnapshot>): Pair<CatSocialSnapshot, CatSocialSnapshot>? {
        for (i in cats.indices) {
            val a = cats[i]
            if (!a.isNuzzleEligible) continue
            for (j in i + 1 until cats.size) {
                val b = cats[j]
                if (!b.isNuzzleEligible) continue
                if (!isSameGroundBand(a, b)) continue
                val effDensity = maxOf(a.density, b.density, 1.0f)
                val maxDistPx = NUZZLE_MAX_DISTANCE_DP * effDensity
                if (abs(a.bodyCenterX - b.bodyCenterX) <= maxDistPx) {
                    if (computeContactSpotX(b, a, NUZZLE_OVERLAP_FRAC) != null) {
                        return a to b
                    }
                    if (computeContactSpotX(a, b, NUZZLE_OVERLAP_FRAC) != null) {
                        return b to a
                    }
                }
            }
        }
        return null
    }

    private fun startNuzzle(
        approacher: CatSocialSnapshot,
        partner: CatSocialSnapshot,
        now: Long,
        allowDuoEaster: Boolean = true,
    ): List<SocialCommand> {
        val stopX = computeContactSpotX(partner, approacher, NUZZLE_OVERLAP_FRAC) ?: return emptyList()
        val dist = abs(approacher.x - stopX)
        return if (dist <= STOP_TOLERANCE_PX) {
            beginNuzzling(approacher, partner, stopX, now, allowDuoEaster = allowDuoEaster)
        } else {
            val walkState = if (stopX < approacher.x) "walk_left" else "walk_right"
            activeScene = SocialScene.Nuzzle(
                approacherId = approacher.petId,
                partnerId = partner.petId,
                stopX = stopX,
                phase = SocialScene.NuzzlePhase.APPROACHING,
                startedAtMs = now,
            )
            listOf(
                SocialCommand.StopAndPose(partner.petId, "stand"),
                SocialCommand.WalkTo(
                    petId = approacher.petId,
                    walkState = walkState,
                    targetX = stopX,
                    speedFactor = computeApproachSpeedFactor(dist, avgHeadWidth(approacher, partner)),
                ),
            )
        }
    }

    private fun beginNuzzling(
        approacher: CatSocialSnapshot,
        partner: CatSocialSnapshot,
        stopX: Float,
        now: Long,
        allowDuoEaster: Boolean = true,
    ): List<SocialCommand> {
        if (
            allowDuoEaster &&
            canTriggerDuoEaster(approacher.scalePercent, partner.scalePercent, duoMinScaleRatio, duoMaxScaleRatio) &&
            "duo_groom" in availableDuoScenes &&
            rng.nextFloat() < duoEasterProbability.coerceIn(0f, 1f)
        ) {
            return startDuoEaster("duo_groom", approacher, partner, now)
        }

        val durationSec = NUZZLE_DURATION_MS / 1000f
        val approacherCenterX = stopX + approacher.widthPx * 0.5f
        val partnerCenterX = partner.bodyCenterX
        val approacherFlip = shouldFlipToFace(approacherCenterX, partnerCenterX)
        val partnerFlip = shouldFlipToFace(partnerCenterX, approacherCenterX)
        val approacherPose = if ("groom" in approacher.availableStates) "groom" else "patpat"
        val partnerPose = if ("groom" in partner.availableStates) "groom" else "patpat"
        activeScene = SocialScene.Nuzzle(
            approacherId = approacher.petId,
            partnerId = partner.petId,
            stopX = stopX,
            phase = SocialScene.NuzzlePhase.NUZZLING,
            startedAtMs = now,
            nuzzleEndMs = now + NUZZLE_DURATION_MS,
        )
        val frontPetId = if (approacher.scalePercent <= partner.scalePercent) {
            approacher.petId
        } else {
            partner.petId
        }
        return listOf(
            SocialCommand.SetFacingFlip(approacher.petId, approacherFlip),
            SocialCommand.SetFacingFlip(partner.petId, partnerFlip),
            SocialCommand.BringToFront(frontPetId),
            SocialCommand.StopAndPose(approacher.petId, approacherPose, durationSec = durationSec),
            SocialCommand.StopAndPose(partner.petId, partnerPose, durationSec = durationSec),
            SocialCommand.SpawnHearts(approacher.petId, count = 3),
            SocialCommand.SpawnHearts(partner.petId, count = 3),
        )
    }

    private fun tickNuzzle(
        scene: SocialScene.Nuzzle,
        byId: Map<String, CatSocialSnapshot>,
        now: Long,
    ): List<SocialCommand> {
        val approacher = byId[scene.approacherId]
        val partner = byId[scene.partnerId]

        if (
            approacher == null || partner == null ||
            !approacher.isOnScreenActive || !partner.isOnScreenActive ||
            !isSameGroundBand(approacher, partner)
        ) {
            return cancelAll(applyCooldown = true)
        }

        return when (scene.phase) {
            SocialScene.NuzzlePhase.APPROACHING -> {
                if (now - scene.startedAtMs >= NUZZLE_APPROACH_TIMEOUT_MS) {
                    return cancelAll(applyCooldown = true)
                }
                val dist = abs(approacher.x - scene.stopX)
                if (dist <= STOP_TOLERANCE_PX) {
                    beginNuzzling(approacher, partner, scene.stopX, now)
                } else {
                    val walkState = if (scene.stopX < approacher.x) "walk_left" else "walk_right"
                    val speedFactor = computeApproachSpeedFactor(dist, avgHeadWidth(approacher, partner))
                    listOf(
                        SocialCommand.WalkTo(
                            petId = approacher.petId,
                            walkState = walkState,
                            targetX = scene.stopX,
                            speedFactor = speedFactor,
                        ),
                    )
                }
            }

            SocialScene.NuzzlePhase.NUZZLING -> {
                if (now >= scene.nuzzleEndMs) {
                    activeScene = null
                    scheduleCooldown(now)
                    listOf(
                        SocialCommand.SetFacingFlip(approacher.petId, false),
                        SocialCommand.SetFacingFlip(partner.petId, false),
                        SocialCommand.CancelSocial(approacher.petId, resumeAutonomous = true),
                        SocialCommand.CancelSocial(partner.petId, resumeAutonomous = true),
                    )
                } else {
                    emptyList()
                }
            }
        }
    }

    // ---- Scene 4: GROUP_NAP ----

    private fun tryStartGroupNap(
        cats: List<CatSocialSnapshot>,
        now: Long,
    ): List<SocialCommand> {
        for (sleeper in cats) {
            if (!sleeper.isNapSleeper) continue
            val partner = cats.firstOrNull { candidate ->
                candidate.petId != sleeper.petId &&
                    candidate.isIdleForSocial &&
                    isSameGroundBand(sleeper, candidate)
            } ?: continue
            val cmds = startGroupNap(sleeper, partner, now)
            if (cmds.isNotEmpty()) return cmds
        }
        return emptyList()
    }

    private fun startGroupNap(
        sleeper: CatSocialSnapshot,
        partner: CatSocialSnapshot,
        now: Long,
    ): List<SocialCommand> {
        val stopX = computeContactSpotX(sleeper, partner, GROUP_NAP_OVERLAP_FRAC) ?: return emptyList()
        val napPose = chooseNapPose(sleeper.state, partner.availableStates)
        val span = (GROUP_NAP_MAX_MS - GROUP_NAP_MIN_MS).coerceAtLeast(1L)
        val napDurationMs = GROUP_NAP_MIN_MS + rng.nextLong(span + 1L)
        val dist = abs(partner.x - stopX)

        return if (dist <= STOP_TOLERANCE_PX) {
            val smallerId = if (partner.scalePercent <= sleeper.scalePercent) partner.petId else sleeper.petId
            activeScene = SocialScene.GroupNap(
                sleeperId = sleeper.petId,
                partnerId = partner.petId,
                stopX = stopX,
                napPose = napPose,
                phase = SocialScene.GroupNapPhase.NAPPING,
                startedAtMs = now,
                napDurationMs = napDurationMs,
                napEndMs = now + napDurationMs,
            )
            listOf(
                SocialCommand.BringToFront(smallerId),
                SocialCommand.StopAndPose(
                    petId = partner.petId,
                    poseState = napPose,
                    durationSec = napDurationMs / 1000f,
                ),
            )
        } else {
            val walkState = if (stopX < partner.x) "walk_left" else "walk_right"
            activeScene = SocialScene.GroupNap(
                sleeperId = sleeper.petId,
                partnerId = partner.petId,
                stopX = stopX,
                napPose = napPose,
                phase = SocialScene.GroupNapPhase.APPROACHING,
                startedAtMs = now,
                napDurationMs = napDurationMs,
            )
            listOf(
                SocialCommand.WalkTo(
                    petId = partner.petId,
                    walkState = walkState,
                    targetX = stopX,
                    speedFactor = computeApproachSpeedFactor(dist, avgHeadWidth(sleeper, partner)),
                ),
            )
        }
    }

    private fun tickGroupNap(
        scene: SocialScene.GroupNap,
        byId: Map<String, CatSocialSnapshot>,
        now: Long,
    ): List<SocialCommand> {
        val sleeper = byId[scene.sleeperId]
        val partner = byId[scene.partnerId]

        if (
            sleeper == null || partner == null ||
            !sleeper.isNapSleeper || !partner.isOnScreenActive ||
            !isSameGroundBand(sleeper, partner)
        ) {
            return cancelAll(applyCooldown = true)
        }

        return when (scene.phase) {
            SocialScene.GroupNapPhase.APPROACHING -> {
                if (now - scene.startedAtMs >= GROUP_NAP_APPROACH_TIMEOUT_MS) {
                    return cancelAll(applyCooldown = true)
                }
                val dist = abs(partner.x - scene.stopX)
                if (dist <= STOP_TOLERANCE_PX) {
                    val smallerId = if (partner.scalePercent <= sleeper.scalePercent) partner.petId else sleeper.petId
                    activeScene = scene.copy(
                        phase = SocialScene.GroupNapPhase.NAPPING,
                        napEndMs = now + scene.napDurationMs,
                    )
                    listOf(
                        SocialCommand.BringToFront(smallerId),
                        SocialCommand.StopAndPose(
                            petId = partner.petId,
                            poseState = scene.napPose,
                            durationSec = scene.napDurationMs / 1000f,
                        ),
                    )
                } else {
                    val walkState = if (scene.stopX < partner.x) "walk_left" else "walk_right"
                    val speedFactor = computeApproachSpeedFactor(dist, avgHeadWidth(sleeper, partner))
                    listOf(
                        SocialCommand.WalkTo(
                            petId = partner.petId,
                            walkState = walkState,
                            targetX = scene.stopX,
                            speedFactor = speedFactor,
                        ),
                    )
                }
            }

            SocialScene.GroupNapPhase.NAPPING -> {
                if (now >= scene.napEndMs) {
                    activeScene = null
                    scheduleCooldown(now)
                    listOf(
                        SocialCommand.SetFacingFlip(partner.petId, false),
                        SocialCommand.CancelSocial(partner.petId, resumeAutonomous = true),
                    )
                } else {
                    emptyList()
                }
            }
        }
    }

    // ---- Scene 5: JEALOUSY ----

    private fun tickJealousy(
        scene: SocialScene.Jealousy,
        byId: Map<String, CatSocialSnapshot>,
        now: Long,
    ): List<SocialCommand> {
        val sulker = byId[scene.sulkerId]
        if (sulker == null || !sulker.isOnScreenActive) {
            return cancelAll(applyCooldown = true)
        }
        if (now >= scene.endsAtMs) {
            activeScene = null
            scheduleCooldown(now)
            return listOf(SocialCommand.CancelSocial(scene.sulkerId, resumeAutonomous = true))
        }
        return emptyList()
    }

    // ---- Scene 6: PLAY_CHASE ----

    private fun findPlayChasePair(cats: List<CatSocialSnapshot>): Pair<CatSocialSnapshot, CatSocialSnapshot>? {
        for (i in cats.indices) {
            val a = cats[i]
            if (!a.isIdleForSocial || a.mood < PLAY_CHASE_MIN_MOOD) continue
            for (j in i + 1 until cats.size) {
                val b = cats[j]
                if (!b.isIdleForSocial || b.mood < PLAY_CHASE_MIN_MOOD) continue
                if (!isSameGroundBand(a, b)) continue
                val screenWidth = (minOf(a.screenRight, b.screenRight) - maxOf(a.screenLeft, b.screenLeft))
                val minRequiredWidth = (a.widthPx + b.widthPx) * 1.6f
                if (screenWidth >= minRequiredWidth) {
                    return a to b
                }
            }
        }
        return null
    }

    private fun startPlayChase(
        a: CatSocialSnapshot,
        b: CatSocialSnapshot,
        now: Long,
    ): List<SocialCommand> {
        if (
            canTriggerDuoEaster(a.scalePercent, b.scalePercent, duoMinScaleRatio, duoMaxScaleRatio) &&
            "duo_wrestle" in availableDuoScenes &&
            rng.nextFloat() < duoEasterProbability.coerceIn(0f, 1f)
        ) {
            return startDuoEaster("duo_wrestle", a, b, now)
        }

        if ("play_fight" in a.availableStates || "play_fight" in b.availableStates) {
            val fightCmds = startPlayFight(a, b, now, allowDuoEaster = false)
            if (fightCmds.isNotEmpty()) return fightCmds
        }

        val midX = (a.bodyCenterX + b.bodyCenterX) * 0.5f
        val screenMid = (a.screenLeft + a.screenRight) * 0.5f
        val dir = if (midX <= screenMid) 1 else -1

        val (runner, chaser) = if (dir > 0) {
            if (a.bodyCenterX >= b.bodyCenterX) a to b else b to a
        } else {
            if (a.bodyCenterX <= b.bodyCenterX) a to b else b to a
        }

        val span = (PLAY_CHASE_MAX_MS - PLAY_CHASE_MIN_MS).coerceAtLeast(1L)
        val durationMs = PLAY_CHASE_MIN_MS + rng.nextLong(span + 1L)
        activeScene = SocialScene.PlayChase(
            runnerId = runner.petId,
            chaserId = chaser.petId,
            direction = dir,
            startedAtMs = now,
            sprintEndMs = now + durationMs,
        )
        return buildPlayChaseSprintCommands(runner, chaser, dir)
    }

    private fun tickPlayChase(
        scene: SocialScene.PlayChase,
        byId: Map<String, CatSocialSnapshot>,
        now: Long,
    ): List<SocialCommand> {
        val runner = byId[scene.runnerId]
        val chaser = byId[scene.chaserId]

        if (
            runner == null || chaser == null ||
            !runner.isOnScreenActive || !chaser.isOnScreenActive ||
            !isSameGroundBand(runner, chaser)
        ) {
            return cancelAll(applyCooldown = true)
        }

        if (now >= scene.sprintEndMs) {
            val runnerPose = choosePlayChaseFinishPose(runner.availableStates)
            val chaserPose = choosePlayChaseFinishPose(chaser.availableStates)
            activeScene = null
            scheduleCooldown(now)
            return listOf(
                SocialCommand.StopAndPose(runner.petId, runnerPose),
                SocialCommand.StopAndPose(chaser.petId, chaserPose),
            )
        }

        var dir = scene.direction
        var currentRunner = runner
        var currentChaser = chaser

        val roomAhead = if (dir > 0) {
            currentRunner.screenRight - (currentRunner.x + currentRunner.widthPx)
        } else {
            currentRunner.x - currentRunner.screenLeft
        }
        if (roomAhead <= 16f) {
            dir = -dir
            // Flip chase direction and swap runner/chaser so the trailing cat leads the return sprint!
            val tmp = currentRunner
            currentRunner = currentChaser
            currentChaser = tmp
            activeScene = scene.copy(
                runnerId = currentRunner.petId,
                chaserId = currentChaser.petId,
                direction = dir,
            )
        }

        return buildPlayChaseSprintCommands(currentRunner, currentChaser, dir)
    }

    private fun buildPlayChaseSprintCommands(
        runner: CatSocialSnapshot,
        chaser: CatSocialSnapshot,
        direction: Int,
    ): List<SocialCommand> {
        val walkState = if (direction > 0) "walk_right" else "walk_left"
        val runnerTargetX = if (direction > 0) {
            maxOf(runner.screenLeft, runner.screenRight - runner.widthPx)
        } else {
            runner.screenLeft
        }
        val chaserTargetX = computeFollowTargetX(runner, chaser, direction)
        return listOf(
            SocialCommand.WalkTo(
                petId = runner.petId,
                walkState = walkState,
                targetX = runnerTargetX,
                speedFactor = PLAY_CHASE_SPEED_FACTOR,
            ),
            SocialCommand.WalkTo(
                petId = chaser.petId,
                walkState = walkState,
                targetX = chaserTargetX,
                speedFactor = PLAY_CHASE_SPEED_FACTOR,
            ),
        )
    }

    // ---- Scene 7: PEEK_PLAY ----

    private fun tryStartPeekPlay(
        cats: List<CatSocialSnapshot>,
        now: Long,
    ): List<SocialCommand> {
        for (hiddenCat in cats) {
            if (!hiddenCat.isEdgeHiddenForPeekPlay) continue
            val anchor = hiddenCat.hideAnchor ?: continue
            val watcher = cats.firstOrNull { candidate ->
                candidate.petId != hiddenCat.petId && candidate.isIdleForSocial
            } ?: continue

            val watchX = computePeekWatchX(hiddenCat, watcher, anchor)
            val dist = abs(watcher.x - watchX)
            return if (dist <= STOP_TOLERANCE_PX) {
                activeScene = SocialScene.PeekPlay(
                    hiddenPetId = hiddenCat.petId,
                    watcherId = watcher.petId,
                    watchX = watchX,
                    anchor = anchor,
                    phase = SocialScene.PeekPlayPhase.PEEKING,
                    startedAtMs = now,
                    recallAtMs = now + PEEK_PLAY_HOLD_MS,
                )
                listOf(
                    SocialCommand.StopAndPose(watcher.petId, "stand"),
                    SocialCommand.PeekFromEdge(hiddenCat.petId),
                )
            } else {
                val walkState = if (watchX < watcher.x) "walk_left" else "walk_right"
                activeScene = SocialScene.PeekPlay(
                    hiddenPetId = hiddenCat.petId,
                    watcherId = watcher.petId,
                    watchX = watchX,
                    anchor = anchor,
                    phase = SocialScene.PeekPlayPhase.APPROACHING,
                    startedAtMs = now,
                )
                listOf(
                    SocialCommand.WalkTo(
                        petId = watcher.petId,
                        walkState = walkState,
                        targetX = watchX,
                        speedFactor = computeApproachSpeedFactor(dist, watcher.headWidthPx),
                    ),
                )
            }
        }
        return emptyList()
    }

    private fun tickPeekPlay(
        scene: SocialScene.PeekPlay,
        byId: Map<String, CatSocialSnapshot>,
        now: Long,
    ): List<SocialCommand> {
        val hiddenCat = byId[scene.hiddenPetId]
        val watcher = byId[scene.watcherId]

        if (
            hiddenCat == null || watcher == null ||
            !hiddenCat.isEffectivelyVisible || !watcher.isOnScreenActive ||
            hiddenCat.isDragging || hiddenCat.isInGame ||
            !hiddenCat.isHiddenAtEdge
        ) {
            return cancelAll(applyCooldown = true)
        }

        return when (scene.phase) {
            SocialScene.PeekPlayPhase.APPROACHING -> {
                if (now - scene.startedAtMs >= PEEK_PLAY_APPROACH_TIMEOUT_MS) {
                    return cancelAll(applyCooldown = true)
                }
                val dist = abs(watcher.x - scene.watchX)
                if (dist <= STOP_TOLERANCE_PX) {
                    activeScene = scene.copy(
                        phase = SocialScene.PeekPlayPhase.PEEKING,
                        recallAtMs = now + PEEK_PLAY_HOLD_MS,
                    )
                    listOf(
                        SocialCommand.StopAndPose(watcher.petId, "stand"),
                        SocialCommand.PeekFromEdge(hiddenCat.petId),
                    )
                } else {
                    val walkState = if (scene.watchX < watcher.x) "walk_left" else "walk_right"
                    val speedFactor = computeApproachSpeedFactor(dist, watcher.headWidthPx)
                    listOf(
                        SocialCommand.WalkTo(
                            petId = watcher.petId,
                            walkState = walkState,
                            targetX = scene.watchX,
                            speedFactor = speedFactor,
                        ),
                    )
                }
            }

            SocialScene.PeekPlayPhase.PEEKING -> {
                if (now >= scene.recallAtMs) {
                    activeScene = null
                    scheduleCooldown(now)
                    listOf(
                        SocialCommand.RecallFromHide(hiddenCat.petId),
                        SocialCommand.CancelSocial(watcher.petId, resumeAutonomous = true),
                    )
                } else {
                    emptyList()
                }
            }
        }
    }

    // ---- Scene 8: PLAY_FIGHT (Plan 1 face-to-face + alternating Z-order) ----

    private fun startPlayFight(
        approacher: CatSocialSnapshot,
        partner: CatSocialSnapshot,
        now: Long,
        allowDuoEaster: Boolean = true,
    ): List<SocialCommand> {
        val stopX = computeContactSpotX(partner, approacher, PLAY_FIGHT_OVERLAP_FRAC) ?: return emptyList()
        val dist = abs(approacher.x - stopX)
        return if (dist <= STOP_TOLERANCE_PX) {
            beginPlayFighting(approacher, partner, stopX, now, allowDuoEaster = allowDuoEaster)
        } else {
            val walkState = if (stopX < approacher.x) "walk_left" else "walk_right"
            activeScene = SocialScene.PlayFight(
                approacherId = approacher.petId,
                partnerId = partner.petId,
                stopX = stopX,
                phase = SocialScene.PlayFightPhase.APPROACHING,
                startedAtMs = now,
            )
            listOf(
                SocialCommand.StopAndPose(partner.petId, "stand"),
                SocialCommand.WalkTo(
                    petId = approacher.petId,
                    walkState = walkState,
                    targetX = stopX,
                    speedFactor = computeApproachSpeedFactor(dist, avgHeadWidth(approacher, partner)),
                ),
            )
        }
    }

    private fun beginPlayFighting(
        approacher: CatSocialSnapshot,
        partner: CatSocialSnapshot,
        stopX: Float,
        now: Long,
        allowDuoEaster: Boolean = true,
    ): List<SocialCommand> {
        if (
            allowDuoEaster &&
            canTriggerDuoEaster(approacher.scalePercent, partner.scalePercent, duoMinScaleRatio, duoMaxScaleRatio) &&
            "duo_wrestle" in availableDuoScenes &&
            rng.nextFloat() < duoEasterProbability.coerceIn(0f, 1f)
        ) {
            return startDuoEaster("duo_wrestle", approacher, partner, now)
        }

        val durationSec = PLAY_FIGHT_DURATION_MS / 1000f
        val approacherCenterX = stopX + approacher.widthPx * 0.5f
        val partnerCenterX = partner.bodyCenterX
        val approacherFlip = shouldFlipToFace(approacherCenterX, partnerCenterX)
        val partnerFlip = shouldFlipToFace(partnerCenterX, approacherCenterX)
        val approacherPose = if ("play_fight" in approacher.availableStates) "play_fight" else "patpat"
        val partnerPose = if ("play_fight" in partner.availableStates) "play_fight" else "patpat"

        activeScene = SocialScene.PlayFight(
            approacherId = approacher.petId,
            partnerId = partner.petId,
            stopX = stopX,
            phase = SocialScene.PlayFightPhase.FIGHTING,
            startedAtMs = now,
            fightEndMs = now + PLAY_FIGHT_DURATION_MS,
            lastFrontSwapMs = now,
            approacherInFront = true,
        )
        return listOf(
            SocialCommand.SetFacingFlip(approacher.petId, approacherFlip),
            SocialCommand.SetFacingFlip(partner.petId, partnerFlip),
            SocialCommand.BringToFront(approacher.petId),
            SocialCommand.SpawnSparks(approacher.petId, count = 3),
            SocialCommand.StopAndPose(approacher.petId, approacherPose, durationSec = durationSec),
            SocialCommand.StopAndPose(partner.petId, partnerPose, durationSec = durationSec),
        )
    }

    private fun tickPlayFight(
        scene: SocialScene.PlayFight,
        byId: Map<String, CatSocialSnapshot>,
        now: Long,
    ): List<SocialCommand> {
        val approacher = byId[scene.approacherId]
        val partner = byId[scene.partnerId]

        if (
            approacher == null || partner == null ||
            !approacher.isOnScreenActive || !partner.isOnScreenActive ||
            !isSameGroundBand(approacher, partner)
        ) {
            return cancelAll(applyCooldown = true)
        }

        return when (scene.phase) {
            SocialScene.PlayFightPhase.APPROACHING -> {
                if (now - scene.startedAtMs >= PLAY_FIGHT_APPROACH_TIMEOUT_MS) {
                    return cancelAll(applyCooldown = true)
                }
                val dist = abs(approacher.x - scene.stopX)
                if (dist <= STOP_TOLERANCE_PX) {
                    beginPlayFighting(approacher, partner, scene.stopX, now)
                } else {
                    val walkState = if (scene.stopX < approacher.x) "walk_left" else "walk_right"
                    val speedFactor = computeApproachSpeedFactor(dist, avgHeadWidth(approacher, partner))
                    listOf(
                        SocialCommand.WalkTo(
                            petId = approacher.petId,
                            walkState = walkState,
                            targetX = scene.stopX,
                            speedFactor = speedFactor,
                        ),
                    )
                }
            }

            SocialScene.PlayFightPhase.FIGHTING -> {
                if (now >= scene.fightEndMs) {
                    activeScene = null
                    scheduleCooldown(now)
                    listOf(
                        SocialCommand.SetFacingFlip(approacher.petId, false),
                        SocialCommand.SetFacingFlip(partner.petId, false),
                        SocialCommand.CancelSocial(approacher.petId, resumeAutonomous = true),
                        SocialCommand.CancelSocial(partner.petId, resumeAutonomous = true),
                    )
                } else if (now - scene.lastFrontSwapMs >= PLAY_FIGHT_Z_SWAP_MS) {
                    val nextApproacherInFront = !scene.approacherInFront
                    val frontId = if (nextApproacherInFront) approacher.petId else partner.petId
                    activeScene = scene.copy(
                        lastFrontSwapMs = now,
                        approacherInFront = nextApproacherInFront,
                    )
                    listOf(
                        SocialCommand.BringToFront(frontId),
                        SocialCommand.SpawnSparks(frontId, count = 3),
                    )
                } else {
                    emptyList()
                }
            }
        }
    }

    // ---- Scene 9: DUO_EASTER (Plan 2 combined overlay with ratio guard) ----

    private fun startDuoEaster(
        sceneKey: String,
        primary: CatSocialSnapshot,
        partner: CatSocialSnapshot,
        now: Long,
        durationMs: Long = DUO_EASTER_DURATION_MS,
    ): List<SocialCommand> {
        val avgScale = duoAverageScale(primary.scalePercent, partner.scalePercent)
        val minX = maxOf(primary.screenLeft, partner.screenLeft)
        val maxX = minOf(primary.screenRight, partner.screenRight).coerceAtLeast(minX)
        val centerX = ((primary.bodyCenterX + partner.bodyCenterX) * 0.5f).coerceIn(minX, maxX)
        val floorY = maxOf(primary.groundY + primary.heightPx, partner.groundY + partner.heightPx)
        val durationSec = durationMs / 1000f

        activeScene = SocialScene.DuoEaster(
            sceneKey = sceneKey,
            primaryId = primary.petId,
            partnerId = partner.petId,
            centerX = centerX,
            groundY = floorY,
            avgScale = avgScale,
            startedAtMs = now,
            endsAtMs = now + durationMs,
        )
        return listOf(
            SocialCommand.SetFacingFlip(primary.petId, false),
            SocialCommand.SetFacingFlip(partner.petId, false),
            SocialCommand.StartDuoEaster(
                sceneKey = sceneKey,
                primaryId = primary.petId,
                partnerId = partner.petId,
                centerX = centerX,
                groundY = floorY,
                avgScale = avgScale,
                durationSec = durationSec,
            ),
        )
    }

    private fun tickDuoEaster(
        scene: SocialScene.DuoEaster,
        byId: Map<String, CatSocialSnapshot>,
        now: Long,
    ): List<SocialCommand> {
        val primary = byId[scene.primaryId]
        val partner = byId[scene.partnerId]

        val abortReason = when {
            primary == null || partner == null -> "missing"
            primary.isDragging || partner.isDragging -> "drag"
            !primary.visible || !partner.visible || primary.isHiddenAtEdge || partner.isHiddenAtEdge -> "hidden"
            primary.scalePercent <= 0 || partner.scalePercent <= 0 -> "zero_scale"
            !canTriggerDuoEaster(primary.scalePercent, partner.scalePercent, duoMinScaleRatio, duoMaxScaleRatio) ->
                "scale_mismatch"
            !primary.isOnScreenActive || !partner.isOnScreenActive -> "unavailable"
            else -> null
        }
        if (abortReason != null) {
            return cancelAll(applyCooldown = true, endReason = abortReason)
        }

        if (now >= scene.endsAtMs) {
            activeScene = null
            scheduleCooldown(now)
            return listOf(
                SocialCommand.EndDuoEaster("timeout"),
                SocialCommand.SetFacingFlip(scene.primaryId, false),
                SocialCommand.SetFacingFlip(scene.partnerId, false),
                SocialCommand.CancelSocial(scene.primaryId, resumeAutonomous = true),
                SocialCommand.CancelSocial(scene.partnerId, resumeAutonomous = true),
            )
        }
        return emptyList()
    }

    // ---- Helpers ----

    private fun recordPatTimestamp(petId: String, now: Long): Int {
        val queue = patHistory.getOrPut(petId) { ArrayDeque() }
        while (queue.isNotEmpty() && (now - queue.first()) > JEALOUSY_PAT_WINDOW_MS) {
            queue.removeFirst()
        }
        queue.addLast(now)
        return queue.size
    }

    private fun scheduleCooldown(baseNowMs: Long = nowMs()) {
        val minMs = if (!customCooldown && isLateNight()) LATE_NIGHT_COOLDOWN_MIN_MS else effectiveCooldownMinMs
        val maxMs = if (!customCooldown && isLateNight()) LATE_NIGHT_COOLDOWN_MAX_MS else effectiveCooldownMaxMs
        val span = (maxMs - minMs).coerceAtLeast(0L)
        val jitter = if (span == 0L) 0L else rng.nextLong(span + 1L)
        cooldownUntilMs = baseNowMs + minMs + jitter
    }

    private fun isSameGroundBand(a: CatSocialSnapshot, b: CatSocialSnapshot): Boolean {
        val tol = maxOf(a.heightPx, b.heightPx) * 0.45f
        return abs(a.groundY - b.groundY) <= tol
    }

    private fun isBehindLeader(
        follower: CatSocialSnapshot,
        leader: CatSocialSnapshot,
        direction: Int,
    ): Boolean {
        return if (direction > 0) {
            follower.bodyCenterX < leader.bodyCenterX
        } else {
            follower.bodyCenterX > leader.bodyCenterX
        }
    }

    private fun avgHeadWidth(a: CatSocialSnapshot, b: CatSocialSnapshot): Float =
        ((a.headWidthPx + b.headWidthPx) * 0.5f).coerceAtLeast(16f)

    private fun computeFollowTargetX(
        leader: CatSocialSnapshot,
        follower: CatSocialSnapshot,
        direction: Int,
    ): Float {
        val gap = avgHeadWidth(leader, follower) * FOLLOW_GAP_HEAD_RATIO
        val maxLeft = maxOf(follower.screenLeft, follower.screenRight - follower.widthPx)
        val desiredX = if (direction > 0) {
            leader.bodyLeftX - gap - follower.widthPx * follower.bodyRightRatio
        } else {
            leader.bodyRightX + gap - follower.widthPx * follower.bodyLeftRatio
        }
        return desiredX.coerceIn(follower.screenLeft, maxLeft)
    }

    private fun shouldFlipToFace(selfCenterX: Float, targetCenterX: Float): Boolean =
        targetCenterX < selfCenterX

    private fun computeContactSpotX(
        anchorCat: CatSocialSnapshot,
        approacher: CatSocialSnapshot,
        overlapFrac: Float,
    ): Float? {
        val placeOnLeft = approacher.bodyCenterX <= anchorCat.bodyCenterX
        return computeContactAlignedX(
            moverWidthPx = approacher.widthPx,
            anchorX = anchorCat.x,
            anchorWidthPx = anchorCat.widthPx,
            placeOnLeft = placeOnLeft,
            overlapFrac = overlapFrac,
            minX = approacher.screenLeft,
            maxX = approacher.screenRight,
            moverBodyLeftRatio = approacher.bodyLeftRatio,
            moverBodyRightRatio = approacher.bodyRightRatio,
            anchorBodyLeftRatio = anchorCat.bodyLeftRatio,
            anchorBodyRightRatio = anchorCat.bodyRightRatio,
        )
    }

    private fun computePeekWatchX(
        hiddenCat: CatSocialSnapshot,
        watcher: CatSocialSnapshot,
        anchor: HideAnchor,
    ): Float {
        val maxLeft = maxOf(watcher.screenLeft, watcher.screenRight - watcher.widthPx)
        val margin = maxOf(watcher.widthPx * 0.75f, hiddenCat.widthPx + watcher.headWidthPx * 0.6f)
        val desiredX = if (anchor.isLeftSide) {
            watcher.screenLeft + margin
        } else {
            watcher.screenRight - watcher.widthPx - margin
        }
        return desiredX.coerceIn(watcher.screenLeft, maxLeft)
    }

    private fun chooseNapPose(sleeperState: String, availableStates: Set<String>): String = when {
        sleeperState in NAP_TRIGGER_STATES && sleeperState in availableStates -> sleeperState
        "sleep" in availableStates -> "sleep"
        "easter_sploot" in availableStates -> "easter_sploot"
        else -> "stand"
    }

    private fun choosePlayChaseFinishPose(availableStates: Set<String>): String {
        val candidates = PLAY_CHASE_FINISH_STATES.filter { it in availableStates }
        if (candidates.isEmpty()) return "stand"
        return candidates[rng.nextInt(candidates.size)]
    }

    private fun computeApproachSpeedFactor(distancePx: Float, headWidthPx: Float): Float {
        val slowRadius = headWidthPx * 1.5f
        return when {
            distancePx <= STOP_TOLERANCE_PX -> 0.4f
            distancePx < slowRadius -> 0.6f
            else -> 1.0f
        }
    }

    companion object {
        const val SCAN_INTERVAL_MS = 250L
        const val LEADER_MIN_WALK_MS = 1000L
        const val COOLDOWN_MIN_MS = 120_000L
        const val COOLDOWN_MAX_MS = 240_000L
        const val LATE_NIGHT_COOLDOWN_MIN_MS = 180_000L
        const val LATE_NIGHT_COOLDOWN_MAX_MS = 360_000L
        const val INITIAL_QUIET_MIN_MS = 45_000L
        const val INITIAL_QUIET_MAX_MS = 90_000L
        const val SPECTATE_WATCH_MS = 4_000L
        const val FEED_STEAL_LICK_CHANCE = 0.35f
        const val FEED_STEAL_LICK_MS = 1_500L
        const val FOLLOW_GAP_HEAD_RATIO = 0.75f
        const val SPECTATE_GAP_HEAD_RATIO = 0.65f

        const val NUZZLE_MAX_DISTANCE_DP = 220f
        const val NUZZLE_GAP_HEAD_RATIO = 0.25f
        const val NUZZLE_OVERLAP_FRAC = 0.18f
        const val NUZZLE_DURATION_MS = 4_500L
        const val NUZZLE_APPROACH_TIMEOUT_MS = 10_000L

        const val GROUP_NAP_GAP_HEAD_RATIO = 0.45f
        const val GROUP_NAP_OVERLAP_FRAC = 0.18f
        const val GROUP_NAP_MIN_MS = 90_000L
        const val GROUP_NAP_MAX_MS = 180_000L
        const val GROUP_NAP_APPROACH_TIMEOUT_MS = 12_000L

        const val FEED_SPECTATE_OVERLAP_FRAC = 0.08f

        const val JEALOUSY_PAT_WINDOW_MS = 8_000L
        const val JEALOUSY_PAT_THRESHOLD = 3
        const val JEALOUSY_SULK_DURATION_MS = 2_500L

        const val PLAY_CHASE_MIN_MOOD = 80
        const val PLAY_CHASE_MIN_MS = 4_000L
        const val PLAY_CHASE_MAX_MS = 6_000L
        const val PLAY_CHASE_SPEED_FACTOR = 1.4f

        const val PLAY_FIGHT_OVERLAP_FRAC = 0.18f
        const val PLAY_FIGHT_DURATION_MS = 4_500L
        const val PLAY_FIGHT_Z_SWAP_MS = 800L
        const val PLAY_FIGHT_APPROACH_TIMEOUT_MS = 10_000L

        const val DUO_EASTER_DURATION_MS = 7_000L
        const val DEFAULT_DUO_EASTER_PROBABILITY = 1.0f
        const val DEFAULT_DUO_MIN_SCALE_RATIO = 0.75f
        const val DEFAULT_DUO_MAX_SCALE_RATIO = 1.35f

        const val PEEK_PLAY_HOLD_MS = 1_800L
        const val PEEK_PLAY_APPROACH_TIMEOUT_MS = 12_000L

        const val STOP_TOLERANCE_PX = 10f

        fun canTriggerDuoEaster(
            scalePctA: Int,
            scalePctB: Int,
            minRatio: Float = DEFAULT_DUO_MIN_SCALE_RATIO,
            maxRatio: Float = DEFAULT_DUO_MAX_SCALE_RATIO,
        ): Boolean {
            if (scalePctA <= 0 || scalePctB <= 0) return false
            val ratio = scalePctA.toFloat() / scalePctB.toFloat()
            return ratio in minRatio..maxRatio
        }

        fun duoAverageScale(scalePctA: Int, scalePctB: Int): Float =
            ((scalePctA + scalePctB) * 0.5f) / 100f

        fun computeContactAlignedX(
            moverWidthPx: Float,
            anchorX: Float,
            anchorWidthPx: Float,
            placeOnLeft: Boolean,
            overlapFrac: Float,
            minX: Float,
            maxX: Float,
            moverBodyLeftRatio: Float = 0f,
            moverBodyRightRatio: Float = 1f,
            anchorBodyLeftRatio: Float = 0f,
            anchorBodyRightRatio: Float = 1f,
        ): Float? {
            if (moverWidthPx <= 0f || anchorWidthPx <= 0f) return null
            if ((maxX - minX) < moverWidthPx) return null
            val mLeftOff = moverWidthPx * moverBodyLeftRatio.coerceIn(0f, 0.45f)
            val mRightOff = moverWidthPx * moverBodyRightRatio.coerceIn(0.55f, 1f)
            val aLeft = anchorX + anchorWidthPx * anchorBodyLeftRatio.coerceIn(0f, 0.45f)
            val aRight = anchorX + anchorWidthPx * anchorBodyRightRatio.coerceIn(0.55f, 1f)
            val moverBodyW = (mRightOff - mLeftOff).coerceAtLeast(moverWidthPx * 0.35f)
            val anchorBodyW = (aRight - aLeft).coerceAtLeast(anchorWidthPx * 0.35f)
            val overlap = minOf(moverBodyW, anchorBodyW) * overlapFrac.coerceIn(0f, 0.45f)
            val leftCandidate = (aLeft + overlap) - mRightOff
            val rightCandidate = (aRight - overlap) - mLeftOff

            val leftFits = leftCandidate >= minX && (leftCandidate + moverWidthPx) <= maxX
            val rightFits = rightCandidate >= minX && (rightCandidate + moverWidthPx) <= maxX

            return when {
                placeOnLeft && leftFits -> leftCandidate
                !placeOnLeft && rightFits -> rightCandidate
                leftFits -> leftCandidate
                rightFits -> rightCandidate
                else -> null
            }
        }

        val BUSY_SOCIAL_STATES: Set<String> = setOf(
            "sleep",
            "drag",
            "fall",
            "patpat",
            "feed",
            "sulk",
        )

        val NUZZLE_ELIGIBLE_STATES: Set<String> = setOf(
            "stand",
            "walk_left",
            "walk_right",
        )

        val NAP_TRIGGER_STATES: Set<String> = setOf(
            "sleep",
            "easter_sploot",
        )

        val PLAY_CHASE_FINISH_STATES: List<String> = listOf(
            "easter_sploot",
            "easter_belly",
        )

        val DEFAULT_AVAILABLE_STATES: Set<String> = setOf(
            "stand",
            "walk_left",
            "walk_right",
            "patpat",
            "sleep",
            "feed",
            "sulk",
            "easter_sploot",
            "easter_belly",
            "easter_pillow",
        )
    }
}
