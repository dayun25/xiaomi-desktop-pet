"""End-to-end integration tests for Wave 2 Desktop Hub v1.4.0 wiring."""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QImage, QKeyEvent, QMouseEvent, QPainter, QStandardItemModel
from PyQt6.QtWidgets import QApplication

from app.accessories import CompanionStats
from app.behaviors import BehaviorScheduler
from app.config import AppPaths, UserConfig
from app.context_awareness import DayPeriod
from app.edge_hide import ANCHOR_RIGHT_EDGE
from app.manager_window import PetCenterWindow
from app.models import PetState
from app.pet_manager import PetManager
from app.tray_and_tools import TrayAndMenuController
from app.updater import InstallTarget, ReleaseInfo, UpdateCancelledError
from app.window_perch import ExternalWindowRect
from pipeline.make_placeholders import generate_placeholders
from scripts import package_apps


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _spin_events(app: QApplication, duration_ms: int) -> None:
    deadline = time.monotonic() + duration_ms / 1000.0
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)
    app.processEvents()


def _build_two_cat_hub(
    tmp_path: Path,
    *,
    with_duo: bool = True,
    with_sfx: bool = True,
) -> tuple[AppPaths, UserConfig]:
    assets_dir = tmp_path / "assets"
    generate_placeholders(assets_dir)
    xiaohui_dir = assets_dir / "pets" / "xiaohui"
    generate_placeholders(xiaohui_dir)
    mpath = xiaohui_dir / "manifest.json"
    mdata = json.loads(mpath.read_text(encoding="utf-8"))
    mdata["pet_name"] = "小灰"
    mpath.write_text(json.dumps(mdata, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest_a = assets_dir / "manifest.json"

    if with_duo:
        duo_dir = assets_dir / "duo"
        duo_dir.mkdir(parents=True, exist_ok=True)
        for name in ("duo_groom_0.png", "duo_groom_1.png"):
            Image.new("RGBA", (384, 256), (210, 175, 140, 255)).save(
                duo_dir / name, format="PNG"
            )
        (duo_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "canvas_size": [384, 256],
                    "min_scale_ratio": 0.85,
                    "max_scale_ratio": 1.15,
                    "scenes": {
                        "duo_groom": {
                            "label": "双猫舔毛",
                            "fps": 5,
                            "loop": True,
                            "duration_sec": 4.0,
                            "hearts": True,
                            "frames": ["duo_groom_0.png", "duo_groom_1.png"],
                        }
                    },
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    if with_sfx:
        sfx_dir = assets_dir / "sfx"
        sfx_dir.mkdir(parents=True, exist_ok=True)
        for ev in ("purr", "meow_soft", "crunch", "bell_soft"):
            (sfx_dir / f"{ev}.wav").write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    paths = AppPaths(
        project_root=tmp_path,
        manifest_path=manifest_a,
        data_dir=data_dir,
        config_path=data_dir / "config.json",
        state_path=data_dir / "state.json",
        log_path=data_dir / "app.log",
    )
    cfg = UserConfig()
    cfg.set_pet_scale_pct("xiaomi", 80)
    cfg.set_pet_scale_pct("xiaohui", 82)
    cfg.save(paths.config_path)
    return paths, cfg


def _mouse_event(
    event_type: QEvent.Type,
    local_pos: QPoint,
    global_pos: QPoint,
    button: Qt.MouseButton,
    buttons: Qt.MouseButton,
) -> QMouseEvent:
    return QMouseEvent(
        event_type,
        QPointF(local_pos),
        QPointF(global_pos),
        button,
        buttons,
        Qt.KeyboardModifier.NoModifier,
    )


def test_v140_config_persistence_and_legacy_backcompat(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        json.dumps({"scale": 0.72, "always_on_top": True, "pets": {"xiaomi": {"visible": True}}}),
        encoding="utf-8",
    )

    loaded = UserConfig.load(cfg_path)
    assert loaded.touch_interactive is True
    assert loaded.window_perch_enabled is True
    assert loaded.auto_hide_fullscreen is True
    assert loaded.sound_fx_enabled is False
    assert loaded.get_pet_accessory_id("xiaomi") == "none"
    assert loaded.get_companion_stats().total_pats == 0

    loaded.touch_interactive = False
    loaded.window_perch_enabled = False
    loaded.auto_hide_fullscreen = False
    loaded.sound_fx_enabled = True
    loaded.set_pet_accessory_id("xiaomi", "bow")
    loaded.set_pet_accessory_id("xiaohui", "crown")
    stats = loaded.get_companion_stats().record_interaction("pat", today="2026-12-03")
    stats = stats.record_interaction("feed", today="2026-12-03")
    loaded.set_companion_stats(stats)
    loaded.save(cfg_path)

    reloaded = UserConfig.load(cfg_path)
    assert reloaded.touch_interactive is False
    assert reloaded.window_perch_enabled is False
    assert reloaded.auto_hide_fullscreen is False
    assert reloaded.sound_fx_enabled is True
    assert reloaded.get_pet_accessory_id("xiaomi") == "bow"
    assert reloaded.get_pet_accessory_id("xiaohui") == "crown"
    reloaded_stats = reloaded.get_companion_stats()
    assert reloaded_stats.total_pats == 1
    assert reloaded_stats.total_feeds == 1
    assert reloaded_stats.today_date == "2026-12-03"


def test_v140_context_awareness_day_period_weights_in_scheduler() -> None:
    pet = PetState(hunger=75, mood=70)
    all_states = ("stand", "walk_left", "walk_right", "sleep", "easter_sploot")
    sched_night = BehaviorScheduler(
        available_states=all_states,
        now_provider=lambda: datetime(2026, 12, 3, 1, 30),
    )
    sched_day = BehaviorScheduler(
        available_states=all_states,
        now_provider=lambda: datetime(2026, 12, 3, 14, 0),
    )
    sched_morning = BehaviorScheduler(
        available_states=all_states,
        now_provider=lambda: datetime(2026, 12, 3, 8, 0),
    )

    w_night = sched_night.candidate_weights("stand", pet)
    w_day = sched_day.candidate_weights("stand", pet)
    w_morning = sched_morning.candidate_weights("stand", pet)

    assert w_night["sleep"] > w_day["sleep"] * 2.0
    assert (w_night["walk_left"] + w_night["walk_right"]) < (
        w_day["walk_left"] + w_day["walk_right"]
    )
    assert (w_morning["walk_left"] + w_morning["walk_right"]) > (
        w_day["walk_left"] + w_day["walk_right"]
    )
    # Explicit day_period override also works cleanly
    w_override = sched_day.candidate_weights("stand", pet, day_period=DayPeriod.LATE_NIGHT)
    assert w_override["sleep"] == pytest.approx(w_night["sleep"])


def test_v140_click_through_sync_across_pet_and_duo_windows(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    paths, cfg = _build_two_cat_hub(tmp_path)
    mgr = PetManager(paths, cfg)
    mgr.load_all()
    mgr.show_initial_pets()
    mgr.social.stop()
    primary = mgr.primary_window()
    assert primary is not None
    center = PetCenterWindow(mgr)
    tray = TrayAndMenuController(
        primary,
        pet_manager=mgr,
        open_manager_callback=center.open_management_tab,
        autostart_getter=lambda: False,
        autostart_setter=lambda _v: True,
    )
    try:
        assert mgr.duo_window is not None
        assert tray._touch_interactive_action.isChecked() is True
        assert tray._tray_touch_interactive_toggle_action is not None
        assert tray._tray_touch_interactive_toggle_action.text() == "🐾 关闭互动"
        assert tray._pet_touch_interactive_toggle_action is not None
        assert tray._pet_touch_interactive_toggle_action.text() == "🐾 关闭互动"
        # Tray menu must be global (no specific cat header or single-cat feed/pose items)
        tray_top_texts = [a.text() for a in tray.menu.actions() if not a.isSeparator() and a.isVisible()]
        assert not any("当前猫咪" in t for t in tray_top_texts)
        assert not any("喂食" in t for t in tray_top_texts)
        assert not any("切换姿势" in t for t in tray_top_texts)
        assert not any("饰品" in t for t in tray_top_texts)
        settings_visible_texts = [
            a.text() for a in tray._settings_menu.actions() if not a.isSeparator() and a.isVisible()
        ]
        assert not any("互动" in t or "交互" in t for t in settings_visible_texts)
        # Clicking "🐱 猫咪管理中心" opens & restores PetCenterWindow cleanly
        center.hide()
        assert center.isVisible() is False
        tray._open_manager_action.trigger()
        assert center.isVisible() is True
        # Normal close hides without quitting; force_close accepts closeEvent so app.quit() is never vetoed
        from PyQt6.QtGui import QCloseEvent

        normal_ev = QCloseEvent()
        center.closeEvent(normal_ev)
        assert normal_ev.isAccepted() is False
        assert center.isVisible() is False
        center.open_management_tab()
        assert center.isVisible() is True
        center.force_close()
        force_ev = QCloseEvent()
        center.closeEvent(force_ev)
        assert force_ev.isAccepted() is True
        # Per-cat context menu focuses on the specific cat without global startup/update clutter
        tray._active_window = mgr.windows["xiaohui"]
        tray._sync_active_pet_actions()
        pet_top_texts = [a.text() for a in tray.pet_menu.actions() if not a.isSeparator() and a.isVisible()]
        assert any("小灰" in t for t in pet_top_texts)
        assert any("喂食" in t for t in pet_top_texts)
        assert any("切换姿势" in t for t in pet_top_texts)
        assert not any("开机自动启动" in t for t in pet_top_texts)
        assert not any("检查更新" in t for t in pet_top_texts)
        assert not any("退出全部桌宠" in t for t in pet_top_texts)
        assert center.management_page.touch_interactive_btn.text() == "🐾 关闭互动"
        for win in mgr.windows.values():
            assert win.is_click_through is False
            assert not bool(win.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        assert mgr.duo_window.is_click_through is False

        # Uncheck "允许点击交互" -> click-through enabled on all PetWindows + DuoSceneWindow
        tray._touch_interactive_action.setChecked(False)
        assert cfg.touch_interactive is False
        assert tray._tray_touch_interactive_toggle_action.text() == "🐾 允许互动"
        assert tray._pet_touch_interactive_toggle_action.text() == "🐾 允许互动"
        assert center.management_page.touch_interactive_btn.text() == "🐾 允许互动"
        assert UserConfig.load(paths.config_path).touch_interactive is False
        for win in mgr.windows.values():
            assert win.is_click_through is True
            assert bool(win.windowFlags() & Qt.WindowType.WindowTransparentForInput)
            assert bool(win.windowFlags() & Qt.WindowType.FramelessWindowHint)
            assert bool(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
            assert win.isVisible() is True
        assert mgr.duo_window.is_click_through is True
        assert bool(mgr.duo_window.windowFlags() & Qt.WindowType.WindowTransparentForInput)

        # Re-enable interaction cleanly removes click-through
        tray._touch_interactive_action.setChecked(True)
        assert cfg.touch_interactive is True
        assert center.management_page.touch_interactive_btn.text() == "🐾 关闭互动"
        for win in mgr.windows.values():
            assert win.is_click_through is False
            assert not bool(win.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        assert mgr.duo_window.is_click_through is False
    finally:
        center.close()
        tray.cleanup()
        mgr.cleanup()


def test_v140_same_side_edge_hide_staggers_vertically_without_overlap(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    paths, cfg = _build_two_cat_hub(tmp_path)
    mgr = PetManager(paths, cfg)
    mgr.load_all()
    mgr.show_initial_pets()
    mgr.social.stop()
    try:
        xiaomi = mgr.windows["xiaomi"]
        xiaohui = mgr.windows["xiaohui"]
        avail = xiaomi._current_screen_geometry()
        right_side_x = avail.right() - xiaomi.width() - 60
        same_y = avail.top() + 360
        xiaomi._set_position(right_side_x, same_y)
        xiaohui._set_position(right_side_x - 30, same_y)

        # Both cats near right half hide on ANCHOR_RIGHT_EDGE without kicking one across the screen!
        anchor_a = mgr.hide_pet_at_edge("xiaomi", animate=False)
        anchor_b = mgr.hide_pet_at_edge("xiaohui", animate=False)
        assert anchor_a == ANCHOR_RIGHT_EDGE
        assert anchor_b == ANCHOR_RIGHT_EDGE

        top_a, bot_a = xiaomi.y(), xiaomi.y() + xiaomi.height()
        top_b, bot_b = xiaohui.y(), xiaohui.y() + xiaohui.height()
        # Non-overlapping with >= 12px gap
        assert bot_a + 12 <= top_b or bot_b + 12 <= top_a
    finally:
        mgr.cleanup()


def test_v140_duo_easter_150ms_crossfade_enter_and_exit(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    paths, cfg = _build_two_cat_hub(tmp_path)
    mgr = PetManager(paths, cfg)
    mgr.load_all()
    mgr.show_initial_pets()
    mgr.social.stop()
    try:
        xiaomi = mgr.windows["xiaomi"]
        xiaohui = mgr.windows["xiaohui"]
        assert mgr.duo_window is not None
        avail = xiaomi._current_screen_geometry()
        xiaomi._set_position(420.0, xiaomi._ground_y_for(avail))
        xiaohui._set_position(610.0, xiaohui._ground_y_for(avail))

        # Enter duo with 150ms crossfade: Duo fades in (starts near 0), solo cats fade out
        assert mgr.start_duo_easter_scene("duo_groom", "xiaomi", "xiaohui", duration_sec=4.0) is True
        assert mgr.duo_window.is_active is True
        assert mgr.duo_window.isVisible() is True
        assert mgr.duo_window._fade_anim is not None
        assert xiaomi._fade_anim is not None
        assert xiaohui._fade_anim is not None

        _spin_events(qapp, 230)
        assert mgr.duo_window.windowOpacity() == pytest.approx(1.0, abs=0.05)
        assert xiaomi.isVisible() is False
        assert xiaohui.isVisible() is False

        # Exit duo with 150ms crossfade: Duo fades out while solo cats fade in simultaneously
        mgr.stop_duo_easter_scene("completed", fade_duration_ms=150)
        assert mgr.duo_window.is_active is False
        assert mgr.duo_window._fade_anim is not None
        assert xiaomi.isVisible() is True
        assert xiaohui.isVisible() is True
        assert xiaomi._fade_anim is not None
        assert xiaohui._fade_anim is not None

        _spin_events(qapp, 230)
        assert mgr.duo_window.isVisible() is False
        assert xiaomi.isVisible() is True
        assert xiaohui.isVisible() is True
        assert xiaomi.windowOpacity() == pytest.approx(1.0, abs=0.05)
        assert xiaohui.windowOpacity() == pytest.approx(1.0, abs=0.05)
    finally:
        mgr.cleanup()


def test_v140_window_perch_drop_follow_and_fallback_to_fall(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    paths, cfg = _build_two_cat_hub(tmp_path)
    mgr = PetManager(paths, cfg)
    mgr.load_all()
    mgr.show_initial_pets()
    mgr.social.stop()
    try:
        xiaomi = mgr.windows["xiaomi"]
        avail = xiaomi._current_screen_geometry()
        ext_box = [
            ExternalWindowRect(
                hwnd=999001,
                title="Browser",
                left=avail.left() + 200,
                top=avail.top() + 340,
                right=avail.left() + 900,
                bottom=avail.top() + 720,
            )
        ]
        xiaomi._external_windows_provider = lambda: list(ext_box)

        # Drag cat so feet land right on top edge of external window (y + h == 340)
        start_x = avail.left() + 360
        start_y = avail.top() + 340 - xiaomi.height()
        xiaomi._set_position(start_x, start_y)
        xiaomi._left_pressed = True
        xiaomi._dragging = True
        xiaomi.set_state("drag")
        # Align feet with window top after drag resize
        xiaomi._set_position(start_x, avail.top() + 340 - xiaomi.height())

        xiaomi.mouseReleaseEvent(
            _mouse_event(
                QEvent.Type.MouseButtonRelease,
                QPoint(10, 10),
                QPoint(start_x + 10, xiaomi.y() + 10),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
            )
        )
        assert xiaomi.is_perched is True
        assert xiaomi.perch_state is not None
        assert xiaomi.perch_state.hwnd == 999001
        assert xiaomi.y() + xiaomi.height() == avail.top() + 340
        assert xiaomi.current_state == "stand"

        # Move external window -> step_perch_follow moves cat with it
        ext_box[0] = ExternalWindowRect(
            hwnd=999001,
            title="Browser",
            left=avail.left() + 260,
            top=avail.top() + 390,
            right=avail.left() + 960,
            bottom=avail.top() + 770,
        )
        assert xiaomi.step_perch_follow() is True
        assert xiaomi.y() + xiaomi.height() == avail.top() + 390

        # Target window closes/minimizes -> clears perch and enters fall
        ext_box.clear()
        assert xiaomi.step_perch_follow() is False
        assert xiaomi.is_perched is False
        assert xiaomi.current_state == "fall"

        # Disabling window_perch_enabled blocks perching
        ext_box.append(
            ExternalWindowRect(
                hwnd=999002,
                title="Editor",
                left=avail.left() + 200,
                top=avail.top() + 320,
                right=avail.left() + 900,
                bottom=avail.top() + 700,
            )
        )
        mgr.set_window_perch_enabled(False)
        xiaomi._set_position(avail.left() + 360, avail.top() + 320 - xiaomi.height())
        assert xiaomi.try_perch_on_drop() is False
    finally:
        mgr.cleanup()


def test_v140_feather_wand_dual_cat_chase_sfx_and_stats(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    paths, cfg = _build_two_cat_hub(tmp_path)
    cfg.sound_fx_enabled = True
    mgr = PetManager(paths, cfg)
    mgr.load_all()
    mgr.show_initial_pets()
    mgr.social.stop()

    played_sfx: list[str] = []
    mgr.sound_fx._backend_play = lambda p: (played_sfx.append(p.stem), True)[1]
    mgr.sound_fx.cooldown_sec = 0.0
    try:
        xiaomi = mgr.windows["xiaomi"]
        xiaohui = mgr.windows["xiaohui"]
        avail = xiaomi._current_screen_geometry()
        ground_y = xiaomi._ground_y_for(avail)
        xiaomi._set_position(avail.left() + 260, ground_y)
        xiaohui._set_position(avail.left() + 680, ground_y)

        ok, err = mgr.start_feather_wand_chase()
        assert ok is True and err is None
        assert mgr.is_feather_wand_active is True
        assert mgr.feather_wand_overlay is not None
        assert mgr._dual_chase_coordinator is not None
        assert xiaomi.mouse_chase.wand_mode is True
        assert xiaomi.mouse_chase.continuous_mode is True
        assert xiaohui.mouse_chase.wand_mode is True

        # Step feather wand with target high above both cats -> flanking offsets assigned
        target_x = float(avail.left() + 470)
        target_y = float(avail.top() + 180)
        tip = mgr.step_feather_wand(0.02, (target_x, target_y))
        assert tip is not None
        assert xiaomi.mouse_chase.target_x_offset_px < 0.0
        assert xiaohui.mouse_chase.target_x_offset_px > 0.0

        # Simulate catch callback -> fluff burst + bell_soft/meow_soft SFX + companion_stats catch += 1
        mgr._on_feather_wand_catch("xiaomi", target_x, target_y)
        assert len(mgr.feather_wand_overlay.physics.particles) >= 5
        assert "bell_soft" in played_sfx
        assert mgr.companion_stats.total_catches == 1

        # Esc stops entire wand session cleanly and destroys overlay
        ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        xiaomi.keyPressEvent(ev)
        assert mgr.is_feather_wand_active is False
        assert mgr.feather_wand_overlay is None
        assert xiaomi.mouse_chase.is_active is False
        assert xiaohui.mouse_chase.is_active is False

        # Global OS-level Esc poll also exits feather wand & standalone mouse chase without window focus
        ok2, err2 = mgr.start_feather_wand_chase(None)
        assert ok2 is True and err2 is None
        mgr._escape_key_poller = lambda: True
        mgr._on_feather_wand_tick()
        assert mgr.is_feather_wand_active is False
        assert xiaomi.mouse_chase.is_active is False
        assert xiaohui.mouse_chase.is_active is False

        ok3, err3 = xiaomi.start_mouse_chase()
        assert ok3 is True and err3 is None
        xiaomi._escape_key_poller = lambda: True
        xiaomi.step_physics(0.02)
        assert xiaomi.mouse_chase.is_active is False
    finally:
        mgr.cleanup()


def test_v140_fullscreen_dnd_poll_hides_and_restores_only_auto_hidden_cats(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    paths, cfg = _build_two_cat_hub(tmp_path)
    cfg.sound_fx_enabled = True
    mgr = PetManager(paths, cfg)
    mgr.load_all()
    mgr.show_initial_pets()
    mgr.social.stop()
    try:
        xiaomi = mgr.windows["xiaomi"]
        xiaohui = mgr.windows["xiaohui"]
        avail = xiaomi._current_screen_geometry()
        xiaomi._set_position(avail.right() - xiaomi.width() - 40, avail.top() + 360)
        xiaohui._set_position(avail.right() - xiaohui.width() - 80, avail.top() + 360)

        # Tick 1 fullscreen: debounced (not entered yet)
        st1 = mgr.poll_fullscreen_dnd(is_fullscreen=True)
        assert st1 is not None and st1.entered is False and st1.active is False
        assert xiaomi.hide_anchor is None
        assert mgr.sound_fx.low_disturbance is False

        # Tick 2 fullscreen: enters DND, both cats tuck to right edge with non-overlapping Y
        st2 = mgr.poll_fullscreen_dnd(is_fullscreen=True)
        assert st2 is not None and st2.entered is True and st2.active is True
        assert mgr.sound_fx.low_disturbance is True
        assert xiaomi.hide_anchor == ANCHOR_RIGHT_EDGE
        assert xiaohui.hide_anchor == ANCHOR_RIGHT_EDGE
        xiaomi.finish_hide_transition_immediately()
        xiaohui.finish_hide_transition_immediately()
        assert (
            xiaomi.y() + xiaomi.height() + 12 <= xiaohui.y()
            or xiaohui.y() + xiaohui.height() + 12 <= xiaomi.y()
        )

        # Exit fullscreen: immediately restores both cats and sound_fx.low_disturbance
        st3 = mgr.poll_fullscreen_dnd(is_fullscreen=False)
        assert st3 is not None and st3.exited is True and st3.active is False
        assert mgr.sound_fx.low_disturbance is False
        assert xiaomi.hide_anchor is None
        assert xiaohui.hide_anchor is None
    finally:
        mgr.cleanup()


def test_v140_accessories_stats_sfx_and_manager_window_ui(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    _ = qapp
    paths, cfg = _build_two_cat_hub(tmp_path)
    cfg.sound_fx_enabled = True
    mgr = PetManager(paths, cfg)
    mgr.load_all()
    mgr.show_initial_pets()
    mgr.social.stop()

    played_sfx: list[str] = []
    mgr.sound_fx._backend_play = lambda p: (played_sfx.append(p.stem), True)[1]
    mgr.sound_fx.cooldown_sec = 0.0

    center = PetCenterWindow(pet_manager=mgr)
    primary = mgr.primary_window()
    assert primary is not None
    tray = TrayAndMenuController(
        primary,
        pet_manager=mgr,
        autostart_getter=lambda: False,
        autostart_setter=lambda _v: True,
    )
    try:
        xiaomi = mgr.windows["xiaomi"]
        # Pat, feed, beg trigger stats + SFX
        xiaomi.pat()
        xiaomi.feed("fish")
        xiaomi.set_state("beg")
        assert played_sfx == ["purr", "crunch", "meow_soft"]
        assert mgr.companion_stats.total_pats == 1
        assert mgr.companion_stats.total_feeds == 1
        assert "摸头 1" in center.management_page.companion_detail_label.text()
        assert "喂食 1" in center.management_page.companion_detail_label.text()

        # Level 1 allows 'bow' but blocks Lv.3 'sunglasses'
        assert mgr.set_pet_accessory("xiaomi", "sunglasses") is False
        assert mgr.set_pet_accessory("xiaomi", "bow") is True
        assert xiaomi.accessory_id == "bow"
        assert UserConfig.load(paths.config_path).get_pet_accessory_id("xiaomi") == "bow"

        # Painting with accessory enabled renders cleanly onto an image
        xiaomi.set_state("stand")
        img = QImage(xiaomi.width(), xiaomi.height(), QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        xiaomi.render(img)

        # Manager card combo disables locked items (sunglasses = index 2)
        card = center.management_page._cards["xiaomi"]
        model = card.accessory_combo.model()
        assert isinstance(model, QStandardItemModel)
        assert model.item(1).isEnabled() is True   # bow (Lv.1)
        assert model.item(2).isEnabled() is False  # sunglasses (Lv.3)

        # Boost stats to Lv.3 (score >= 50) -> unlocks sunglasses in manager + tray
        high_stats = CompanionStats(
            first_seen_date="2026-12-01",
            total_pats=50,
            today_date="2026-12-03",
            today_pats=5,
        )
        mgr._companion_stats = high_stats
        mgr.config.set_companion_stats(high_stats)
        mgr.companion_stats_changed.emit()
        assert model.item(2).isEnabled() is True
        assert mgr.set_pet_accessory("xiaomi", "sunglasses") is True
        assert xiaomi.accessory_id == "sunglasses"
    finally:
        tray.cleanup()
        center.close()
        mgr.cleanup()


def test_v140_silent_background_update_download_and_tray_experience_toggles(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    paths, cfg = _build_two_cat_hub(tmp_path)
    mgr = PetManager(paths, cfg)
    mgr.load_all()
    mgr.show_initial_pets()
    mgr.social.stop()
    primary = mgr.primary_window()
    assert primary is not None

    autostart_state = [False]
    launched_calls: list[tuple[Path, Path, Any]] = []
    progress_gate = threading.Event()
    finish_gate = threading.Event()

    def fake_preparer(
        release: ReleaseInfo,
        *,
        progress_cb: Any = None,
        cancel_event: threading.Event | None = None,
    ) -> tuple[Path, Path, InstallTarget]:
        _ = release
        if progress_cb is not None:
            progress_cb(42 * 1024 * 1024, 100 * 1024 * 1024)
        progress_gate.set()
        finish_gate.wait(timeout=3.0)
        if cancel_event is not None and cancel_event.is_set():
            raise UpdateCancelledError("cancelled")
        stage = tmp_path / "stage"
        stage.mkdir(exist_ok=True)
        payload = stage / "payload"
        payload.mkdir(exist_ok=True)
        target = InstallTarget(
            platform_kind="windows",
            target_path=tmp_path,
            executable_name="小咪.exe",
            writable=True,
        )
        return (stage, payload, target)

    def fake_launcher(stage: Path, payload: Path, target: Any) -> Path:
        launched_calls.append((stage, payload, target))
        return stage / "apply_update.ps1"

    tray = TrayAndMenuController(
        primary,
        pet_manager=mgr,
        update_preparer=fake_preparer,
        update_launcher=fake_launcher,
        autostart_getter=lambda: autostart_state[0],
        autostart_setter=lambda enabled: (autostart_state.__setitem__(0, bool(enabled)), True)[1],
    )
    quit_emitted: list[bool] = []
    tray.quit_requested.connect(lambda: quit_emitted.append(True))
    try:
        # Verify no QProgressDialog exists anywhere on controller
        assert not hasattr(tray, "_update_progress_dialog")

        # Verify all experience toggles exist and persist cleanly
        tray._autostart_action.setChecked(True)
        assert autostart_state[0] is True
        tray._sound_fx_action.setChecked(True)
        assert mgr.sound_fx.enabled is True
        tray._window_perch_action.setChecked(False)
        assert cfg.window_perch_enabled is False
        tray._auto_hide_fullscreen_action.setChecked(False)
        assert cfg.auto_hide_fullscreen is False

        # Start non-blocking silent update download
        rel = ReleaseInfo(
            version="1.4.0",
            tag_name="v1.4.0",
            name="v1.4.0",
            notes="notes",
            published_at="",
            download_url="https://example.com/XiaoMi-Pet-v1.4.0-Windows-x64.zip",
            page_url="https://example.com/",
            asset_name="XiaoMi-Pet-v1.4.0-Windows-x64.zip",
        )
        tray._start_in_app_update(rel)
        assert progress_gate.wait(timeout=3.0)
        _spin_events(qapp, 60)

        assert tray._cancel_update_download_action.isVisible() is True
        assert "正在下载 v1.4.0" in tray._check_update_action.text()
        assert "42%" in tray._check_update_action.text()
        assert "正在下载 v1.4.0" in tray.tooltip_text()
        assert quit_emitted == []

        # Complete download -> pins "立即重启安装 v1.4.0" at top of menu without force-quitting
        finish_gate.set()
        deadline = time.monotonic() + 3.0
        while tray._staged_update is None and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.01)
        qapp.processEvents()

        assert tray._staged_update is not None
        assert tray._cancel_update_download_action.isVisible() is False
        assert tray._check_update_action.text() == "检查更新"
        assert tray._install_ready_update_action.isVisible() is True
        assert tray._install_ready_update_action.text() == "立即重启安装 v1.4.0"
        assert tray.menu.actions()[0] is tray._install_ready_update_action
        assert quit_emitted == []

        # Clicking "立即重启安装 v1.4.0" invokes update launcher and exits
        assert tray.apply_ready_update() is True
        assert len(launched_calls) == 1
        assert quit_emitted == [True]
    finally:
        tray.cleanup()
        mgr.cleanup()


def test_v140_packaging_copies_sfx_and_excludes_qt_multimedia(tmp_path: Path) -> None:
    assert "PyQt6.QtMultimedia" in package_apps.EXCLUDED_MODULES
    assert "PyQt6.QtMultimediaWidgets" in package_apps.EXCLUDED_MODULES

    staged = tmp_path / "staged_assets"
    package_apps.copy_runtime_assets(staged)
    sfx_dir = staged / "sfx"
    assert sfx_dir.is_dir()
    for wav_name in ("purr.wav", "meow_soft.wav", "crunch.wav", "bell_soft.wav"):
        assert (sfx_dir / wav_name).is_file()
