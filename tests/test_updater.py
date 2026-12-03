"""Offline unit tests for desktop update checking, config persistence, and tray menu integration."""

from __future__ import annotations

import json
import os
import time
import urllib.error
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from app.config import UserConfig
from app.models import ManifestLoader, PetState
from app.pet_window import PetWindow
from app.tray_and_tools import TrayAndMenuController
from app.updater import (
    GITHUB_LATEST_RELEASE_URL,
    PAGES_MANIFEST_URL,
    RELEASE_PAGE_URL,
    UpdateCheckResult,
    check_for_update,
    compare_versions,
    detect_platform_asset_suffix,
    is_newer_version,
    is_same_version,
    parse_release_payload,
    parse_version,
    resolve_mirror_url,
)
from app.version import APP_VERSION
from tests.test_app import _build_temp_manifest


SAMPLE_PAGES_MANIFEST: dict[str, Any] = {
    "tag_name": "v1.4.0",
    "name": "小咪桌面宠物 v1.4.0",
    "published_at": "2026-12-03T08:00:00Z",
    "html_url": "https://github.com/dayun25/xiaomi-desktop-pet/releases/tag/v1.4.0",
    "body": "## 更新亮点\n- 新增自动检查更新\n- 优化双猫互动流畅度",
    "assets": [
        {
            "name": "XiaoMi-Pet-v1.4.0-Android.apk",
            "size": 14300000,
            "mirror_url": "./downloads/XiaoMi-Pet-v1.4.0-Android.apk",
            "browser_download_url": "https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.4.0/XiaoMi-Pet-v1.4.0-Android.apk",
            "digest": "sha256:aaa",
        },
        {
            "name": "XiaoMi-Pet-v1.4.0-Windows-x64.zip",
            "size": 45000000,
            "mirror_url": "./downloads/XiaoMi-Pet-v1.4.0-Windows-x64.zip",
            "browser_download_url": "https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.4.0/XiaoMi-Pet-v1.4.0-Windows-x64.zip",
            "digest": "sha256:bbb",
        },
        {
            "name": "XiaoMi-Pet-v1.4.0-macOS-AppleSilicon.zip",
            "size": 38600000,
            "mirror_url": "./downloads/XiaoMi-Pet-v1.4.0-macOS-AppleSilicon.zip",
            "browser_download_url": "https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.4.0/XiaoMi-Pet-v1.4.0-macOS-AppleSilicon.zip",
            "digest": "sha256:ccc",
        },
        {
            "name": "XiaoMi-Pet-v1.4.0-macOS-Intel.zip",
            "size": 41600000,
            "mirror_url": "./downloads/XiaoMi-Pet-v1.4.0-macOS-Intel.zip",
            "browser_download_url": "https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.4.0/XiaoMi-Pet-v1.4.0-macOS-Intel.zip",
            "digest": "sha256:ddd",
        },
    ],
}

SAMPLE_GITHUB_RELEASE: dict[str, Any] = {
    "tag_name": "v1.4.0",
    "name": "小咪桌面宠物 v1.4.0",
    "published_at": "2026-12-03T08:00:00Z",
    "html_url": "https://github.com/dayun25/xiaomi-desktop-pet/releases/tag/v1.4.0",
    "body": "GitHub API 回退更新说明",
    "assets": [
        {
            "name": "XiaoMi-Pet-v1.4.0-Windows-x64.zip",
            "browser_download_url": "https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.4.0/XiaoMi-Pet-v1.4.0-Windows-x64.zip",
        },
        {
            "name": "XiaoMi-Pet-v1.4.0-macOS-AppleSilicon.zip",
            "browser_download_url": "https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.4.0/XiaoMi-Pet-v1.4.0-macOS-AppleSilicon.zip",
        },
        {
            "name": "XiaoMi-Pet-v1.4.0-macOS-Intel.zip",
            "browser_download_url": "https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.4.0/XiaoMi-Pet-v1.4.0-macOS-Intel.zip",
        },
    ],
}


def test_semver_parsing_and_comparison() -> None:
    assert parse_version("v1.3.3") == (1, 3, 3)
    assert parse_version("1.3.3") == (1, 3, 3)
    assert parse_version("V2.10.4-beta") == (2, 10, 4)
    assert parse_version("invalid") == ()

    assert compare_versions("v1.3.3", "1.3.3") == 0
    assert compare_versions("1.3", "1.3.0") == 0
    assert compare_versions("1.10.0", "1.9.9") > 0
    assert compare_versions("1.3.3", "1.3.4") < 0
    assert compare_versions("2.0.0", "1.99.99") > 0

    assert is_newer_version("v1.3.4", "1.3.3") is True
    assert is_newer_version("1.3.3", "v1.3.3") is False
    assert is_newer_version("1.3.2", "1.3.3") is False
    assert is_newer_version("not-a-version", "1.3.3") is False

    assert is_same_version("v1.4.0", "1.4.0") is True
    assert is_same_version("1.4.0", "1.4.1") is False
    assert is_same_version("", "1.4.0") is False


def test_mirror_url_resolution_and_three_platform_asset_matching() -> None:
    assert (
        resolve_mirror_url("./downloads/XiaoMi-Pet-v1.4.0-Windows-x64.zip")
        == "https://dayun25.github.io/xiaomi-desktop-pet/downloads/XiaoMi-Pet-v1.4.0-Windows-x64.zip"
    )
    assert (
        resolve_mirror_url("https://example.com/pkg.zip")
        == "https://example.com/pkg.zip"
    )
    assert resolve_mirror_url("") is None

    assert detect_platform_asset_suffix("win32", "AMD64") == "Windows-x64.zip"
    assert detect_platform_asset_suffix("darwin", "arm64") == "macOS-AppleSilicon.zip"
    assert detect_platform_asset_suffix("darwin", "x86_64") == "macOS-Intel.zip"
    assert detect_platform_asset_suffix("linux", "x86_64") is None

    win_rel = parse_release_payload(
        SAMPLE_PAGES_MANIFEST, source="pages", platform_name="win32", machine="AMD64"
    )
    assert win_rel is not None
    assert win_rel.version == "1.4.0"
    assert win_rel.asset_name == "XiaoMi-Pet-v1.4.0-Windows-x64.zip"
    assert (
        win_rel.download_url
        == "https://dayun25.github.io/xiaomi-desktop-pet/downloads/XiaoMi-Pet-v1.4.0-Windows-x64.zip"
    )

    mac_arm = parse_release_payload(
        SAMPLE_PAGES_MANIFEST, source="pages", platform_name="darwin", machine="arm64"
    )
    assert mac_arm is not None
    assert mac_arm.asset_name == "XiaoMi-Pet-v1.4.0-macOS-AppleSilicon.zip"
    assert (
        mac_arm.download_url
        == "https://dayun25.github.io/xiaomi-desktop-pet/downloads/XiaoMi-Pet-v1.4.0-macOS-AppleSilicon.zip"
    )

    mac_intel = parse_release_payload(
        SAMPLE_PAGES_MANIFEST, source="pages", platform_name="darwin", machine="x86_64"
    )
    assert mac_intel is not None
    assert mac_intel.asset_name == "XiaoMi-Pet-v1.4.0-macOS-Intel.zip"
    assert (
        mac_intel.download_url
        == "https://dayun25.github.io/xiaomi-desktop-pet/downloads/XiaoMi-Pet-v1.4.0-macOS-Intel.zip"
    )

    linux_fallback = parse_release_payload(
        SAMPLE_PAGES_MANIFEST, source="pages", platform_name="linux", machine="x86_64"
    )
    assert linux_fallback is not None
    assert linux_fallback.download_url == RELEASE_PAGE_URL


def test_pages_primary_source_and_github_fallback() -> None:
    calls: list[str] = []

    def ok_pages(url: str, timeout: float) -> dict[str, Any]:
        calls.append(url)
        assert url == PAGES_MANIFEST_URL
        return SAMPLE_PAGES_MANIFEST

    res = check_for_update(
        current_version="1.3.3",
        fetcher=ok_pages,
        platform_name="win32",
        machine="AMD64",
    )
    assert res.status == "available"
    assert res.has_update is True
    assert res.release is not None
    assert res.release.source == "pages"
    assert res.release.download_url.startswith("https://dayun25.github.io/xiaomi-desktop-pet/downloads/")
    assert calls == [PAGES_MANIFEST_URL]

    # Primary Pages fails -> fallback to GitHub API
    fallback_calls: list[str] = []

    def fallback_fetcher(url: str, timeout: float) -> dict[str, Any]:
        fallback_calls.append(url)
        if url == PAGES_MANIFEST_URL:
            raise urllib.error.URLError("pages unreachable")
        assert url == GITHUB_LATEST_RELEASE_URL
        return SAMPLE_GITHUB_RELEASE

    res_fb = check_for_update(
        current_version="1.3.3",
        fetcher=fallback_fetcher,
        platform_name="darwin",
        machine="arm64",
    )
    assert res_fb.status == "available"
    assert res_fb.release is not None
    assert res_fb.release.source == "github"
    assert (
        res_fb.release.download_url
        == "https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.4.0/XiaoMi-Pet-v1.4.0-macOS-AppleSilicon.zip"
    )
    assert fallback_calls == [PAGES_MANIFEST_URL, GITHUB_LATEST_RELEASE_URL]


def test_ignored_version_and_up_to_date_behavior() -> None:
    def pages_fetcher(url: str, timeout: float) -> dict[str, Any]:
        return SAMPLE_PAGES_MANIFEST

    # Auto check skips ignored version
    auto_res = check_for_update(
        current_version="1.3.3",
        ignored_version="v1.4.0",
        respect_ignored=True,
        fetcher=pages_fetcher,
        platform_name="win32",
        machine="AMD64",
    )
    assert auto_res.status == "ignored"
    assert auto_res.has_update is False

    # Manual check still surfaces ignored version
    manual_res = check_for_update(
        current_version="1.3.3",
        ignored_version="1.4.0",
        respect_ignored=False,
        fetcher=pages_fetcher,
        platform_name="win32",
        machine="AMD64",
    )
    assert manual_res.status == "available"
    assert manual_res.has_update is True

    # Same or newer local version -> up_to_date
    up_to_date = check_for_update(
        current_version="1.4.0",
        fetcher=pages_fetcher,
        platform_name="win32",
        machine="AMD64",
    )
    assert up_to_date.status == "up_to_date"
    assert up_to_date.has_update is False


def test_network_error_degrades_safely_without_raising(monkeypatch: pytest.MonkeyPatch) -> None:
    def failing_urlopen(*args: Any, **kwargs: Any) -> Any:
        raise urllib.error.URLError("offline test environment")

    monkeypatch.setattr("urllib.request.urlopen", failing_urlopen)

    res = check_for_update(current_version=APP_VERSION, timeout=1.0)
    assert res.status == "error"
    assert res.has_update is False
    assert res.release is None
    assert res.error is not None and "offline" in res.error


def test_config_auto_check_updates_persistence_and_legacy_defaults(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"

    # Legacy config file without update fields loads with safe defaults
    cfg_path.write_text(
        json.dumps({"scale": 0.9, "always_on_top": False}, ensure_ascii=False),
        encoding="utf-8",
    )
    legacy_loaded = UserConfig.load(cfg_path)
    assert legacy_loaded.auto_check_updates is True
    assert legacy_loaded.ignored_update_version == ""

    # Save & reload updated values
    legacy_loaded.auto_check_updates = False
    legacy_loaded.ignored_update_version = " 1.4.0 "
    legacy_loaded.save(cfg_path)

    reloaded = UserConfig.load(cfg_path)
    assert reloaded.auto_check_updates is False
    assert reloaded.ignored_update_version == "1.4.0"


def test_tray_controller_update_menu_and_background_check(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    manifest_path = _build_temp_manifest(tmp_path / "pet")
    manifest = ManifestLoader.load(manifest_path)
    cfg_path = tmp_path / "data" / "config.json"
    state_path = tmp_path / "data" / "state.json"
    config = UserConfig()
    config.save(cfg_path)

    win = PetWindow(
        manifest=manifest,
        config=config,
        pet_state=PetState(),
        config_path=cfg_path,
        state_path=state_path,
    )

    def fake_checker(
        *,
        current_version: str,
        ignored_version: str = "",
        respect_ignored: bool = False,
    ) -> UpdateCheckResult:
        return check_for_update(
            current_version=current_version,
            ignored_version=ignored_version,
            respect_ignored=respect_ignored,
            fetcher=lambda _url, _timeout: SAMPLE_PAGES_MANIFEST,
            platform_name="win32",
            machine="AMD64",
        )

    controller = TrayAndMenuController(win, update_checker=fake_checker)
    try:
        # Menu actions exist with expected labels
        action_texts = [a.text() for a in controller.menu.actions() if not a.isSeparator()]
        assert "检查更新" in action_texts
        assert "启动时自动检查更新" in action_texts
        assert controller._auto_update_action.isChecked() is True

        # Toggle auto-update off persists to config.json
        controller._auto_update_action.setChecked(False)
        assert UserConfig.load(cfg_path).auto_check_updates is False

        # Manual check triggers background thread and delivers UpdateCheckResult on main thread
        started = controller.check_for_updates(manual=True)
        assert started is True
        deadline = time.monotonic() + 3.0
        while controller.last_update_result is None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)

        assert controller.last_update_result is not None
        assert controller.last_update_result.status == "available"
        assert controller.last_update_result.release is not None
        assert controller.last_update_result.release.version == "1.4.0"

        # Ignoring version persists to config.json
        controller.ignore_update_version("1.4.0")
        assert UserConfig.load(cfg_path).ignored_update_version == "1.4.0"
    finally:
        controller.cleanup()
        win.close()
