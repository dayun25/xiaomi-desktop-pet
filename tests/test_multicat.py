"""Offscreen unit tests for multi-cat management, visibility toggling, and pipeline studio UI."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QImage
from PyQt6.QtWidgets import QApplication

from app.config import UserConfig, resolve_paths
from app.manager_window import PetCenterWindow
from app.pet_manager import (
    PetManager,
    create_pet_workspace,
    discover_pets,
    discover_workspaces,
    sanitize_pet_id,
)
from app.tray_and_tools import TrayAndMenuController
from pipeline.build_assets import build_assets


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _write_png(path: Path, size: int = 48, color: tuple[int, int, int, int] = (170, 160, 190, 255)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = QImage(size, size, QImage.Format.Format_RGBA8888)
    img.fill(QColor(*color))
    assert img.save(str(path), "PNG")


def _make_pet_manifest(root_dir: Path, pet_name: str, *, easter_pillow_label: str = "枕小枕头") -> Path:
    root_dir.mkdir(parents=True, exist_ok=True)
    states = {}
    for st, label in (
        ("stand", "发呆"),
        ("walk_left", "向左散步"),
        ("walk_right", "向右散步"),
        ("patpat", "摸头享受"),
        ("sleep", "打盹"),
        ("feed", "干饭"),
        ("easter_pillow", easter_pillow_label),
    ):
        rel = f"sprites/{st}/{st}_0.png"
        _write_png(root_dir / rel)
        states[st] = {
            "label": label,
            "frames": [rel],
            "fps": 4.0,
            "loop": st not in ("patpat", "feed"),
            "anchor_offset": [0, 0],
            "move_vx": -45.0 if st == "walk_left" else (45.0 if st == "walk_right" else 0.0),
        }
    _write_png(root_dir / "sprites/icon.png", size=48)
    manifest = {
        "version": 1,
        "pet_name": pet_name,
        "canvas_size": [256, 256],
        "default_scale": 0.72,
        "icon": "sprites/icon.png",
        "states": states,
    }
    manifest_path = root_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest_path


def test_discover_and_workspace_creation(tmp_path: Path) -> None:
    assets_dir = tmp_path / "assets"
    _make_pet_manifest(assets_dir, "小咪")
    _make_pet_manifest(assets_dir / "pets" / "xiaohui", "小灰", easter_pillow_label="枕棒球帽")

    pets = discover_pets(assets_dir)
    assert [p.pet_id for p in pets] == ["xiaomi", "xiaohui"]
    assert pets[0].is_legacy is True
    assert pets[1].is_legacy is False

    # Create a new draft workspace (no manifest yet)
    ws = create_pet_workspace(
        assets_dir,
        pet_id="Jubao Cat!",
        pet_name="橘宝",
        breed="橘白田园",
        appearance_prompt="orange and white shorthair cat",
    )
    assert ws.pet_id == "jubao_cat"
    assert ws.has_manifest is False
    assert (ws.root_dir / "raw_photos").is_dir()
    assert (ws.root_dir / "generated_raw").is_dir()
    assert (ws.root_dir / "pet_meta.json").is_file()

    # Workspaces include draft, while playable pets only include built manifests
    all_ws = discover_workspaces(assets_dir)
    assert [w.pet_id for w in all_ws] == ["xiaomi", "jubao_cat", "xiaohui"]
    assert [p.pet_id for p in discover_pets(assets_dir)] == ["xiaomi", "xiaohui"]
    assert sanitize_pet_id("  Xiao_Hui-02  ") == "xiao_hui-02"


def test_pet_manager_visibility_persistence_and_reload(qapp: QApplication, tmp_path: Path) -> None:
    assets_dir = tmp_path / "assets"
    _make_pet_manifest(assets_dir, "小咪")
    _make_pet_manifest(assets_dir / "pets" / "xiaohui", "小灰", easter_pillow_label="枕棒球帽")

    paths = resolve_paths(project_root=tmp_path)
    config = UserConfig.load(paths.config_path)
    manager = PetManager(paths=paths, config=config)

    loaded = manager.load_all()
    assert loaded == ["xiaomi", "xiaohui"]
    manager.show_initial_pets()
    assert manager.is_pet_visible("xiaomi") is True
    assert manager.is_pet_visible("xiaohui") is True

    # Hide XiaoHui and verify persistence in config.json
    assert manager.set_pet_visible("xiaohui", False) is True
    assert manager.is_pet_visible("xiaohui") is False
    assert manager.windows["xiaohui"].isVisible() is False
    assert manager.windows["xiaomi"].isVisible() is True

    reloaded_cfg = UserConfig.load(paths.config_path)
    assert reloaded_cfg.is_pet_visible("xiaohui") is False
    assert reloaded_cfg.is_pet_visible("xiaomi") is True

    # Independent per-pet scale
    manager.set_pet_scale("xiaohui", 0.9)
    assert manager.windows["xiaohui"].scale == pytest.approx(0.9)
    assert manager.windows["xiaomi"].scale == pytest.approx(0.72)

    # Add a third cat on disk and hot-reload
    _make_pet_manifest(assets_dir / "pets" / "tuanzi", "团子")
    added, updated = manager.reload_pets(auto_show_new=True)
    assert added == ["tuanzi"]
    assert set(updated) == {"xiaomi", "xiaohui"}
    assert "tuanzi" in manager.windows
    assert manager.is_pet_visible("tuanzi") is True

    # Hide all & show all
    manager.hide_all_pets()
    assert manager.visible_pet_ids() == []
    manager.show_all_pets()
    assert set(manager.visible_pet_ids()) == {"xiaomi", "xiaohui", "tuanzi"}

    manager.cleanup()


def test_pet_center_window_and_tray_integration(qapp: QApplication, tmp_path: Path) -> None:
    assets_dir = tmp_path / "assets"
    _make_pet_manifest(assets_dir, "小咪")
    _make_pet_manifest(assets_dir / "pets" / "xiaohui", "小灰", easter_pillow_label="枕棒球帽")

    paths = resolve_paths(project_root=tmp_path)
    config = UserConfig()
    manager = PetManager(paths=paths, config=config)
    manager.load_all()
    manager.show_initial_pets()

    center = PetCenterWindow(pet_manager=manager)
    assert center.tabs.count() == 2
    assert set(center.management_page._cards.keys()) == {"xiaomi", "xiaohui"}

    # Click the hide button on XiaoHui's card
    xiaohui_card = center.management_page._cards["xiaohui"]
    assert xiaohui_card.toggle_btn.text() == "隐藏猫咪"
    xiaohui_card.toggle_btn.click()
    assert manager.is_pet_visible("xiaohui") is False
    assert xiaohui_card.toggle_btn.text() == "显示到桌面"

    # Click again to show XiaoHui
    xiaohui_card.toggle_btn.click()
    assert manager.is_pet_visible("xiaohui") is True
    assert xiaohui_card.toggle_btn.text() == "隐藏猫咪"

    # Pipeline tab selects workspace cleanly
    center.open_pipeline_tab("xiaohui")
    assert center.tabs.currentIndex() == 1
    assert center.pipeline_page._current_ws is not None
    assert center.pipeline_page._current_ws.pet_id == "xiaohui"

    # Tray controller reflects multi-cat state
    tray = TrayAndMenuController(
        manager.primary_window(),  # type: ignore[arg-type]
        pet_manager=manager,
        open_manager_callback=center.open_management_tab,
        open_pipeline_callback=center.open_pipeline_tab,
    )
    assert "小咪" in tray.tooltip_text() and "小灰" in tray.tooltip_text()
    assert tray._pets_toggle_menu is not None

    tray.cleanup()
    center.close()
    manager.cleanup()


def test_close_and_reopen_center_preserves_background_job(qapp: QApplication, tmp_path: Path) -> None:
    _make_pet_manifest(tmp_path / "assets", "测试猫")
    manager = PetManager(paths=resolve_paths(project_root=tmp_path), config=UserConfig())
    manager.load_all()
    center = PetCenterWindow(pet_manager=manager)
    center.open_pipeline_tab()
    page = center.pipeline_page
    page.only_states_edit.setText("stand,sleep")
    page._start_pipeline_command("本地测试", sys.executable, ["-c", "print(input(), flush=True)"])
    proc = page._process
    assert proc is not None and proc.waitForStarted(10000)
    try:
        pid = proc.processId()
        center.close()
        assert not center.isVisible()
        if qapp.platformName() == "windows":
            assert not center.testAttribute(Qt.WidgetAttribute.WA_WState_Created)
        center.open_pipeline_tab()
        assert center.isVisible() and page.only_states_edit.text() == "stand,sleep"
        assert proc.processId() == pid
        center.close()
        proc.write(b"finished-while-hidden\n")
        proc.closeWriteChannel()
        assert proc.waitForFinished(10000) and proc.exitCode() == 0
        center.open_pipeline_tab()
        assert "finished-while-hidden" in page.log_console.toPlainText().splitlines()
        assert "完成" in page.runner_status_label.text()
    finally:
        page._stop_process()
        center.close()
        manager.cleanup()


def test_build_assets_reads_pet_meta_name_and_labels(tmp_path: Path) -> None:
    from PIL import Image, ImageDraw

    pet_dir = tmp_path / "xiaohui"
    gen_dir = pet_dir / "generated_raw"
    raw_dir = pet_dir / "raw_photos"
    gen_dir.mkdir(parents=True)
    raw_dir.mkdir(parents=True)

    (pet_dir / "pet_meta.json").write_text(
        json.dumps(
            {
                "pet_id": "xiaohui",
                "pet_name": "小灰",
                "state_labels": {"easter_pillow": "枕棒球帽"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    for stem in ("stand", "walk", "easter_pillow"):
        im = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
        draw = ImageDraw.Draw(im)
        draw.ellipse([40, 40, 160, 180], fill=(240, 240, 245, 255))
        im.save(gen_dir / f"{stem}.png")

    manifest_path, verify = build_assets(
        generated_dir=gen_dir,
        raw_dir=raw_dir,
        out_dir=pet_dir,
        skip_rembg=True,
    )
    assert verify.ok is True
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert data["pet_name"] == "小灰"
    assert data["states"]["easter_pillow"]["label"] == "枕棒球帽"
