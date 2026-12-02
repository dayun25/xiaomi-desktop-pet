package com.xiaomi.desktoppet.engine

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
) {
    val bodyLeftX: Float get() = x + widthPx * bodyLeftRatio
    val bodyRightX: Float get() = x + widthPx * bodyRightRatio
    val bodyCenterX: Float get() = (bodyLeftX + bodyRightX) * 0.5f
    val bodyWidthPx: Float get() = (bodyRightX - bodyLeftX).coerceAtLeast(widthPx * 0.4f)
    val headWidthPx: Float get() = (bodyWidthPx * 0.42f).coerceAtLeast(16f)

    val isEffectivelyVisible: Boolean get() = visible && scalePercent > 0

    val isIdleForSocial: Boolean
        get() = isEffectivelyVisible &&
            !isDragging &&
            !isHiddenAtEdge &&
            !isInGame &&
            state !in SocialCoordinator.BUSY_SOCIAL_STATES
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
    ) : SocialCommand

    data class CancelSocial(
        val petId: String,
        val resumeAutonomous: Boolean = true,
    ) : SocialCommand
}

class SocialCoordinator(
    private val nowMs: () -> Long = { System.currentTimeMillis() },
    private val rng: Random = Random.Default,
) {
    var activeScene: SocialScene? = null
        private set

    var cooldownUntilMs: Long = 0L
        private set

    private var lastScanMs: Long = Long.MIN_VALUE

    fun isParticipant(petId: String): Boolean = when (val scene = activeScene) {
        is SocialScene.FollowWalk -> scene.leaderId == petId || scene.followerId == petId
        is SocialScene.FeedingSpectate -> scene.fedPetId == petId || scene.spectatorId == petId
        null -> false
    }

    fun isControlledFollower(petId: String): Boolean = when (val scene = activeScene) {
        is SocialScene.FollowWalk -> scene.followerId == petId
        is SocialScene.FeedingSpectate -> scene.spectatorId == petId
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
                    // Follower was directly grabbed/tapped/hidden; user owns it now.
                    listOf(SocialCommand.CancelSocial(scene.followerId, resumeAutonomous = false))
                } else {
                    // Leader was interrupted; release follower back to autonomous.
                    listOf(SocialCommand.CancelSocial(scene.followerId, resumeAutonomous = true))
                }
            }

            is SocialScene.FeedingSpectate -> {
                if (petId != scene.fedPetId && petId != scene.spectatorId) return emptyList()
                activeScene = null
                if (petId == scene.spectatorId) {
                    // User tapped/dragged/hid the spectator -> hand control to user immediately.
                    listOf(SocialCommand.CancelSocial(scene.spectatorId, resumeAutonomous = false))
                } else {
                    listOf(SocialCommand.CancelSocial(scene.spectatorId, resumeAutonomous = true))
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
        if (!fed.isEffectivelyVisible || fed.isDragging || fed.isHiddenAtEdge || fed.isInGame) {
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

        val stopX = computeSpectateStopX(fed, candidate) ?: return commands
        val distance = abs(candidate.x - stopX)
        if (distance <= STOP_TOLERANCE_PX) {
            activeScene = SocialScene.FeedingSpectate(
                fedPetId = fedPetId,
                spectatorId = candidate.petId,
                stopX = stopX,
                phase = SocialScene.SpectatePhase.WATCHING,
                watchEndMs = now + SPECTATE_WATCH_MS,
            )
            commands.add(SocialCommand.StopAndPose(candidate.petId, "stand"))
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
            null -> Unit
        }

        if (now < cooldownUntilMs) return emptyList()
        if (lastScanMs != Long.MIN_VALUE && (now - lastScanMs) < SCAN_INTERVAL_MS) {
            return emptyList()
        }
        lastScanMs = now

        return tryStartFollowWalk(cats, now)
    }

    private fun tryStartFollowWalk(
        cats: List<CatSocialSnapshot>,
        now: Long,
    ): List<SocialCommand> {
        if (cats.size < 2) return emptyList()

        for (leader in cats) {
            if (!leader.isEffectivelyVisible || leader.isDragging || leader.isHiddenAtEdge || leader.isInGame) {
                continue
            }
            val dir = when (leader.state) {
                "walk_right" -> 1
                "walk_left" -> -1
                else -> 0
            }
            if (dir == 0) continue

            val walkStart = leader.walkStartMs ?: continue
            if ((now - walkStart) < LEADER_MIN_WALK_MS) continue

            // Leader must still have room ahead in travel direction.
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
            !leader.isEffectivelyVisible || !follower.isEffectivelyVisible ||
            leader.isDragging || follower.isDragging ||
            leader.isHiddenAtEdge || follower.isHiddenAtEdge ||
            leader.isInGame || follower.isInGame ||
            !isSameGroundBand(leader, follower)
        ) {
            return cancelAll(applyCooldown = true)
        }

        // Leader turned around -> immediate natural dispersion.
        if (
            (scene.direction > 0 && leader.state == "walk_left") ||
            (scene.direction < 0 && leader.state == "walk_right")
        ) {
            return cancelAll(applyCooldown = true)
        }

        // Leader hit edge while walking -> scatter cleanly.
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
            // Leader stopped; follower finishes closing to target gap and stops cleanly.
            if (signedForwardDelta <= STOP_TOLERANCE_PX) {
                activeScene = null
                scheduleCooldown()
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

        // Leader still walking; follower maintains gap behind leader and slows when near.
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

    private fun tickFeedingSpectate(
        scene: SocialScene.FeedingSpectate,
        byId: Map<String, CatSocialSnapshot>,
        now: Long,
    ): List<SocialCommand> {
        val fed = byId[scene.fedPetId]
        val spectator = byId[scene.spectatorId]

        if (
            fed == null || spectator == null ||
            !fed.isEffectivelyVisible || !spectator.isEffectivelyVisible ||
            fed.isDragging || spectator.isDragging ||
            fed.isHiddenAtEdge || spectator.isHiddenAtEdge ||
            fed.isInGame || spectator.isInGame
        ) {
            return cancelAll(applyCooldown = false)
        }

        return when (scene.phase) {
            SocialScene.SpectatePhase.APPROACHING -> {
                val dist = abs(spectator.x - scene.stopX)
                if (dist <= STOP_TOLERANCE_PX) {
                    activeScene = scene.copy(
                        phase = SocialScene.SpectatePhase.WATCHING,
                        watchEndMs = now + SPECTATE_WATCH_MS,
                    )
                    listOf(SocialCommand.StopAndPose(spectator.petId, "stand"))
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
                } else {
                    emptyList()
                }
            }
        }
    }

    private fun scheduleCooldown() {
        val span = (COOLDOWN_MAX_MS - COOLDOWN_MIN_MS).coerceAtLeast(1L)
        cooldownUntilMs = nowMs() + COOLDOWN_MIN_MS + rng.nextLong(span + 1L)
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

    private fun computeSpectateStopX(
        fed: CatSocialSnapshot,
        spectator: CatSocialSnapshot,
    ): Float? {
        val gap = avgHeadWidth(fed, spectator) * SPECTATE_GAP_HEAD_RATIO
        val leftCandidateX = fed.bodyLeftX - gap - spectator.widthPx * spectator.bodyRightRatio
        val rightCandidateX = fed.bodyRightX + gap - spectator.widthPx * spectator.bodyLeftRatio

        val leftFits = leftCandidateX >= spectator.screenLeft &&
            (leftCandidateX + spectator.widthPx) <= spectator.screenRight
        val rightFits = rightCandidateX >= spectator.screenLeft &&
            (rightCandidateX + spectator.widthPx) <= spectator.screenRight

        val preferLeft = spectator.bodyCenterX <= fed.bodyCenterX
        return when {
            preferLeft && leftFits -> leftCandidateX
            !preferLeft && rightFits -> rightCandidateX
            leftFits -> leftCandidateX
            rightFits -> rightCandidateX
            else -> null // Insufficient room on either side -> abandon spectate
        }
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
        const val COOLDOWN_MIN_MS = 45_000L
        const val COOLDOWN_MAX_MS = 90_000L
        const val SPECTATE_WATCH_MS = 4000L
        const val FOLLOW_GAP_HEAD_RATIO = 0.75f
        const val SPECTATE_GAP_HEAD_RATIO = 0.65f
        const val STOP_TOLERANCE_PX = 10f

        val BUSY_SOCIAL_STATES: Set<String> = setOf(
            "sleep",
            "drag",
            "fall",
            "patpat",
            "feed",
            "sulk",
        )
    }
}
