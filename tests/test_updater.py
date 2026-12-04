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
        future_manifest = {
            **SAMPLE_PAGES_MANIFEST,
            "tag_name": "v9.9.0",
            "name": "小咪桌面宠物 v9.9.0",
        }
        return check_for_update(
            current_version=current_version,
            ignored_version=ignored_version,
            respect_ignored=respect_ignored,
            fetcher=lambda _url, _timeout: future_manifest,
            platform_name="win32",
            machine="AMD64",
        )

    controller = TrayAndMenuController(win, update_checker=fake_checker)
    try:
        # Menu actions exist with expected labels (including nested settings submenu)
        def _collect_texts(menu) -> list[str]:
            out: list[str] = []
            for a in menu.actions():
                if a.isSeparator():
                    continue
                out.append(a.text())
                if a.menu() is not None:
                    out.extend(_collect_texts(a.menu()))
            return out

        action_texts = _collect_texts(controller.menu)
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
        assert controller.last_update_result.release.version == "9.9.0"

        # Ignoring version persists to config.json
        controller.ignore_update_version("9.9.0")
        assert UserConfig.load(cfg_path).ignored_update_version == "9.9.0"
    finally:
        controller.cleanup()
        win.close()


def test_self_update_target_detection_and_script_generation(tmp_path: Path) -> None:
    from app.updater import (
        ReleaseInfo,
        build_macos_updater_script,
        build_windows_updater_script,
        can_self_update,
        detect_install_target,
    )

    rel_zip = ReleaseInfo(
        version="1.4.0",
        tag_name="v1.4.0",
        name="v1.4.0",
        notes="test",
        published_at="",
        download_url="https://example.com/XiaoMi-Pet-v1.4.0-Windows-x64.zip",
        page_url=RELEASE_PAGE_URL,
        asset_name="XiaoMi-Pet-v1.4.0-Windows-x64.zip",
    )

    # Non-frozen source run never attempts in-place self-replace
    assert detect_install_target(frozen=False, executable=tmp_path / "python.exe", platform_name="win32") is None
    assert can_self_update(rel_zip, frozen=False, executable=tmp_path / "python.exe", platform_name="win32") is False

    # Frozen Windows install dir
    win_dir = tmp_path / "小咪桌宠-Windows"
    win_dir.mkdir()
    win_exe = win_dir / "小咪.exe"
    win_exe.write_bytes(b"MZ")
    win_target = detect_install_target(frozen=True, executable=win_exe, platform_name="win32")
    assert win_target is not None
    assert win_target.platform_kind == "windows"
    assert win_target.target_path == win_dir.resolve()
    assert win_target.executable_name == "小咪.exe"
    assert win_target.writable is True
    assert can_self_update(rel_zip, frozen=True, executable=win_exe, platform_name="win32") is True

    ps1 = build_windows_updater_script(
        wait_pid=12345,
        source_dir=tmp_path / "src",
        target_dir=win_dir,
        executable_name="小咪.exe",
        staging_dir=tmp_path / "stage",
    )
    assert "robocopy" in ps1 and "/MIR" in ps1
    assert "小咪.exe" in ps1
    assert "12345" in ps1

    # Frozen macOS .app bundle
    mac_app = tmp_path / "Applications" / "小咪.app"
    mac_bin = mac_app / "Contents" / "MacOS" / "小咪"
    mac_bin.parent.mkdir(parents=True)
    mac_bin.write_bytes(b"bin")
    mac_target = detect_install_target(frozen=True, executable=mac_bin, platform_name="darwin")
    assert mac_target is not None
    assert mac_target.platform_kind == "macos"
    assert mac_target.target_path == mac_app.resolve()
    assert mac_target.writable is True

    sh_script = build_macos_updater_script(
        wait_pid=54321,
        new_app=tmp_path / "stage" / "小咪.app",
        target_app=mac_app,
        staging_dir=tmp_path / "stage",
    )
    assert "xattr -cr" in sh_script
    assert "ditto" in sh_script
    assert "open -n" in sh_script


def test_stage_and_prepare_self_update_fallback_sha256_and_zip_slip(tmp_path: Path) -> None:
    import hashlib
    import zipfile

    from app.updater import (
        InstallTarget,
        ReleaseInfo,
        UpdateError,
        stage_and_prepare_self_update,
    )

    # Create a realistic Windows release zip
    good_zip = tmp_path / "good.zip"
    with zipfile.ZipFile(good_zip, "w") as zf:
        zf.writestr("小咪桌宠-Windows/小咪.exe", b"new-exe-bytes")
        zf.writestr("小咪桌宠-Windows/_internal/manifest.txt", b"ok")
    good_bytes = good_zip.read_bytes()
    good_sha = hashlib.sha256(good_bytes).hexdigest()

    install_dir = tmp_path / "installed"
    install_dir.mkdir()
    target = InstallTarget(
        platform_kind="windows",
        target_path=install_dir,
        executable_name="小咪.exe",
        writable=True,
    )

    rel = ReleaseInfo(
        version="1.4.0",
        tag_name="v1.4.0",
        name="v1.4.0",
        notes="test",
        published_at="",
        download_url="https://pages.example/downloads/XiaoMi-Pet-v1.4.0-Windows-x64.zip",
        fallback_download_url="https://github.example/XiaoMi-Pet-v1.4.0-Windows-x64.zip",
        page_url=RELEASE_PAGE_URL,
        asset_name="XiaoMi-Pet-v1.4.0-Windows-x64.zip",
        sha256=good_sha,
        size_bytes=len(good_bytes),
    )

    attempted: list[str] = []

    def fallback_downloader(url: str, dest: Path, **kwargs: Any) -> None:
        attempted.append(url)
        if "pages.example" in url:
            raise urllib.error.URLError("mirror down")
        dest.write_bytes(good_bytes)
        cb = kwargs.get("progress_cb")
        if cb:
            cb(len(good_bytes), len(good_bytes))

    staging_dir, payload_dir, resolved = stage_and_prepare_self_update(
        rel,
        target=target,
        staging_root=tmp_path,
        downloader=fallback_downloader,
    )
    assert attempted == [rel.download_url, rel.fallback_download_url]
    assert resolved == target
    assert (payload_dir / "小咪.exe").read_bytes() == b"new-exe-bytes"
    assert staging_dir.is_dir()

    # SHA-256 mismatch must fail cleanly
    bad_sha_rel = ReleaseInfo(
        **{**rel.__dict__, "sha256": "0" * 64}
    )
    with pytest.raises(UpdateError, match="SHA-256"):
        stage_and_prepare_self_update(
            bad_sha_rel,
            target=target,
            staging_root=tmp_path,
            downloader=lambda _u, dest, **_k: dest.write_bytes(good_bytes),
        )

    # Zip-Slip archive must be rejected
    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../escape.txt", b"bad")
    evil_bytes = evil_zip.read_bytes()
    evil_rel = ReleaseInfo(
        **{**rel.__dict__, "sha256": hashlib.sha256(evil_bytes).hexdigest()}
    )
    with pytest.raises(UpdateError, match="非法路径"):
        stage_and_prepare_self_update(
            evil_rel,
            target=target,
            staging_root=tmp_path,
            downloader=lambda _u, dest, **_k: dest.write_bytes(evil_bytes),
        )


def test_mirror_urls_parsing_candidate_priority_and_sha256_tamper_fallback(tmp_path: Path) -> None:
    import hashlib
    import zipfile

    from app.updater import (
        DEFAULT_GITHUB_PROXY_PREFIXES,
        ReleaseInfo,
        UpdateError,
        build_download_candidates,
        download_release_asset,
    )

    manifest_with_mirrors: dict[str, Any] = {
        "tag_name": "v1.4.0",
        "name": "小咪桌面宠物 v1.4.0",
        "published_at": "2026-12-03T08:00:00Z",
        "body": "镜像加速测试",
        "assets": [
            {
                "name": "XiaoMi-Pet-v1.4.0-Windows-x64.zip",
                "size": 45000000,
                "mirror_url": "./downloads/XiaoMi-Pet-v1.4.0-Windows-x64.zip",
                "mirror_urls": [
                    "https://cdn1.example.com/XiaoMi-Pet-v1.4.0-Windows-x64.zip",
                    "http://insecure.example.com/ignored.zip",
                    "https://cdn1.example.com/XiaoMi-Pet-v1.4.0-Windows-x64.zip",
                    "not-a-url",
                    "https://cdn2.example.com/XiaoMi-Pet-v1.4.0-Windows-x64.zip",
                ],
                "browser_download_url": "https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.4.0/XiaoMi-Pet-v1.4.0-Windows-x64.zip",
                "digest": "sha256:" + "a" * 64,
            },
        ],
    }

    parsed = parse_release_payload(
        manifest_with_mirrors,
        source="pages",
        platform_name="win32",
        machine="AMD64",
    )
    assert parsed is not None
    assert parsed.mirror_urls == (
        "https://cdn1.example.com/XiaoMi-Pet-v1.4.0-Windows-x64.zip",
        "https://cdn2.example.com/XiaoMi-Pet-v1.4.0-Windows-x64.zip",
    )

    gh_url = "https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.4.0/XiaoMi-Pet-v1.4.0-Windows-x64.zip"
    candidates = build_download_candidates(parsed)
    assert candidates == [
        "https://cdn1.example.com/XiaoMi-Pet-v1.4.0-Windows-x64.zip",
        "https://cdn2.example.com/XiaoMi-Pet-v1.4.0-Windows-x64.zip",
        f"{DEFAULT_GITHUB_PROXY_PREFIXES[0].rstrip('/')}/{gh_url}",
        f"{DEFAULT_GITHUB_PROXY_PREFIXES[1].rstrip('/')}/{gh_url}",
        "https://dayun25.github.io/xiaomi-desktop-pet/downloads/XiaoMi-Pet-v1.4.0-Windows-x64.zip",
        gh_url,
    ]

    # Legacy manifest without mirror_urls stays backward compatible and still appends CN GitHub proxies
    legacy = parse_release_payload(
        SAMPLE_PAGES_MANIFEST,
        source="pages",
        platform_name="win32",
        machine="AMD64",
    )
    assert legacy is not None
    assert legacy.mirror_urls == ()
    legacy_candidates = build_download_candidates(legacy)
    assert legacy_candidates[0] == f"{DEFAULT_GITHUB_PROXY_PREFIXES[0].rstrip('/')}/{gh_url}"
    assert legacy_candidates[-2] == legacy.download_url
    assert legacy_candidates[-1] == legacy.fallback_download_url

    # Tampered mirror #1 must have its bad file deleted and fall back to next candidate
    good_zip = tmp_path / "good_pkg.zip"
    with zipfile.ZipFile(good_zip, "w") as zf:
        zf.writestr("小咪.exe", b"authentic-binary")
    good_bytes = good_zip.read_bytes()
    good_sha = hashlib.sha256(good_bytes).hexdigest()

    rel = ReleaseInfo(
        version="1.4.0",
        tag_name="v1.4.0",
        name="v1.4.0",
        notes="test",
        published_at="",
        download_url="https://pages.example/downloads/XiaoMi-Pet-v1.4.0-Windows-x64.zip",
        fallback_download_url=gh_url,
        page_url=RELEASE_PAGE_URL,
        asset_name="XiaoMi-Pet-v1.4.0-Windows-x64.zip",
        sha256=good_sha,
        size_bytes=len(good_bytes),
        mirror_urls=("https://tampered-mirror.example/pkg.zip",),
    )

    tried: list[str] = []

    def tamper_then_valid(url: str, dest: Path, **_kwargs: Any) -> None:
        tried.append(url)
        if "tampered-mirror.example" in url:
            dest.write_bytes(b"TAMPERED-HTML-OR-MALWARE")
            return
        if "ghfast.top" in url:
            raise urllib.error.URLError("proxy timeout")
        dest.write_bytes(good_bytes)

    staging = tmp_path / "stage_mirror"
    out_zip = download_release_asset(rel, staging, downloader=tamper_then_valid)
    assert out_zip.is_file()
    assert out_zip.read_bytes() == good_bytes
    assert tried == [
        "https://tampered-mirror.example/pkg.zip",
        f"https://ghfast.top/{gh_url}",
        f"https://gh-proxy.com/{gh_url}",
    ]

    # Verified cache reuse: calling again makes zero network calls
    reuse_calls = 0

    def fail_if_called(*_args: Any, **_kwargs: Any) -> None:
        nonlocal reuse_calls
        reuse_calls += 1

    reused = download_release_asset(rel, staging, downloader=fail_if_called)
    assert reused == out_zip
    assert reuse_calls == 0

    # When EVERY candidate serves tampered bytes, bad file is deleted and UpdateError(SHA-256) is raised
    all_bad_stage = tmp_path / "stage_all_bad"
    with pytest.raises(UpdateError, match="SHA-256"):
        download_release_asset(
            rel,
            all_bad_stage,
            downloader=lambda _u, dest, **_k: dest.write_bytes(b"CORRUPT"),
        )
    assert not (all_bad_stage / rel.asset_name).exists()


def test_rank_download_candidates_prefers_fastest_healthy_mirror() -> None:
    from app.updater import rank_download_candidates

    urls = [
        "https://dead.example/pkg.zip",
        "https://slow.example/pkg.zip",
        "https://fast.example/pkg.zip",
        "https://medium.example/pkg.zip",
    ]
    latencies = {
        "https://dead.example/pkg.zip": None,
        "https://slow.example/pkg.zip": 1.20,
        "https://fast.example/pkg.zip": 0.12,
        "https://medium.example/pkg.zip": 0.45,
    }
    ranked = rank_download_candidates(urls, probe_fn=lambda u, _t: latencies[u])
    assert ranked == [
        "https://fast.example/pkg.zip",
        "https://medium.example/pkg.zip",
        "https://slow.example/pkg.zip",
        "https://dead.example/pkg.zip",
    ]
