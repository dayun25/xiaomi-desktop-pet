package com.xiaomi.desktoppet.engine

import com.xiaomi.desktoppet.model.HideAnchor
import kotlin.math.abs
import kotlin.random.Random

data class CatSocialSnapshot(
    val petId: String,
    val visible: Boolean,
    val scalePercent: Int,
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
}

class SocialCoordinator(
    private val nowMs: () -> Long = { System.currentTimeMillis() },
    private val rng: Random = Random.Default,
    cooldownMinMs: Long = COOLDOWN_MIN_MS,
    cooldownMaxMs: Long = COOLDOWN_MAX_MS,
    private val feedStealLickChance: Float = FEED_STEAL_LICK_CHANCE,
) {
    private val effectiveCooldownMinMs: Long = cooldownMinMs.coerceAtLeast(0L)
    private val effectiveCooldownMaxMs: Long = cooldownMaxMs.coerceAtLeast(effectiveCooldownMinMs)

    var activeScene: SocialScene? = null
        private set

    var cooldownUntilMs: Long = 0L
        private set

    private var lastScanMs: Long = Long.MIN_VALUE
    private val patHistory = LinkedHashMap<String, ArrayDeque<Long>>()

    fun isParticipant(petId: String): Boolean = when (val scene = activeScene) {
        is SocialScene.FollowWalk -> scene.leaderId == petId || scene.followerId == petId
        is SocialScene.FeedingSpectate -> scene.fedPetId == petId || scene.spectatorId == petId
        is SocialScene.Nuzzle -> scene.approacherId == petId || scene.partnerId == petId
        is SocialScene.GroupNap -> scene.sleeperId == petId || scene.partnerId == petId
        is SocialScene.Jealousy -> scene.favoredId == petId || scene.sulkerId == petId
        is SocialScene.PlayChase -> scene.runnerId == petId || scene.chaserId == petId
        is SocialScene.PeekPlay -> scene.hiddenPetId == petId || scene.watcherId == petId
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
        null -> false
    }

    fun cancelAll(applyCooldown: Boolean = false): List<SocialCommand> {
        val scene = activeScene ?: return emptyList()
        activeScene = null
        if (applyCooldown) {
            scheduleCooldown()
        }
        return when (scene) {
            is SocialScene.FollowWalk -> listOf(
                SocialCommand.CancelSocial(scene.followerId, resumeAutonomous = true),
            )
            is SocialScene.FeedingSpectate -> listOf(
                SocialCommand.CancelSocial(scene.spectatorId, resumeAutonomous = true),
            )
            is SocialScene.Nuzzle -> listOf(
                SocialCommand.CancelSocial(scene.approacherId, resumeAutonomous = true),
                SocialCommand.CancelSocial(scene.partnerId, resumeAutonomous = true),
            )
            is SocialScene.GroupNap -> listOf(
                SocialCommand.CancelSocial(scene.partnerId, resumeAutonomous = true),
            )
            is SocialScene.Jealousy -> listOf(
                SocialCommand.CancelSocial(scene.sulkerId, resumeAutonomous = true),
            )
            is SocialScene.PlayChase -> listOf(
                SocialCommand.CancelSocial(scene.runnerId, resumeAutonomous = true),
                SocialCommand.CancelSocial(scene.chaserId, resumeAutonomous = true),
            )
            is SocialScene.PeekPlay -> listOf(
                SocialCommand.CancelSocial(scene.watcherId, resumeAutonomous = true),
            )
        }
    }

    fun onUserInterrupt(petId: String): List<SocialCommand> {
        val scene = activeScene ?: return emptyList()
        return when (scene) {
            is SocialScene.FollowWalk -> {
                if (petId != scene.leaderId && petId != scene.followerId) return emptyList()
                activeScene = null
                scheduleCooldown()
                if (petId == scene.followerId) {
                    listOf(SocialCommand.CancelSocial(scene.followerId, resumeAutonomous = false))
                } else {
                    listOf(SocialCommand.CancelSocial(scene.followerId, resumeAutonomous = true))
                }
            }

            is SocialScene.FeedingSpectate -> {
                if (petId != scene.fedPetId && petId != scene.spectatorId) return emptyList()
                activeScene = null
                if (petId == scene.spectatorId) {
                    listOf(SocialCommand.CancelSocial(scene.spectatorId, resumeAutonomous = false))
                } else {
                    listOf(SocialCommand.CancelSocial(scene.spectatorId, resumeAutonomous = true))
                }
            }

            is SocialScene.Nuzzle -> {
                if (petId != scene.approacherId && petId != scene.partnerId) return emptyList()
                activeScene = null
                scheduleCooldown()
                val otherId = if (petId == scene.approacherId) scene.partnerId else scene.approacherId
                listOf(
                    SocialCommand.CancelSocial(petId, resumeAutonomous = false),
                    SocialCommand.CancelSocial(otherId, resumeAutonomous = true),
                )
            }

            is SocialScene.GroupNap -> {
                if (petId != scene.sleeperId && petId != scene.partnerId) return emptyList()
                activeScene = null
                scheduleCooldown()
                if (petId == scene.partnerId) {
                    listOf(SocialCommand.CancelSocial(scene.partnerId, resumeAutonomous = false))
                } else {
                    listOf(SocialCommand.CancelSocial(scene.partnerId, resumeAutonomous = true))
                }
            }

            is SocialScene.Jealousy -> {
                if (petId != scene.favoredId && petId != scene.sulkerId) return emptyList()
                activeScene = null
                scheduleCooldown()
                if (petId == scene.sulkerId) {
                    listOf(SocialCommand.CancelSocial(scene.sulkerId, resumeAutonomous = false))
                } else {
                    listOf(SocialCommand.CancelSocial(scene.sulkerId, resumeAutonomous = true))
                }
            }

            is SocialScene.PlayChase -> {
                if (petId != scene.runnerId && petId != scene.chaserId) return emptyList()
                activeScene = null
                scheduleCooldown()
                val otherId = if (petId == scene.runnerId) scene.chaserId else scene.runnerId
                listOf(
                    SocialCommand.CancelSocial(petId, resumeAutonomous = false),
                    SocialCommand.CancelSocial(otherId, resumeAutonomous = true),
                )
            }

            is SocialScene.PeekPlay -> {
                if (petId != scene.hiddenPetId && petId != scene.watcherId) return emptyList()
                activeScene = null
                scheduleCooldown()
                if (petId == scene.watcherId) {
                    listOf(SocialCommand.CancelSocial(scene.watcherId, resumeAutonomous = false))
                } else {
                    listOf(SocialCommand.CancelSocial(scene.watcherId, resumeAutonomous = true))
                }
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

        val stopX = computeSideSpotX(fed, candidate, SPECTATE_GAP_HEAD_RATIO) ?: return commands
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
            return cancelAll(applyCooldown = false)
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

    fun tick(
        cats: List<CatSocialSnapshot>,
        lowDisturbanceMode: Boolean,
    ): List<SocialCommand> {
        if (lowDisturbanceMode) {
            return cancelAll(applyCooldown = false)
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
        val chasePair = findPlayChasePair(cats)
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
        val shouldLick = fed.state == "feed" &&
            "feed" in spectator.availableStates &&
            rng.nextFloat() < feedStealLickChance.coerceIn(0f, 1f)
        val watchEnd = now + SPECTATE_WATCH_MS
        val lickEnd = if (shouldLick) minOf(watchEnd, now + FEED_STEAL_LICK_MS) else 0L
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
            SocialCommand.StopAndPose(
                petId = spectator.petId,
                poseState = if (shouldLick) "feed" else "stand",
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
                    listOf(SocialCommand.CancelSocial(spectator.petId, resumeAutonomous = true))
                } else if (scene.didStealLick && scene.lickEndMs > 0L && now >= scene.lickEndMs) {
                    activeScene = scene.copy(lickEndMs = 0L)
                    listOf(SocialCommand.StopAndPose(spectator.petId, "stand"))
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
                    if (computeSideSpotX(b, a, NUZZLE_GAP_HEAD_RATIO) != null) {
                        return a to b
                    }
                    if (computeSideSpotX(a, b, NUZZLE_GAP_HEAD_RATIO) != null) {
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
    ): List<SocialCommand> {
        val stopX = computeSideSpotX(partner, approacher, NUZZLE_GAP_HEAD_RATIO) ?: return emptyList()
        val dist = abs(approacher.x - stopX)
        return if (dist <= STOP_TOLERANCE_PX) {
            beginNuzzling(approacher, partner, stopX, now)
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
    ): List<SocialCommand> {
        val durationSec = NUZZLE_DURATION_MS / 1000f
        activeScene = SocialScene.Nuzzle(
            approacherId = approacher.petId,
            partnerId = partner.petId,
            stopX = stopX,
            phase = SocialScene.NuzzlePhase.NUZZLING,
            startedAtMs = now,
            nuzzleEndMs = now + NUZZLE_DURATION_MS,
        )
        return listOf(
            SocialCommand.StopAndPose(approacher.petId, "patpat", durationSec = durationSec),
            SocialCommand.StopAndPose(partner.petId, "patpat", durationSec = durationSec),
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
        val stopX = computeSideSpotX(sleeper, partner, GROUP_NAP_GAP_HEAD_RATIO) ?: return emptyList()
        val napPose = chooseNapPose(sleeper.state, partner.availableStates)
        val span = (GROUP_NAP_MAX_MS - GROUP_NAP_MIN_MS).coerceAtLeast(1L)
        val napDurationMs = GROUP_NAP_MIN_MS + rng.nextLong(span + 1L)
        val dist = abs(partner.x - stopX)

        return if (dist <= STOP_TOLERANCE_PX) {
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
                    activeScene = scene.copy(
                        phase = SocialScene.GroupNapPhase.NAPPING,
                        napEndMs = now + scene.napDurationMs,
                    )
                    listOf(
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
                    listOf(SocialCommand.CancelSocial(partner.petId, resumeAutonomous = true))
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
        val span = (effectiveCooldownMaxMs - effectiveCooldownMinMs).coerceAtLeast(0L)
        val jitter = if (span == 0L) 0L else rng.nextLong(span + 1L)
        cooldownUntilMs = baseNowMs + effectiveCooldownMinMs + jitter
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

    private fun computeSideSpotX(
        anchorCat: CatSocialSnapshot,
        approacher: CatSocialSnapshot,
        gapHeadRatio: Float,
    ): Float? {
        val gap = avgHeadWidth(anchorCat, approacher) * gapHeadRatio
        val leftCandidateX = anchorCat.bodyLeftX - gap - approacher.widthPx * approacher.bodyRightRatio
        val rightCandidateX = anchorCat.bodyRightX + gap - approacher.widthPx * approacher.bodyLeftRatio

        val leftFits = leftCandidateX >= approacher.screenLeft &&
            (leftCandidateX + approacher.widthPx) <= approacher.screenRight
        val rightFits = rightCandidateX >= approacher.screenLeft &&
            (rightCandidateX + approacher.widthPx) <= approacher.screenRight

        val preferLeft = approacher.bodyCenterX <= anchorCat.bodyCenterX
        return when {
            preferLeft && leftFits -> leftCandidateX
            !preferLeft && rightFits -> rightCandidateX
            leftFits -> leftCandidateX
            rightFits -> rightCandidateX
            else -> null
        }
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
        const val COOLDOWN_MIN_MS = 20_000L
        const val COOLDOWN_MAX_MS = 45_000L
        const val SPECTATE_WATCH_MS = 4_000L
        const val FEED_STEAL_LICK_CHANCE = 0.35f
        const val FEED_STEAL_LICK_MS = 1_500L
        const val FOLLOW_GAP_HEAD_RATIO = 0.75f
        const val SPECTATE_GAP_HEAD_RATIO = 0.65f

        const val NUZZLE_MAX_DISTANCE_DP = 220f
        const val NUZZLE_GAP_HEAD_RATIO = 0.25f
        const val NUZZLE_DURATION_MS = 3_000L
        const val NUZZLE_APPROACH_TIMEOUT_MS = 10_000L

        const val GROUP_NAP_GAP_HEAD_RATIO = 0.45f
        const val GROUP_NAP_MIN_MS = 20_000L
        const val GROUP_NAP_MAX_MS = 35_000L
        const val GROUP_NAP_APPROACH_TIMEOUT_MS = 12_000L

        const val JEALOUSY_PAT_WINDOW_MS = 8_000L
        const val JEALOUSY_PAT_THRESHOLD = 3
        const val JEALOUSY_SULK_DURATION_MS = 2_500L

        const val PLAY_CHASE_MIN_MOOD = 80
        const val PLAY_CHASE_MIN_MS = 4_000L
        const val PLAY_CHASE_MAX_MS = 6_000L
        const val PLAY_CHASE_SPEED_FACTOR = 1.4f

        const val PEEK_PLAY_HOLD_MS = 1_800L
        const val PEEK_PLAY_APPROACH_TIMEOUT_MS = 12_000L

        const val STOP_TOLERANCE_PX = 10f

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
