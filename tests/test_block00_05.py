"""Comprehensive unit tests for Block 00, Block 05, Silhouette cache, and Block 06 Edge Hide."""

from __future__ import annotations

import json
import os
import random
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtGui import QColor, QImage

from app.behaviors import (
    REST_DURATION_RANGE,
    REST_STATE_NAMES,
    SLEEP_DURATION_RANGE,
    STAND_DURATION_RANGE,
    SULK_DURATION_SEC,
    WALK_DURATION_RANGE,
    BehaviorDecision,
    BehaviorScheduler,
    affection_response_level,
    resolve_missed_expiry,
    resolve_walk_edge_arrival,
    simulate_single_cat,
)
from app.config import (
    DEFAULT_SCALE_PCT,
    SCALE_PCT_MAX,
    SCALE_PCT_MIN,
    UserConfig,
    pct_to_scale,
    scale_to_pct,
)
from app.edge_hide import (
    ALL_ANCHORS,
    ANCHOR_BOTTOM_LEFT,
    ANCHOR_BOTTOM_RIGHT,
    ANCHOR_LEFT_EDGE,
    ANCHOR_RIGHT_EDGE,
    blocked_edges_for_screen,
    choose_nearest_free_anchor,
    compute_edge_hide_placement,
    should_snap_to_edge_on_drop,
)
from app.models import EASTER_STATE_NAMES, ManifestLoader, PetManifest, PetState, StateSpec
from app.silhouette import (
    DEFAULT_SILHOUETTE,
    SilhouetteMetrics,
    clear_silhouette_cache,
    compute_screen_body_rect,
    compute_state_silhouette,
    extract_cat_paw_image,
    get_manifest_silhouette,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ALL_STATES = (
    "stand",
    "walk_left",
    "walk_right",
    "patpat",
    "sleep",
    "drag",
    "fall",
    "feed",
    "sulk",
    "easter_sploot",
    "easter_belly",
    "easter_pillow",
)


# ---------------------------------------------------------------------------
# Block 00: Single-cat autonomous behavior
# ---------------------------------------------------------------------------


def test_block00_30min_deterministic_simulation_and_rhythm() -> None:
    min_x, max_x, width = 0.0, 1280.0, 184.0
    right_limit = max_x - width

    log_a = simulate_single_cat(
        duration_sec=1800.0,
        seed=42,
        available_states=ALL_STATES,
        pet_state=PetState(hunger=75, mood=70),
        min_x=min_x,
        max_x=max_x,
        width=width,
    )
    log_b = simulate_single_cat(
        duration_sec=1800.0,
        seed=42,
        available_states=ALL_STATES,
        pet_state=PetState(hunger=75, mood=70),
        min_x=min_x,
        max_x=max_x,
        width=width,
    )

    assert log_a == log_b
    assert len(log_a) >= 4
    assert log_a[0].start_sec == pytest.approx(0.0)
    assert log_a[-1].end_sec == pytest.approx(1800.0)

    # Every interval is monotonic, continuous, and x remains strictly within screen bounds.
    prev_end = 0.0
    for rec in log_a:
        assert rec.start_sec == pytest.approx(prev_end, abs=1e-3)
        assert rec.end_sec >= rec.start_sec
        assert min_x <= rec.x <= right_limit
        # Dict-style access also works on SimulationRecord
        assert rec["state"] == rec.state
        prev_end = rec.end_sec

    # Aggregate over several fixed seeds to verify full minute-scale durations & extensions.
    all_records = []
    for seed in (42, 7, 13, 99, 2026):
        all_records.extend(
            simulate_single_cat(
                duration_sec=1800.0,
                seed=seed,
                available_states=ALL_STATES,
                pet_state=PetState(hunger=75, mood=70),
                min_x=min_x,
                max_x=max_x,
                width=width,
            )
        )

    full_sleeps = [
        r.end_sec - r.start_sec
        for r in all_records
        if r.state == "sleep" and r.reason != "simulation_end"
    ]
    full_rests = [
        r.end_sec - r.start_sec
        for r in all_records
        if r.state in REST_STATE_NAMES and r.reason != "simulation_end"
    ]
    full_stands = [
        r.end_sec - r.start_sec
        for r in all_records
        if r.state == "stand" and r.reason != "simulation_end"
    ]
    walks = [r for r in all_records if r.state in ("walk_left", "walk_right")]

    assert full_sleeps and all(
        SLEEP_DURATION_RANGE[0] - 1e-3 <= d <= SLEEP_DURATION_RANGE[1] + 1e-3
        for d in full_sleeps
    )
    assert full_rests and all(
        REST_DURATION_RANGE[0] - 1e-3 <= d <= REST_DURATION_RANGE[1] + 1e-3
        for d in full_rests
    )
    assert full_stands and all(
        STAND_DURATION_RANGE[0] - 1e-3 <= d <= STAND_DURATION_RANGE[1] + 1e-3
        for d in full_stands
    )
    assert walks
    assert any(r.extended for r in all_records)


def test_block00_finite_successors_extend_current_and_rest_fallbacks() -> None:
    scheduler = BehaviorScheduler(available_states=ALL_STATES, rng=random.Random(123))
    pet = PetState(hunger=70, mood=70)

    # Sleep only stays sleep (extend_current=True) or wakes to stand.
    sleep_decisions = [scheduler.next_decision("sleep", pet) for _ in range(120)]
    assert {d.next_state for d in sleep_decisions} == {"sleep", "stand"}
    for d in sleep_decisions:
        if d.next_state == "sleep":
            assert d.extend_current is True
            assert SLEEP_DURATION_RANGE[0] <= d.duration_sec <= SLEEP_DURATION_RANGE[1]
        else:
            assert d.extend_current is False
            assert STAND_DURATION_RANGE[0] <= d.duration_sec <= STAND_DURATION_RANGE[1]

    # Relaxing rest stays in the SAME rest pose, falls asleep directly, or sits up to stand.
    rest_decisions = [scheduler.next_decision("easter_sploot", pet) for _ in range(150)]
    assert {d.next_state for d in rest_decisions} == {"easter_sploot", "sleep", "stand"}
    assert all(d.next_state not in ("easter_belly", "easter_pillow") for d in rest_decisions)
    for d in rest_decisions:
        if d.next_state == "easter_sploot":
            assert d.extend_current is True
            assert REST_DURATION_RANGE[0] <= d.duration_sec <= REST_DURATION_RANGE[1]
        else:
            assert d.extend_current is False

    # Walk ends in stand or easter_sploot (quiet rest).
    walk_decisions = [scheduler.next_decision("walk_right", pet) for _ in range(100)]
    assert {d.next_state for d in walk_decisions} == {"stand", "easter_sploot"}
    assert all(not d.extend_current for d in walk_decisions)

    # Transient interactions (patpat, feed, sulk) return to stand and reschedule.
    for transient in ("patpat", "feed", "sulk"):
        dec = scheduler.next_decision(transient, pet)
        assert dec.next_state == "stand"
        assert dec.extend_current is False
        assert STAND_DURATION_RANGE[0] <= dec.duration_sec <= STAND_DURATION_RANGE[1]
    assert scheduler.sample_duration("sulk") == pytest.approx(SULK_DURATION_SEC)

    # Missing rest states fall back cleanly to available rest / sleep / stand.
    no_rest_scheduler = BehaviorScheduler(
        available_states=("stand", "walk_left", "walk_right", "sleep"),
        rng=random.Random(5),
    )
    for _ in range(60):
        dec = no_rest_scheduler.next_decision("stand", pet)
        assert dec.next_state in {"stand", "walk_left", "walk_right", "sleep"}
        dec_walk = no_rest_scheduler.next_decision("walk_left", pet)
        assert dec_walk.next_state in {"stand", "sleep"}


def test_block00_walk_bounds_target_reachability_and_edge_arrival() -> None:
    scheduler = BehaviorScheduler(available_states=ALL_STATES, rng=random.Random(17))
    pet = PetState(hunger=85, mood=90)
    min_x, max_x, width = 0.0, 1280.0, 184.0
    right_limit = max_x - width

    # Near left edge (room_left = 10 < max(40, width * 0.35)), walks must go right.
    near_left_walks = []
    for _ in range(200):
        dec = scheduler.next_decision(
            "stand",
            pet,
            min_x=min_x,
            max_x=max_x,
            current_x=10.0,
            width=width,
            walk_speed_px_s=45.0,
        )
        if dec.next_state in ("walk_left", "walk_right"):
            near_left_walks.append(dec)
            assert dec.next_state == "walk_right"
            assert dec.target_x is not None
            assert 10.0 <= dec.target_x <= right_limit
            assert dec.target_x - 10.0 <= dec.duration_sec * 45.0 + 1e-6
    assert near_left_walks

    # Near right edge (room_right = 5), walks must go left.
    near_right_walks = []
    for _ in range(200):
        dec = scheduler.next_decision(
            "stand",
            pet,
            min_x=min_x,
            max_x=max_x,
            current_x=right_limit - 5.0,
            width=width,
            walk_speed_px_s=45.0,
        )
        if dec.next_state in ("walk_left", "walk_right"):
            near_right_walks.append(dec)
            assert dec.next_state == "walk_left"
            assert dec.target_x is not None
            assert min_x <= dec.target_x <= right_limit - 5.0
            assert (right_limit - 5.0) - dec.target_x <= dec.duration_sec * 45.0 + 1e-6
    assert near_right_walks

    # Edge arrival settles into stand or easter_sploot instead of immediate bounce.
    settled = {
        resolve_walk_edge_arrival("walk_left", -12.0, width, min_x, max_x, random.Random(i))[0]
        for i in range(40)
    }
    assert settled == {"stand", "easter_sploot"}
    state_r, x_r = BehaviorScheduler.resolve_walk_edge_arrival(
        "walk_right", right_limit + 25.0, width, min_x, max_x, random.Random(3)
    )
    assert state_r in {"stand", "easter_sploot"}
    assert x_r == pytest.approx(right_limit)

    # Backward-compatible resolve_walk_boundary still reverses at edges.
    rev_state, rev_x = BehaviorScheduler.resolve_walk_boundary("walk_left", -5.0, 184, 0, 1280)
    assert (rev_state, rev_x) == ("walk_right", 0.0)


def test_block00_hunger_and_mood_threshold_weights_and_affection() -> None:
    sched_h34 = BehaviorScheduler(available_states=ALL_STATES, rng=random.Random(77))
    sched_h35 = BehaviorScheduler(available_states=ALL_STATES, rng=random.Random(77))

    pet_h34 = PetState(hunger=34, mood=70)
    pet_h35 = PetState(hunger=35, mood=70)

    w_h34 = sched_h34.candidate_weights("stand", pet_h34)
    w_h35 = sched_h35.candidate_weights("stand", pet_h35)

    # Hunger < 35 raises quiet waiting (stand + easter_sploot + sleep) and lowers walk weight.
    quiet_h34 = w_h34["stand"] + w_h34["easter_sploot"] + w_h34["sleep"]
    quiet_h35 = w_h35["stand"] + w_h35["easter_sploot"] + w_h35["sleep"]
    walk_h34 = w_h34["walk_left"] + w_h34["walk_right"]
    walk_h35 = w_h35["walk_left"] + w_h35["walk_right"]
    assert quiet_h34 > quiet_h35
    assert walk_h34 < walk_h35

    # Verify same-seed sampling reflects the weight shift.
    samples_h34 = [sched_h34.next_decision("stand", pet_h34).next_state for _ in range(400)]
    samples_h35 = [sched_h35.next_decision("stand", pet_h35).next_state for _ in range(400)]
    assert sum(s in ("walk_left", "walk_right") for s in samples_h34) < sum(
        s in ("walk_left", "walk_right") for s in samples_h35
    )

    # Mood 79 vs 80: mood >= 80 increases walk exploration and easter_belly weight.
    sched_m79 = BehaviorScheduler(available_states=ALL_STATES, rng=random.Random(88))
    sched_m80 = BehaviorScheduler(available_states=ALL_STATES, rng=random.Random(88))
    pet_m79 = PetState(hunger=80, mood=79)
    pet_m80 = PetState(hunger=80, mood=80)

    w_m79 = sched_m79.candidate_weights("stand", pet_m79)
    w_m80 = sched_m80.candidate_weights("stand", pet_m80)
    assert (w_m80["walk_left"] + w_m80["walk_right"]) > (w_m79["walk_left"] + w_m79["walk_right"])
    assert w_m80["easter_belly"] > w_m79["easter_belly"]

    samples_m79 = [sched_m79.next_decision("stand", pet_m79).next_state for _ in range(400)]
    samples_m80 = [sched_m80.next_decision("stand", pet_m80).next_state for _ in range(400)]
    assert sum(s == "easter_belly" for s in samples_m80) > sum(
        s == "easter_belly" for s in samples_m79
    )

    # Affection response richness levels 1..3.
    assert affection_response_level(PetState(affection=0)) == 1
    assert affection_response_level(PetState(affection=29)) == 1
    assert affection_response_level(PetState(affection=30)) == 2
    assert affection_response_level(PetState(affection=79)) == 2
    assert affection_response_level(PetState(affection=80)) == 3
    assert affection_response_level(PetState(affection=500)) == 3


def test_block00_missed_expiry_single_decision_guard() -> None:
    now_box = [1000.0]
    scheduler = BehaviorScheduler(
        available_states=ALL_STATES,
        rng=random.Random(11),
        clock=lambda: now_box[0],
    )
    pet = PetState(hunger=75, mood=75)

    next_expiry = scheduler.compute_next_expiry(120.0)
    assert next_expiry == pytest.approx(1120.0)
    assert resolve_missed_expiry(1119.5, next_expiry) is False
    assert resolve_missed_expiry(1120.0, next_expiry) is True

    # Simulate computer sleep: clock jumps forward by 4 hours (14400s).
    now_box[0] = 15520.0
    assert resolve_missed_expiry(now_box[0], next_expiry) is True

    decision, refreshed_expiry = scheduler.consume_if_due("stand", pet, next_expiry)
    assert isinstance(decision, BehaviorDecision)
    assert refreshed_expiry == pytest.approx(now_box[0] + decision.duration_sec)
    assert refreshed_expiry > now_box[0]

    # Immediate second check executes ZERO catch-up decisions.
    second_decision, second_expiry = scheduler.consume_if_due(
        decision.next_state, pet, refreshed_expiry
    )
    assert second_decision is None
    assert second_expiry == refreshed_expiry


# ---------------------------------------------------------------------------
# Block 05 + Block 07 Config: 0%..200% sizing, migration, low_disturbance_mode
# ---------------------------------------------------------------------------


def test_block05_all_201_scale_percentages_roundtrip(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"

    for pct in range(SCALE_PCT_MIN, SCALE_PCT_MAX + 1):
        cfg = UserConfig()
        stored_pct = cfg.set_pet_scale_pct("xiaomi", pct)
        assert stored_pct == pct
        assert cfg.get_pet_scale_pct("xiaomi") == pct
        assert cfg.get_pet_scale("xiaomi") == pytest.approx(pct / 100.0, abs=1e-9)

        cfg.save(cfg_path)
        reloaded = UserConfig.load(cfg_path)
        assert reloaded.get_pet_scale_pct("xiaomi") == pct
        assert reloaded.get_pet_scale("xiaomi") == pytest.approx(pct / 100.0, abs=1e-9)


def test_block05_scale_helpers_and_legacy_migration(tmp_path: Path) -> None:
    assert scale_to_pct(0) == 0
    assert scale_to_pct(0.0) == 0
    assert scale_to_pct(0.5) == 50
    assert scale_to_pct(0.72) == 72
    assert scale_to_pct(0.9) == 90
    assert scale_to_pct(1.1) == 110
    assert scale_to_pct(0.734) == 73
    assert scale_to_pct(2.0) == 200
    assert scale_to_pct(3.0) == 200
    assert scale_to_pct(-0.5) == 0
    assert scale_to_pct(None) == DEFAULT_SCALE_PCT
    assert scale_to_pct(True) == DEFAULT_SCALE_PCT
    assert scale_to_pct("invalid") == DEFAULT_SCALE_PCT
    assert scale_to_pct(float("nan")) == DEFAULT_SCALE_PCT

    assert pct_to_scale(0) == 0.0
    assert pct_to_scale(72) == 0.72
    assert pct_to_scale(200) == 2.0
    assert pct_to_scale(250) == 2.0
    assert pct_to_scale(-10) == 0.0
    assert pct_to_scale(None) == 0.72

    # Legacy config.json migration (old scales, custom precision, out-of-range)
    legacy_payload = {
        "scale": 0.9,
        "always_on_top": True,
        "pets": {
            "xiaomi": {"visible": True, "scale": 0.734},
            "xiaohui": {"visible": False, "scale": 2.5},
            "tiny": {"visible": True, "scale": 0.1},
            "zero_cat": {"visible": True, "scale": 0.0},
            "neg_cat": {"visible": True, "scale": -0.3},
        },
    }
    cfg_path = tmp_path / "legacy_config.json"
    cfg_path.write_text(json.dumps(legacy_payload), encoding="utf-8")

    migrated = UserConfig.load(cfg_path)
    assert migrated.scale == pytest.approx(0.9)
    assert migrated.get_pet_scale_pct("xiaomi") == 73
    assert migrated.get_pet_scale_pct("xiaohui") == 200
    assert migrated.is_pet_visible("xiaohui") is False
    assert migrated.get_pet_scale_pct("tiny") == 10
    assert migrated.get_pet_scale_pct("zero_cat") == 0
    assert migrated.get_pet_scale("zero_cat") == 0.0
    assert migrated.is_pet_visible("zero_cat") is True
    assert migrated.get_pet_scale_pct("neg_cat") == 0


def test_block05_zero_scale_independence_hide_anchor_and_low_disturbance(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg = UserConfig()
    assert cfg.low_disturbance_mode is False

    # Configure xiaomi and xiaohui independently, including 0% preserving visible flag.
    cfg.set_pet_visible("xiaomi", True)
    cfg.set_pet_scale_pct("xiaomi", 0)
    cfg.set_pet_hide_anchor("xiaomi", ANCHOR_LEFT_EDGE)

    cfg.set_pet_visible("xiaohui", False)
    cfg.set_pet_scale_pct("xiaohui", 137)
    cfg.set_pet_hide_anchor("xiaohui", ANCHOR_BOTTOM_RIGHT)

    cfg.low_disturbance_mode = True
    cfg.save(cfg_path)

    reloaded = UserConfig.load(cfg_path)
    assert reloaded.low_disturbance_mode is True
    assert reloaded.get_pet_scale_pct("xiaomi") == 0
    assert reloaded.get_pet_scale("xiaomi") == 0.0
    assert reloaded.is_pet_visible("xiaomi") is True
    assert reloaded.get_pet_hide_anchor("xiaomi") == ANCHOR_LEFT_EDGE

    # xiaohui stays completely independent from xiaomi's 0% scale
    assert reloaded.get_pet_scale_pct("xiaohui") == 137
    assert reloaded.get_pet_scale("xiaohui") == pytest.approx(1.37)
    assert reloaded.is_pet_visible("xiaohui") is False
    assert reloaded.get_pet_hide_anchor("xiaohui") == ANCHOR_BOTTOM_RIGHT

    # Unconfigured third cat gets default 72%, NOT xiaomi's 0%
    assert reloaded.get_pet_scale_pct("unconfigured_cat") == DEFAULT_SCALE_PCT
    assert reloaded.get_pet_scale("unconfigured_cat") == pytest.approx(0.72)

    # Clearing hide anchor removes it cleanly
    reloaded.set_pet_hide_anchor("xiaomi", None)
    assert reloaded.get_pet_hide_anchor("xiaomi") is None


# ---------------------------------------------------------------------------
# Silhouette cache & paw crop helper
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "manifest_rel",
    ["assets/manifest.json", "assets/pets/xiaohui/manifest.json"],
)
def test_silhouette_real_manifests_and_paw_extraction(manifest_rel: str) -> None:
    clear_silhouette_cache()
    manifest = ManifestLoader.load(PROJECT_ROOT / manifest_rel)

    for state_name in ("stand", "walk_left", "walk_right", "sleep", "easter_sploot", "drag"):
        metrics = get_manifest_silhouette(manifest, state_name)
        assert 0.0 <= metrics.left_frac < metrics.right_frac <= 1.0
        assert 0.0 <= metrics.top_frac < metrics.bottom_frac <= 1.0
        assert metrics.head_width_frac > 0.0
        assert metrics.head_width_frac <= metrics.width_frac + 1e-6

        px, py = metrics.paw_anchor_frac
        assert metrics.left_frac <= px <= metrics.right_frac
        assert metrics.top_frac <= py <= metrics.bottom_frac

    # Cache hit returns identical object on repeated lookup
    spec = manifest.resolve_state("walk_right")
    m1 = compute_state_silhouette(spec.frames, canvas_size=manifest.canvas_size)
    m2 = compute_state_silhouette(spec.frames, canvas_size=manifest.canvas_size)
    assert m1 is m2

    # Screen body rect maps normalized metrics accurately
    rect = compute_screen_body_rect(100.0, 200.0, 10.0, 5.0, 200.0, 200.0, m1)
    assert rect == pytest.approx(
        (
            110.0 + 200.0 * m1.left_frac,
            205.0 + 200.0 * m1.top_frac,
            110.0 + 200.0 * m1.right_frac,
            205.0 + 200.0 * m1.bottom_frac,
        )
    )

    # Paw extraction produces non-null RGBA QImage with opaque fur pixels for both directions
    for facing_right in (True, False):
        paw = extract_cat_paw_image(manifest, facing_right=facing_right)
        assert isinstance(paw, QImage)
        assert not paw.isNull()
        assert paw.width() >= 16 and paw.height() >= 12
        center_alpha = paw.pixelColor(paw.width() // 2, paw.height() // 2).alpha()
        assert center_alpha >= 180


def test_silhouette_fallbacks_and_shadow_trimming(tmp_path: Path) -> None:
    clear_silhouette_cache()

    # Empty / missing frames return safe default fallback
    assert compute_state_silhouette([]) == DEFAULT_SILHOUETTE
    assert compute_state_silhouette([tmp_path / "missing.png"]) == DEFAULT_SILHOUETTE

    # Synthetic sprite with opaque body + faint contact shadow at bottom
    sprite_path = tmp_path / "cat_shadow.png"
    img = QImage(100, 100, QImage.Format.Format_RGBA8888)
    img.fill(QColor(0, 0, 0, 0))
    for y in range(20, 80):
        for x in range(30, 70):
            img.setPixelColor(x, y, QColor(200, 170, 140, 255))
    # Faint shadow band (alpha 60 and alpha 145) below y=80
    for y in range(80, 92):
        alpha = 145 if y < 85 else 60
        for x in range(25, 75):
            img.setPixelColor(x, y, QColor(30, 30, 30, alpha))
    assert img.save(str(sprite_path), "PNG")

    metrics = compute_state_silhouette([sprite_path], canvas_size=(100, 100))
    assert metrics.left_frac == pytest.approx(0.30, abs=0.02)
    assert metrics.right_frac == pytest.approx(0.70, abs=0.02)
    assert metrics.top_frac == pytest.approx(0.20, abs=0.02)
    assert metrics.bottom_frac == pytest.approx(0.80, abs=0.02)

    # Paw fallback when manifest frame file is missing
    broken_manifest = PetManifest(
        version=1,
        pet_name="测试猫",
        canvas_size=(128, 128),
        default_scale=0.72,
        icon=None,
        states={
            "stand": StateSpec(
                name="stand",
                label="发呆",
                frames=(tmp_path / "does_not_exist.png",),
            )
        },
        assets_dir=tmp_path,
    )
    fallback_paw = extract_cat_paw_image(broken_manifest, facing_right=True)
    assert not fallback_paw.isNull()
    assert fallback_paw.pixelColor(fallback_paw.width() // 2, fallback_paw.height() // 2).alpha() > 180


# ---------------------------------------------------------------------------
# Block 06: Edge & Corner Hide pure geometry
# ---------------------------------------------------------------------------


def test_edge_hide_all_four_anchors_and_tight_mask() -> None:
    avail = (0, 0, 1920, 1040)
    win_w, win_h = 200, 200
    body = SilhouetteMetrics(
        left_frac=0.25,
        top_frac=0.35,
        right_frac=0.75,
        bottom_frac=0.95,
        head_width_frac=0.22,
        paw_anchor_frac=(0.70, 0.90),
    )

    for anchor in ALL_ANCHORS:
        p = compute_edge_hide_placement(
            anchor,
            avail_rect=avail,
            win_w=win_w,
            win_h=win_h,
            body_metrics=body,
            hide_fraction=0.5,
            peek=False,
            min_exposed_px=24,
        )
        lx, ly, lw, lh = p.visible_rect_local

        # Local mask strictly inside window and tightly cropped (no full-window transparent padding)
        assert 0 <= lx and lx + lw <= win_w
        assert 0 <= ly and ly + lh <= win_h
        assert lw > 0 and lh > 0
        assert lw < win_w and lh < win_h

        # Exposed rect in screen coordinates strictly inside avail_rect
        scr_x0 = p.window_x + lx
        scr_y0 = p.window_y + ly
        scr_x1 = scr_x0 + lw
        scr_y1 = scr_y0 + lh
        assert avail[0] <= scr_x0 < scr_x1 <= avail[0] + avail[2]
        assert avail[1] <= scr_y0 < scr_y1 <= avail[1] + avail[3]

        if anchor in (ANCHOR_LEFT_EDGE, ANCHOR_RIGHT_EDGE):
            assert p.recommended_state == "stand"
            assert 0.45 <= p.exposed_ratio <= 0.55
            assert lw >= 24
        else:
            assert p.recommended_state == "sleep"
            assert p.exposed_ratio == pytest.approx(1.0, abs=0.02)


def test_edge_hide_peek_shift_and_extreme_scales() -> None:
    avail = (0, 0, 1920, 1040)
    body = SilhouetteMetrics(0.20, 0.30, 0.80, 0.95, 0.25, (0.75, 0.90))

    # Left edge: peek shifts window right (more visible)
    left_tucked = compute_edge_hide_placement(
        ANCHOR_LEFT_EDGE, avail_rect=avail, win_w=200, win_h=200, body_metrics=body, peek=False
    )
    left_peek = compute_edge_hide_placement(
        ANCHOR_LEFT_EDGE, avail_rect=avail, win_w=200, win_h=200, body_metrics=body, peek=True
    )
    assert left_peek.window_x > left_tucked.window_x
    assert left_peek.exposed_ratio > left_tucked.exposed_ratio
    assert left_peek.exposed_ratio == pytest.approx(0.78, abs=0.03)

    # Right edge: peek shifts window left (more visible)
    right_tucked = compute_edge_hide_placement(
        ANCHOR_RIGHT_EDGE, avail_rect=avail, win_w=200, win_h=200, body_metrics=body, peek=False
    )
    right_peek = compute_edge_hide_placement(
        ANCHOR_RIGHT_EDGE, avail_rect=avail, win_w=200, win_h=200, body_metrics=body, peek=True
    )
    assert right_peek.window_x < right_tucked.window_x
    assert right_peek.exposed_ratio > right_tucked.exposed_ratio

    # 1% tiny sizing: full tiny body stays inside avail_rect with valid mask
    tiny_p = compute_edge_hide_placement(
        ANCHOR_LEFT_EDGE, avail_rect=avail, win_w=3, win_h=3, body_metrics=body, min_exposed_px=24
    )
    tx, ty, tw, th = tiny_p.visible_rect_local
    assert tw >= 1 and th >= 1
    assert avail[0] <= tiny_p.window_x + tx and tiny_p.window_x + tx + tw <= avail[0] + avail[2]
    assert tiny_p.exposed_ratio == pytest.approx(1.0, abs=0.05)

    # 200% huge sizing: identifiable half-body exposed (>= 100px) and strictly inside avail_rect
    big_p = compute_edge_hide_placement(
        ANCHOR_RIGHT_EDGE, avail_rect=avail, win_w=512, win_h=512, body_metrics=body, min_exposed_px=24
    )
    bx, by, bw, bh = big_p.visible_rect_local
    assert bw >= 120
    assert avail[0] <= big_p.window_x + bx and big_p.window_x + bx + bw <= avail[0] + avail[2]
    assert avail[1] <= big_p.window_y + by and big_p.window_y + by + bh <= avail[1] + avail[3]


def test_edge_hide_multimonitor_seams_decrowding_and_drop_snap() -> None:
    left_scr = (0, 0, 1920, 1080)
    mid_scr = (1920, 0, 1920, 1080)
    right_scr = (3840, 0, 1920, 1080)
    all_3 = [left_scr, mid_scr, right_scr]

    assert blocked_edges_for_screen(left_scr, all_3) == {"right"}
    assert blocked_edges_for_screen(mid_scr, all_3) == {"left", "right"}
    assert blocked_edges_for_screen(right_scr, all_3) == {"left"}
    assert blocked_edges_for_screen(left_scr, [left_scr]) == set()

    # On right_scr, left edge is a seam -> cat near left chooses right side instead
    anchor_r = choose_nearest_free_anchor(
        3900.0, 500.0, right_scr, occupied_anchors=set(), blocked_edges={"left"}
    )
    assert anchor_r in (ANCHOR_RIGHT_EDGE, ANCHOR_BOTTOM_RIGHT)

    # On mid_scr, both seams blocked -> falls back to nearest safe bottom corner
    anchor_mid = choose_nearest_free_anchor(
        2100.0, 600.0, mid_scr, occupied_anchors=set(), blocked_edges={"left", "right"}
    )
    assert anchor_mid == ANCHOR_BOTTOM_LEFT

    # Multi-cat de-crowding: cat 1 holds bottom_right -> cat 2 prefers other free corner
    anchor_cat2 = choose_nearest_free_anchor(
        1800.0,
        980.0,
        left_scr,
        occupied_anchors={ANCHOR_BOTTOM_RIGHT},
        prefer_corner=True,
    )
    assert anchor_cat2 == ANCHOR_BOTTOM_LEFT

    # Drop snap uses visible silhouette, respects threshold and blocked seams
    body = SilhouetteMetrics(0.25, 0.20, 0.75, 0.95, 0.25, (0.70, 0.90))
    # Window x = -40 with body_left = 50 -> visible body left is at screen x = 10 (<= 24)
    assert (
        should_snap_to_edge_on_drop(-40, 200, body, left_scr, blocked_edges=set(), threshold_px=24)
        == ANCHOR_LEFT_EDGE
    )
    # Blocked left seam suppresses snap
    assert (
        should_snap_to_edge_on_drop(
            -40, 200, body, left_scr, blocked_edges={"left"}, threshold_px=24
        )
        is None
    )
    # Right edge snap: win_x = 1760, body_right = 150 -> screen body right = 1910 (dist=10 <= 24)
    assert (
        should_snap_to_edge_on_drop(1760, 200, body, left_scr, blocked_edges=set(), threshold_px=24)
        == ANCHOR_RIGHT_EDGE
    )
    # Center of screen -> no snap
    assert should_snap_to_edge_on_drop(860, 200, body, left_scr, threshold_px=24) is None
